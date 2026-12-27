"""Turns a TrackPlan into notes. Same plan in, same notes out."""
import random
from dataclasses import dataclass

from .plan import KEYS, TrackPlan

SCALES = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "minor": (0, 2, 3, 5, 7, 8, 10),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "lydian": (0, 2, 4, 6, 7, 9, 11),
}
# Scale degrees, counted from zero.
PROGRESSIONS = {
    "major": [(0, 4, 5, 3), (0, 5, 3, 4), (3, 0, 4, 5), (0, 2, 3, 4)],
    "minor": [(0, 5, 2, 6), (0, 3, 5, 4), (5, 6, 0, 0), (0, 6, 5, 6)],
    "dorian": [(0, 3, 0, 3), (0, 2, 3, 0), (1, 3, 0, 0), (0, 6, 3, 0)],
    "lydian": [(0, 1, 0, 1), (0, 1, 4, 0), (0, 4, 1, 5), (5, 1, 0, 0)],
}
KICK, SNARE, HAT, OPEN_HAT = 36, 38, 42, 46

# Sixteen steps a bar. Digits are loudness, dots are rests.
GROOVES = {
    "lofi": {KICK: "9.....5.9.7.....", SNARE: "....8.......8..3", HAT: "6.4.6.4.6.4.6.43"},
    "synthwave": {KICK: "9.......9.....6.", SNARE: "....9.......9...", HAT: "6.4.6.4.6.4.6.4."},
    "house": {KICK: "9...9...9...9...", SNARE: "....7.......7...", HAT: "3.3.3.3.3.3.3.33", OPEN_HAT: "..6...6...6...6."},
    "ambient": {KICK: "5...............", HAT: "....2.......2..."},
    "cinematic": {KICK: "9.....6.8.......", SNARE: "............7.55"},
    "chiptune": {KICK: "9...6...9.6.....", SNARE: "....8.......8...", HAT: "5.5.5.5.5.5.5.5."},
}
BASS = {
    "lofi": "9.....6...7.....",
    "synthwave": "8.7.7.7.8.7.7.7.",
    "house": "..8...8...8...86",
    "ambient": "7...............",
    "cinematic": "8.......6.......",
    "chiptune": "8..8..8.8..8..7.",
}
MELODY_DENSITY = {"lofi": 0.36, "synthwave": 0.42, "house": 0.4, "ambient": 0.18, "cinematic": 0.3, "chiptune": 0.62}


@dataclass(frozen=True)
class Note:
    layer: str
    start: float  # beats from the top of the track
    length: float  # beats
    pitch: int  # MIDI number
    velocity: float  # 0 to 1


