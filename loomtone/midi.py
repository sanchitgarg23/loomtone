"""Writes a standard MIDI file (type 1) so a track can be opened in any music software."""
import struct

from .compose import Note
from .plan import LAYERS, TrackPlan

TICKS = 480
CHANNEL = {"melody": 0, "chords": 1, "bass": 2, "drums": 9}
PROGRAM = {"melody": 11, "chords": 4, "bass": 33}


def _varint(n: int) -> bytes:
    out = [n & 0x7F]
    while n := n >> 7:
        out.append(n & 0x7F | 0x80)
    return bytes(reversed(out))


def _track(events: list[tuple[int, int, bytes]]) -> bytes:
    body, now = b"", 0
    for tick, _, data in sorted(events):
        body += _varint(tick - now) + data
        now = tick
    body += b"\x00\xff\x2f\x00"
    return b"MTrk" + struct.pack(">I", len(body)) + body


def _text(kind: int, text: str) -> bytes:
    raw = text.encode()
    return bytes([0xFF, kind]) + _varint(len(raw)) + raw


def to_midi(plan: TrackPlan, notes: list[Note]) -> bytes:
    head = [(0, 0, _text(3, plan.title)),
            (0, 0, b"\xff\x51\x03" + round(60_000_000 / plan.bpm).to_bytes(3, "big"))]
    at = 0
    for s in plan.sections:
        head.append((at, 0, _text(6, s.name)))
        at += s.bars * 4 * TICKS
    tracks = [_track(head)]
    for layer in reversed(LAYERS):
        ch, events = CHANNEL[layer], [(0, 0, _text(3, layer.title()))]
        if layer in PROGRAM:
            events.append((0, 0, bytes([0xC0 | ch, PROGRAM[layer]])))
        for n in notes:
            if n.layer == layer:
                start = round(n.start * TICKS)
                end = max(start + 1, round((n.start + n.length) * TICKS))
                events.append((start, 2, bytes([0x90 | ch, n.pitch, max(1, min(127, round(n.velocity * 127)))])))
                events.append((end, 1, bytes([0x80 | ch, n.pitch, 0])))  # note-offs sort before note-ons
        tracks.append(_track(events))
    return b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), TICKS) + b"".join(tracks)
