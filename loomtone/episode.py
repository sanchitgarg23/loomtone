"""Mixes spoken lines with Loomtone's own music: theme in, quiet bed under the voices, theme out."""
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .compose import compose
from .plan import STYLES, Section, TrackPlan
from .script import Line
from .synth import RATE, master, render_stems, to_wav
from .voice import speak

INTRO, OUTRO = 5.5, 7.0  # seconds of music alone
THEME_LEVEL, BED_LEVEL = 0.5, 0.055


def theme_plan(style: str, seed: int) -> TrackPlan:
    layers = ["melody", "chords", "bass"] + ([] if style == "ambient" else ["drums"])
    return TrackPlan(title="Theme", style=style, key="C", mode=STYLES[style]["mode"], bpm=STYLES[style]["bpm"], seed=seed,
                     sections=[Section(name="Theme", bars=8, layers=layers)])


def _loop(audio: np.ndarray, samples: int) -> np.ndarray:
    """One pass of a loop, with its reverb tail folded over the start so repeats join up."""
    one = audio[:, :samples].astype(np.float32)
    tail = audio[:, samples:]
    one[:, : tail.shape[1]] += tail
    return one


def _add_music(out: np.ndarray, loop: np.ndarray, times: list[float], levels: list[float]):
    """Mix a repeating loop in, ten seconds at a time so long episodes need little memory."""
    step = 10 * RATE
    for a in range(0, out.shape[1], step):
        at = np.arange(a, min(a + step, out.shape[1]))
        gain = np.interp(at / RATE, times, levels).astype(np.float32)
        if gain.any():
            out[:, a:a + step] += loop[:, at % loop.shape[1]] * gain


def mix(voices: list[np.ndarray], speakers: list[str], style: str, seed: int, bed: bool) -> tuple[np.ndarray, list[float]]:
    starts, at = [], INTRO
    for i, sound in enumerate(voices):
        if i:
            at += 0.55 if speakers[i] != speakers[i - 1] else 0.3
        starts.append(at)
        at += len(sound) / RATE
    end, total = at, int((at + OUTRO) * RATE)

    plan = theme_plan(style, seed)
    stems = render_stems(plan, compose(plan))
    size = int(plan.seconds * RATE)
    out = np.zeros((2, total), dtype=np.float32)
    # The gain curve moves between theme and bed over about a second.
    _add_music(out, _loop(master(stems), size), [0, INTRO - 1.4, INTRO + 0.4, end - 0.3, end + 0.9, end + OUTRO - 3.5, end + OUTRO],
               [THEME_LEVEL, THEME_LEVEL, 0, 0, THEME_LEVEL, THEME_LEVEL, 0])
    if bed:
        quiet = master({k: v for k, v in stems.items() if k in ("chords", "bass")})
        _add_music(out, _loop(quiet, size), [0, INTRO - 1.4, INTRO + 0.4, end - 0.3, end + 0.9], [0, 0, BED_LEVEL, BED_LEVEL, 0])
    for sound, start, who in zip(voices, starts, speakers):
        i = int(start * RATE)
        left, right = (1.0, 0.86) if who == "A" else (0.86, 1.0)  # a little apart, as if at one table
        out[0, i:i + len(sound)] += sound * left
        out[1, i:i + len(sound)] += sound * right
    peak = max(float(out.max()), -float(out.min()))
    if peak > 0.95:
        out *= 0.95 / peak
    return out, [round(s, 2) for s in starts]


def compress(wav: bytes) -> tuple[bytes, str]:
    """An MP3 or M4A if this computer can make one; otherwise the WAV as it is."""
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder, "in.wav")
        source.write_bytes(wav)
        for tool, extension, options in (
            ("ffmpeg", "mp3", ["-y", "-loglevel", "error", "-i", str(source), "-b:a", "128k"]),
            ("afconvert", "m4a", ["-f", "m4af", "-d", "aac", "-b", "128000", str(source)])):
            target = Path(folder, f"out.{extension}")
            if shutil.which(tool):
                try:
                    subprocess.run([tool, *options, str(target)], check=True, capture_output=True, timeout=180)
                    return target.read_bytes(), extension
                except (OSError, subprocess.SubprocessError):
                    continue
    return wav, "wav"


def record(lines: list[Line], voices: dict[str, str], style: str, seed: int, bed: bool) -> tuple[bytes, str, float, list[float]]:
    with ThreadPoolExecutor(4) as pool:
        spoken = list(pool.map(lambda l: speak(voices[l.speaker], l.text), lines))
    audio, starts = mix(spoken, [l.speaker for l in lines], style, seed, bed)
    data, extension = compress(to_wav(audio))
    return data, extension, audio.shape[1] / RATE, starts
