"""The TrackPlan: everything needed to rebuild a track, and how to get one from a sentence."""
import random
import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Layer = Literal["drums", "bass", "chords", "melody"]
Style = Literal["lofi", "synthwave", "house", "ambient", "cinematic", "chiptune"]
Mode = Literal["major", "minor", "dorian", "lydian"]

LAYERS: tuple[Layer, ...] = ("melody", "chords", "bass", "drums")
KEYS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLATS = {"DB": "C#", "EB": "D#", "GB": "F#", "AB": "G#", "BB": "A#", "CB": "B", "FB": "E"}
MAX_SECONDS = 180

STYLES: dict[str, dict] = {
    "lofi": {"bpm": 78, "mode": "dorian", "words": "lofi lo-fi chill chillhop study rainy coffee cozy relaxed mellow jazzy"},
    "synthwave": {"bpm": 104, "mode": "minor", "words": "synthwave retrowave 80s eighties neon retro driving outrun cyberpunk"},
    "house": {"bpm": 122, "mode": "minor", "words": "house dance club edm techno party disco workout upbeat electronic"},
    "ambient": {"bpm": 64, "mode": "lydian", "words": "ambient calm meditation sleep space drone peaceful floating yoga atmospheric"},
    "cinematic": {"bpm": 84, "mode": "minor", "words": "cinematic epic film movie orchestral classical trailer dramatic strings piano score"},
    "chiptune": {"bpm": 140, "mode": "major", "words": "chiptune 8-bit 8bit game arcade pixel nintendo videogame"},
}
MODE_WORDS = {
    "major": "happy joyful bright cheerful sunny uplifting triumphant playful",
    "minor": "sad dark melancholy melancholic tense lonely angry moody scary",
    "lydian": "dreamy magical wonder ethereal",
}
LAYER_WORDS = {
    "drums": "drums drum beat beats percussion",
    "bass": "bass bassline",
    "chords": "chords chord pads pad",
    "melody": "melody lead",
}


class Section(BaseModel):
    name: str = Field(min_length=1, max_length=24)
    bars: int = Field(ge=1, le=32)
    layers: list[Layer] = Field(max_length=4)


class TrackPlan(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    style: Style
    key: str
    mode: Mode
    bpm: int = Field(ge=50, le=180)
    seed: int = Field(ge=0, le=2**31)
    # Bumping one number re-rolls that layer and leaves the others exactly as they were.
    takes: dict[Layer, int] = Field(default_factory=dict)
    sections: list[Section] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def check(self):
        if self.key not in KEYS:
            raise ValueError(f"key must be one of {', '.join(KEYS)}")
        if self.seconds > MAX_SECONDS + 10:
            raise ValueError(f"Tracks can be up to {MAX_SECONDS} seconds. Use fewer bars or a faster tempo.")
        if not any(s.layers for s in self.sections):
            raise ValueError("Turn on at least one part before rendering.")
        return self

    @property
    def bars(self) -> int:
        return sum(s.bars for s in self.sections)

    @property
    def seconds(self) -> float:
        return self.bars * 240 / self.bpm


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9][a-z0-9-]*", text.lower()))


def _best(words: set[str], table: dict[str, str]) -> str | None:
    scores = {name: len(words & set(vocab.split())) for name, vocab in table.items()}
    top = max(scores, key=scores.get)
    return top if scores[top] else None


def _silenced(text: str) -> set[str]:
    """Layers the person asked to leave out: 'no drums', 'without bass or drums'."""
    out = set()
    for clause in re.findall(r"\b(?:no|without)\s+([^,.;]+)", text.lower()):
        for part in re.split(r"\s+(?:or|and)\s+", clause):
            first = re.sub(r"^(?:any|a|the)\s+", "", part.strip()).split(" ")[0]
            out |= {layer for layer, vocab in LAYER_WORDS.items() if first in vocab.split()}
    return out


