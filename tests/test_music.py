import io
import struct
import wave

import numpy as np
import pytest
from pydantic import ValidationError

from loomtone.compose import SCALES, compose
from loomtone.midi import _varint, to_midi
from loomtone.plan import KEYS, STYLES, TrackPlan, plan_from_text
from loomtone.synth import RATE, TAIL, master, render_stems, to_wav


def test_prompt_details_are_respected():
    p = plan_from_text("Dark synthwave at 110 bpm in F# minor, no drums or bass", seed=1)
    assert (p.style, p.bpm, p.key, p.mode) == ("synthwave", 110, "F#", "minor")
    assert {l for s in p.sections for l in s.layers} == {"melody", "chords"}


@pytest.mark.parametrize("text,key", [("in Bb major", "A#"), ("in E flat minor", "D#"), ("in Cb major", "B"), ("in c minor", "C")])
def test_keys(text, key):
    assert plan_from_text(text, seed=1).key == key


@pytest.mark.parametrize("text", ["", "🎹", "zzz", "no drums, no bass, no chords, no melody", "only melody without drums, bass, chords", "999 bpm house 900 seconds"])
def test_odd_prompts_still_make_a_plan(text):
    assert plan_from_text(text, seed=1).sections


@pytest.mark.parametrize("seconds", [10, 20, 45, 90, 180])
@pytest.mark.parametrize("style", STYLES)
def test_length_is_close(style, seconds):
    p = plan_from_text(style, seconds, seed=2)
    assert abs(p.seconds - seconds) <= 480 / p.bpm


@pytest.mark.parametrize("style", STYLES)
def test_notes_stay_in_scale_and_in_time(style):
    for seed in range(8):
        p = plan_from_text(style, 60, seed=seed)
        scale = {(KEYS.index(p.key) + s) % 12 for s in SCALES[p.mode]}
        for n in compose(p):
            assert 0 <= n.start < p.bars * 4 and 0 < n.pitch < 128 and 0 < n.velocity <= 1
            if n.layer in ("chords", "melody"):
                assert n.pitch % 12 in scale


def test_same_plan_same_track_and_takes_are_isolated():
    p = plan_from_text("house", seed=5)
    again = p.model_copy(update={"takes": {"melody": 1}})
    a, b = compose(p), compose(again)
    assert a == compose(p)
    pick = lambda notes, melody: [n for n in notes if (n.layer == "melody") == melody]
    assert pick(a, False) == pick(b, False)
    assert pick(a, True) != pick(b, True)


@pytest.mark.parametrize("style", STYLES)
def test_audio_is_clean(style):
    p = plan_from_text(style, 15, seed=3)
    mix = master(render_stems(p, compose(p)))
    assert np.isfinite(mix).all() and 0.5 < np.abs(mix).max() <= 0.93
    assert abs(mix.mean()) < 0.01
    with wave.open(io.BytesIO(to_wav(mix))) as f:
        assert f.getnchannels() == 2 and f.getframerate() == RATE
        assert abs(f.getnframes() / RATE - p.seconds - TAIL) < 0.01


def test_bad_plans_are_refused():
    good = plan_from_text("lofi", seed=1).model_dump()
    for change in ({"bpm": 500}, {"key": "H"}, {"sections": []}, {"sections": [{"name": "A", "bars": 4, "layers": []}]},
                   {"sections": [{"name": "A", "bars": 32, "layers": ["bass"]}] * 12}):
        with pytest.raises(ValidationError):
            TrackPlan(**{**good, **change})


def test_midi_structure():
    assert _varint(0) == b"\x00" and _varint(128) == b"\x81\x00" and _varint(480) == b"\x83\x60"
    p = plan_from_text("chiptune", seed=1)
    data = to_midi(p, compose(p))
    assert data[:4] == b"MThd"
    count, at = struct.unpack(">H", data[10:12])[0], 14
    for _ in range(count):
        assert data[at:at + 4] == b"MTrk"
        size = struct.unpack(">I", data[at + 4:at + 8])[0]
        assert data[at + 8 + size - 3: at + 8 + size] == b"\xff\x2f\x00"
        at += 8 + size
    assert at == len(data) and count == 5
