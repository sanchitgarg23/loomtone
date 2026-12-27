"""A small software synthesiser. NumPy only, no samples."""
import io
import wave
from functools import lru_cache

import numpy as np

from .compose import HAT, KICK, OPEN_HAT, SNARE, Note
from .plan import LAYERS, TrackPlan

RATE = 44_100
TAIL = 2.0  # seconds left for the reverb to fade

# (voice, attack, release, gain) for each pitched layer.
PATCHES = {
    "lofi": {"melody": ("bell", 0.005, 0.35, 0.44), "chords": ("epiano", 0.008, 0.3, 0.24), "bass": ("round", 0.01, 0.08, 0.30)},
    "synthwave": {"melody": ("saw", 0.01, 0.2, 0.26), "chords": ("pad", 0.12, 0.5, 0.17), "bass": ("saw", 0.004, 0.05, 0.27)},
    "house": {"melody": ("pluck", 0.004, 0.2, 0.42), "chords": ("epiano", 0.004, 0.12, 0.30), "bass": ("round", 0.004, 0.05, 0.34)},
    "ambient": {"melody": ("bell", 0.03, 1.2, 0.44), "chords": ("pad", 0.9, 1.4, 0.15), "bass": ("round", 0.3, 0.8, 0.22)},
    "cinematic": {"melody": ("pluck", 0.006, 0.6, 0.46), "chords": ("pad", 0.3, 0.8, 0.15), "bass": ("pad", 0.08, 0.4, 0.22)},
    "chiptune": {"melody": ("square", 0.002, 0.03, 0.24), "chords": ("square", 0.002, 0.03, 0.14), "bass": ("triangle", 0.002, 0.03, 0.26)},
}
DRUM_GAIN = {"lofi": 0.6, "synthwave": 0.7, "house": 0.75, "ambient": 0.35, "cinematic": 0.75, "chiptune": 0.5}
REVERB = {"lofi": 0.16, "synthwave": 0.22, "house": 0.12, "ambient": 0.45, "cinematic": 0.38, "chiptune": 0.03}
PAN = {"melody": 0.18, "chords": -0.15, "bass": 0.0, "drums": 0.0}


def _harmonics(freq: float, t: np.ndarray, levels) -> np.ndarray:
    out = np.zeros_like(t)
    for k, level in levels:
        if level and freq * k < RATE * 0.45:  # stay under Nyquist: no aliasing
            out += level * np.sin(2 * np.pi * freq * k * t)
    return out


