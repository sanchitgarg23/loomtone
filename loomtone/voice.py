"""Spoken audio, from the Mac's built-in voices or from OpenAI."""
import os
import re
import shutil
import subprocess
import tempfile
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np

from .ai import OnlineError
from .synth import RATE

# Joke voices and old robotic ones that nobody wants to hear an article in.
SKIP = set("""Albert Bahh Bells Boing Bubbles Cellos Wobble Fred Jester Junior Kathy Organ Superstar Ralph Trinoids Whisper
Zarvox""".split()) | {"Bad News", "Good News"}
OPENAI_VOICES = ["alloy", "ash", "coral", "echo", "nova", "onyx", "sage", "shimmer"]
ACCENTS = {"en_US": "American", "en_GB": "British", "en_IN": "Indian", "en_AU": "Australian", "en_IE": "Irish",
           "en_ZA": "South African", "hi_IN": "Hindi"}


def parse_voices(listing: str) -> list[dict]:
    found = {}
    for line in listing.splitlines():
        m = re.match(r"(.+?)\s+([a-z]{2}_[A-Z]{2})\s+#", line)
        if m and m[2] in ACCENTS and m[1] not in SKIP:
            found[m[1]] = {"id": f"mac:{m[1]}", "name": f"{m[1].split(' (')[0]} ({ACCENTS[m[2]]})"}
    return sorted(found.values(), key=lambda v: v["name"])


@lru_cache(maxsize=1)
def mac_voices() -> list[dict]:
    if not shutil.which("say"):
        return []
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_voices(out.stdout)


def available() -> list[dict]:
    online = [{"id": f"openai:{v}", "name": f"{v.title()} (OpenAI)"} for v in OPENAI_VOICES]
    return (online if os.getenv("OPENAI_API_KEY") else []) + mac_voices()


def _mac(name: str, text: str) -> np.ndarray:
    # "[[...]]" is a command to the Mac speech engine, so it never reaches it from an article.
    text = re.sub(r"\[\[|\]\]", " ", text)
    with tempfile.TemporaryDirectory() as folder:
        words, sound = Path(folder, "line.txt"), Path(folder, "line.wav")
        words.write_text(text, encoding="utf-8")
        try:
            subprocess.run(["say", "-v", name, "-f", str(words), "-o", str(sound), "--file-format=WAVE",
                            f"--data-format=LEI16@{RATE}"], check=True, capture_output=True, timeout=180)
            with wave.open(str(sound)) as f:
                pcm = f.readframes(f.getnframes())
        except (OSError, subprocess.SubprocessError, wave.Error, EOFError) as e:
            raise OnlineError(f"The voice {name} could not read a line. Try another voice.") from e
    return np.frombuffer(pcm, "<i2").astype(np.float32) / 32768


def _openai(name: str, text: str) -> np.ndarray:
    from openai import OpenAI, OpenAIError

    try:
        pcm = OpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=90, max_retries=2).audio.speech.create(
            model=os.getenv("OPENAI_VOICE_MODEL") or "gpt-4o-mini-tts", voice=name, input=text, response_format="pcm").content
    except OpenAIError as e:
        raise OnlineError(f"OpenAI could not record a line ({type(e).__name__}).") from e
    sound = np.frombuffer(pcm[: len(pcm) // 2 * 2], "<i2").astype(np.float32) / 32768  # 24 kHz mono
    at = np.arange(int(len(sound) * RATE / 24_000)) * 24_000 / RATE
    return np.interp(at, np.arange(len(sound)), sound).astype(np.float32) if len(sound) else sound


def level(sound: np.ndarray) -> np.ndarray:
    """Trim silence and bring every voice to the same loudness."""
    loud = np.flatnonzero(np.abs(sound) > 0.01)
    if not len(loud):
        raise OnlineError("One line came back silent. That voice may not speak this language; try another.")
    sound = sound[max(0, loud[0] - 800): loud[-1] + 3000]
    speech = sound[np.abs(sound) > 0.02]
    rms = float(np.sqrt((speech**2).mean())) if len(speech) else 0.1
    return np.tanh(sound * 0.17 / rms).astype(np.float32)


def speak(voice: str, text: str) -> np.ndarray:
    engine, _, name = voice.partition(":")
    return level((_openai if engine == "openai" else _mac)(name, text))