def _pitch(plan: TrackPlan, degree: int, octave: int) -> int:
    scale = SCALES[plan.mode]
    return 12 * (octave + 1) + KEYS.index(plan.key) + scale[degree % 7] + 12 * (degree // 7)


def _rng(plan: TrackPlan, layer: str, *extra) -> random.Random:
    return random.Random(":".join(map(str, (plan.seed, layer, plan.takes.get(layer, 0), *extra))))


def _steps(pattern: str):
    return [(i / 4, int(c) / 9) for i, c in enumerate(pattern) if c != "."]


def progression_for(plan: TrackPlan, section: str) -> tuple[int, ...]:
    options = PROGRESSIONS[plan.mode]
    first = _rng(plan, "chords", "prog").randrange(len(options))
    # The bridge moves somewhere new; everything else shares the home progression.
    return options[(first + 1) % len(options)] if section.lower().startswith("bridge") else options[first]


def _chords(plan, section, bar, root, last):
    degrees = [root, root + 2, root + 4]
    if plan.style in ("lofi", "ambient", "house"):
        degrees.append(root + 6)
    pitches = []
    for d in degrees:  # fold every voice into one octave so changes stay smooth
        p = _pitch(plan, d, 3)
        while p > 65:
            p -= 12
        while p < 53:
            p += 12
        pitches.append(p)
    if plan.style == "chiptune":
        order = sorted(pitches)
        return [Note("chords", i / 2, 0.45, order[(0, 1, 2, 1)[i % 4]] + 12, 0.6) for i in range(8)]
    hits = {"house": [(0.5, 0.4), (1.5, 0.4), (2.75, 0.5)], "lofi": [(0, 2.3), (2.5, 1.4)]}.get(plan.style, [(0, 4.0)])
    strum = 0.02 if plan.style == "lofi" else 0
    return [Note("chords", s + i * strum, l, p, 0.62) for s, l in hits for i, p in enumerate(sorted(pitches))]


def _bass(plan, section, bar, root, last):
    rng = _rng(plan, "bass", section.name, bar % 4)
    base = _pitch(plan, root, 1)
    base += 12 if base < 31 else 0
    hits = _steps(BASS[plan.style])
    out = []
    for i, (start, vel) in enumerate(hits):
        end = hits[i + 1][0] if i + 1 < len(hits) else 4
        pitch = base
        if i and rng.random() < 0.22:
            pitch = base + (12 if rng.random() < 0.6 else 7)
        out.append(Note("bass", start, (end - start) * 0.88, pitch, vel))
    return out


def _drums(plan, section, bar, root, last):
    rng = _rng(plan, "drums", section.name, bar)
    swing = 0.07 if plan.style == "lofi" else 0
    out = []
    for drum, pattern in GROOVES[plan.style].items():
        for start, vel in _steps(pattern):
            if last and plan.style != "ambient" and start >= 3:
                continue  # make room for the fill
            late = swing if (start * 4) % 4 == 2 else 0
            out.append(Note("drums", start + late, 0.2, drum, vel * rng.uniform(0.85, 1)))
    if last and plan.style != "ambient":
        out += [Note("drums", 3 + i / 4, 0.2, SNARE, 0.45 + 0.15 * i) for i in range(4)]
    return out


def _melody_phrase(plan, section, progression):
    """A four-bar phrase: a two-bar rhythm, played twice, with the tune answering itself."""
    rng = _rng(plan, "melody", section.name)
    density = MELODY_DENSITY[plan.style] * (1.15 if section.name.lower().startswith("chorus") else 1)
    grid = 0.5 if plan.style != "ambient" else 1.0
    slots = [i * grid for i in range(int(8 / grid))]
    rhythm = [s for s in slots if s == 0 or rng.random() < density * (1.5 if s % 1 == 0 else 0.8)]
    notes, degree = [], rng.choice([2, 4, 7])
    for half in range(2):
        for i, start in enumerate(rhythm):
            end = rhythm[i + 1] if i + 1 < len(rhythm) else 7.5
            root = progression[(half * 2 + int(start // 4)) % len(progression)]
            degree += rng.choice([-2, -1, -1, 1, 1, 2])
            degree = max(-1, min(10, degree))
            if start % 2 == 0 or i == len(rhythm) - 1:  # land on a chord tone where the ear expects one
                tones = [root + t + 7 * o for t in (0, 2, 4) for o in (-1, 0, 1)]
                degree = min((t for t in tones if -1 <= t <= 11), key=lambda t: abs(t - degree))
            length = max(0.25, min(end - start, 3.0) * 0.92)
            notes.append(Note("melody", half * 8 + start, length, _pitch(plan, degree, 4), rng.uniform(0.6, 0.85)))
    return notes


def compose(plan: TrackPlan) -> list[Note]:
    writers = {"chords": _chords, "bass": _bass, "drums": _drums}
    notes: list[Note] = []
    at = 0
    for section in plan.sections:
        progression = progression_for(plan, section.name)
        for layer in section.layers:
            if layer == "melody":
                phrase = _melody_phrase(plan, section, progression)
                limit = section.bars * 4
                for offset in range(0, limit, 16):
                    for n in phrase:
                        start = offset + n.start
                        if start < limit:
                            notes.append(Note("melody", at + start, min(n.length, limit - start), n.pitch, n.velocity))
                continue
            for bar in range(section.bars):
                root = progression[bar % len(progression)]
                for n in writers[layer](plan, section, bar, root, bar == section.bars - 1):
                    notes.append(Note(layer, at + bar * 4 + n.start, n.length, n.pitch, n.velocity))
        at += section.bars * 4
    return sorted(notes, key=lambda n: (n.start, n.layer, n.pitch))