def requested_seconds(text: str) -> int | None:
    m = re.search(r"\b(\d{1,3})[\s-]*(seconds?|secs?|s|minutes?|mins?)\b", text.lower())
    if not m:
        return None
    return int(m[1]) * (60 if m[2].startswith("min") else 1)


def arrange(seconds: float, bpm: int, style: str, muted: set[str] = frozenset()) -> list[Section]:
    """Split a duration into sections, in two-bar blocks, that build up and come back down."""
    seconds = max(10, min(MAX_SECONDS, seconds))
    blocks = max(2, round(seconds * bpm / 480))
    if blocks < 5:
        shape = [("Intro", 1), ("Theme", 3)]
    elif blocks < 10:
        shape = [("Intro", 1), ("Verse", 2), ("Chorus", 3), ("Outro", 1)]
    else:
        shape = [("Intro", 1), ("Verse", 3), ("Chorus", 3), ("Bridge", 2), ("Chorus", 3), ("Outro", 1)]
    total = sum(w for _, w in shape)
    sizes = [max(1, int(blocks * w / total)) for _, w in shape]
    order = sorted(range(len(shape)), key=lambda i: -shape[i][1])
    for i in range(blocks - sum(sizes)):
        sizes[order[i % len(order)]] += 1

    parts = {
        "Intro": ["chords", "melody"] if style == "ambient" else ["chords", "drums"],
        "Verse": ["chords", "bass", "drums"],
        "Bridge": ["melody", "chords"],
        "Outro": ["chords", "bass"],
    }
    sections = []
    for (name, _), size in zip(shape, sizes):
        layers = [l for l in parts.get(name, list(LAYERS)) if l not in muted]
        if style == "ambient" and "drums" in layers:
            layers.remove("drums")
        left = size * 2
        while left:  # a very long section is split so it stays within the 32-bar limit
            sections.append(Section(name=name, bars=min(32, left), layers=layers))
            left -= min(32, left)
    return sections


def make_title(seed: int) -> str:
    rng = random.Random(f"title:{seed}")
    first = "Paper Copper Slow Northern Borrowed Velvet Hollow Second Salt Quiet Electric Saffron Late Folded".split()
    last = "Lanterns Harbour Signal Monsoon Orbit Garden Static Staircase Tide Postcard Engine Kites Window Mile".split()
    return f"{rng.choice(first)} {rng.choice(last)}"


def plan_from_text(text: str, seconds: int = 45, seed: int | None = None) -> TrackPlan:
    seed = random.randrange(2**31) if seed is None else seed
    words = _words(text)
    style = _best(words, {k: v["words"] for k, v in STYLES.items()}) or "lofi"
    preset = STYLES[style]
    mode = _best(words, MODE_WORDS) or preset["mode"]

    bpm = preset["bpm"]
    if m := re.search(r"\b(\d{2,3})\s*bpm\b", text.lower()):
        bpm = int(m[1])
    elif words & {"fast", "energetic", "frantic", "quick"}:
        bpm += 16
    elif words & {"slow", "sleepy", "gentle", "lazy"}:
        bpm -= 12
    bpm = max(50, min(180, bpm))

    key = random.Random(f"key:{seed}").choice(KEYS)
    if m := re.search(r"\b([A-Ga-g])(#|b|\s?sharp|\s?flat)?\s+(major|minor|dorian|lydian)\b", text):
        accidental = {"#": "#", "sharp": "#", "b": "B", "flat": "B"}.get((m[2] or "").strip(), "")
        name = m[1].upper() + accidental
        name = {"E#": "F", "B#": "C"}.get(name, FLATS.get(name, name))
        key, mode = name, m[3]

    muted = _silenced(text)
    if len(muted) == len(LAYERS):
        muted = set()
    sections = arrange(requested_seconds(text) or seconds, bpm, style, muted)
    if not any(s.layers for s in sections):
        sections[0].layers = [l for l in LAYERS if l not in muted]
    return TrackPlan(title=make_title(seed), style=style, key=key, mode=mode, bpm=bpm, seed=seed, sections=sections)