def _voice(name: str, freq: float, t: np.ndarray) -> np.ndarray:
    if name == "saw":
        levels = [(k, 0.6 / k * np.exp(-k / 9)) for k in range(1, 17)]
        return _harmonics(freq * 0.997, t, levels) + _harmonics(freq * 1.003, t, levels)
    if name == "pad":
        levels = [(k, 0.5 / k * np.exp(-k / 4)) for k in range(1, 9)]
        return sum(_harmonics(freq * d, t, levels) for d in (0.995, 1.0, 1.006))
    if name == "square":
        return _harmonics(freq, t, [(k, 0.8 / k) for k in range(1, 20, 2)])
    if name == "triangle":
        return _harmonics(freq, t, [(k, (-1) ** (k // 2) / k**2) for k in range(1, 12, 2)])
    if name == "round":
        return np.tanh(1.4 * _harmonics(freq, t, [(1, 1), (2, 0.28), (3, 0.08)]))
    if name == "epiano":
        mod = 1.3 * np.exp(-t * 5) * np.sin(2 * np.pi * freq * t)
        return np.sin(2 * np.pi * freq * t + mod) * np.exp(-t * 1.1)
    if name == "bell":
        mod = 1.1 * np.exp(-t * 7) * np.sin(2 * np.pi * freq * 3 * t)
        return np.sin(2 * np.pi * freq * t + mod) * np.exp(-t * 1.7)
    if name == "pluck":  # upper harmonics die first, as on a real string
        return sum(np.sin(2 * np.pi * freq * k * t) * np.exp(-t * (1.6 + k * 1.3)) / k
                   for k in range(1, 9) if freq * k < RATE * 0.45)
    raise ValueError(name)


@lru_cache(maxsize=512)
def _tone(voice: str, pitch: int, samples: int, attack: float, release: float) -> np.ndarray:
    total = samples + int(release * RATE)
    t = np.arange(total) / RATE
    sound = _voice(voice, 440 * 2 ** ((pitch - 69) / 12), t)
    env = np.ones(total)
    a = min(max(1, int(attack * RATE)), samples)
    env[:a] = np.linspace(0, 1, a)
    env[samples:] = np.linspace(1, 0, total - samples) ** 2
    return (sound * env).astype(np.float32)


@lru_cache(maxsize=16)
def _drum(kind: int, chip: bool) -> np.ndarray:
    length = {KICK: 0.38, SNARE: 0.24, HAT: 0.06, OPEN_HAT: 0.24}[kind]
    t = np.arange(int(length * RATE)) / RATE
    noise = np.random.default_rng(kind).uniform(-1, 1, len(t))
    if chip:
        noise = np.repeat(noise[::6], 6)[: len(t)]
    if kind == KICK:
        phase = 2 * np.pi * (48 * t + 130 / 32 * (1 - np.exp(-32 * t)))
        sound = np.sin(phase) * np.exp(-t * 9) + 0.15 * noise * np.exp(-t * 260)
    elif kind == SNARE:
        sound = 0.55 * noise * np.exp(-t * 19) + 0.5 * np.sin(2 * np.pi * 186 * t) * np.exp(-t * 26)
    else:
        bright = np.diff(noise, n=2, prepend=[0, 0])
        sound = 0.16 * bright * np.exp(-t * (75 if kind == HAT else 15))
    fade = min(200, len(sound))
    sound[-fade:] *= np.linspace(1, 0, fade)
    return sound.astype(np.float32)


@lru_cache(maxsize=4)
def _room(seconds: float) -> np.ndarray:
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    noise = np.random.default_rng(7).normal(0, 1, (2, n))
    smooth = np.cumsum(noise, axis=1)
    smooth = (smooth[:, 12:] - smooth[:, :-12]) / 12  # soften the top end
    room = smooth * np.exp(-t[12:] * 6.9 / seconds)
    return room / np.sqrt((room**2).sum(axis=1, keepdims=True))


def _reverb(dry: np.ndarray, amount: float) -> np.ndarray:
    ir = _room(1.9)
    size = 1 << (dry.shape[1] + ir.shape[1] - 1).bit_length()
    wet = np.fft.irfft(np.fft.rfft(dry, size) * np.fft.rfft(ir, size), size)[:, : dry.shape[1]]
    return dry + amount * wet


def render_stems(plan: TrackPlan, notes: list[Note]) -> dict[str, np.ndarray]:
    """One stereo array per layer, already balanced against the others."""
    beat = 60 / plan.bpm
    total = int((plan.seconds + TAIL) * RATE)
    stems = {}
    for layer in LAYERS:
        mine = [n for n in notes if n.layer == layer]
        if not mine:
            continue
        mono = np.zeros(total, dtype=np.float32)
        for n in mine:
            if layer == "drums":
                sound, gain = _drum(n.pitch, plan.style == "chiptune"), DRUM_GAIN[plan.style]
            else:
                voice, attack, release, gain = PATCHES[plan.style][layer]
                sound = _tone(voice, n.pitch, max(1, int(n.length * beat * RATE)), attack, release)
            at = int(n.start * beat * RATE)
            end = min(total, at + len(sound))
            mono[at:end] += sound[: end - at] * gain * n.velocity

        if plan.style in ("house", "synthwave") and layer in ("chords", "bass"):
            # Duck under the kick, the pumping sound these styles are known for.
            duck = np.ones(total, dtype=np.float32)
            dip = 1 - 0.6 * np.exp(-np.arange(int(0.3 * RATE)) / RATE * 11)
            for n in notes:
                if n.layer == "drums" and n.pitch == KICK:
                    at = int(n.start * beat * RATE)
                    end = min(total, at + len(dip))
                    duck[at:end] = np.minimum(duck[at:end], dip[: end - at])
            mono *= duck

        angle = (PAN[layer] + 1) * np.pi / 4
        stereo = np.stack([mono * np.cos(angle), mono * np.sin(angle)]) * np.sqrt(2)
        if layer == "melody" and plan.style != "chiptune":
            lag = int(beat * 0.75 * RATE)
            for repeat, level in ((1, 0.28), (2, 0.12)):  # ping-pong echo
                if lag * repeat < total:
                    stereo[repeat % 2, lag * repeat:] += level * mono[: total - lag * repeat]
        amount = REVERB[plan.style] * (0.25 if layer in ("bass", "drums") else 1)
        stems[layer] = _reverb(stereo, amount)
    fade = int(0.6 * RATE)
    for stem in stems.values():
        stem[:, -fade:] *= np.linspace(1, 0, fade)
    return stems


def master(stems: dict[str, np.ndarray]) -> np.ndarray:
    mix = np.sum(list(stems.values()), axis=0)
    loud = np.percentile(np.abs(mix), 99.5) or 1
    mix = np.tanh(mix / loud * 0.8)
    return mix / (np.abs(mix).max() or 1) * 0.92


def to_wav(audio: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(RATE)
        for a in range(0, audio.shape[1], 10 * RATE):  # in pieces, to keep memory low
            f.writeframes((np.clip(audio[:, a:a + 10 * RATE], -1, 1) * 32767).astype("<i2").T.tobytes())
    return buffer.getvalue()
