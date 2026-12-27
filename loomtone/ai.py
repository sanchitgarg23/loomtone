"""The two optional online helpers: an OpenAI arranger and a ModelsLab audio render."""
import os
import random
import time

import httpx
from pydantic import BaseModel

from .plan import KEYS, MAX_SECONDS, Layer, Mode, Section, Style, TrackPlan

MODELSLAB = "https://modelslab.com/api/v6/voice"
MAX_AUDIO_BYTES = 50 * 1024 * 1024


class OnlineError(Exception):
    """A problem worth showing to the person, in plain words."""


class DraftSection(BaseModel):
    name: str
    bars: int
    layers: list[Layer]


class Draft(BaseModel):
    title: str
    style: Style
    key: str
    mode: Mode
    bpm: int
    sections: list[DraftSection]


ARRANGER = f"""You arrange short instrumental tracks for a small synthesiser with four parts: drums, bass, chords, melody.
Read the description and choose the closest style, key, mode, tempo (50-180) and a list of sections.
Keys are one of: {', '.join(KEYS)}. Use 2 to 8 sections of 2 to 16 bars each.
A track lasts bars * 240 / bpm seconds; get as close as you can to the requested length.
Shape it: start sparse, add parts, take something away before the peak, then resolve. Not every section needs every part.
Leave out any part the person says they do not want. Give it an evocative two or three word title."""


def arrange_with_ai(text: str, seconds: int) -> TrackPlan:
    from openai import OpenAI, OpenAIError

    try:
        reply = OpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=40, max_retries=1).chat.completions.parse(
            model=os.getenv("OPENAI_MODEL") or "gpt-4o-mini",
            response_format=Draft,
            messages=[{"role": "system", "content": ARRANGER},
                      {"role": "user", "content": f"Length: {seconds} seconds\nDescription: {text}"}],
        )
    except OpenAIError as e:
        raise OnlineError(f"OpenAI did not answer ({type(e).__name__}).") from e
    draft = reply.choices[0].message.parsed
    if draft is None:
        raise OnlineError("OpenAI declined to arrange this description.")
    return from_draft(draft)


def from_draft(draft: Draft) -> TrackPlan:
    """Bring a model's answer inside the limits instead of trusting its numbers."""
    bpm = max(50, min(180, draft.bpm))
    room = int(MAX_SECONDS * bpm / 240)
    sections = []
    for s in draft.sections[:12]:
        bars = max(1, min(32, s.bars, room))
        if room <= 0:
            break
        sections.append(Section(name=s.name.strip()[:24] or "Part", bars=bars, layers=list(dict.fromkeys(s.layers))))
        room -= bars
    try:
        return TrackPlan(title=draft.title.strip()[:80] or "Untitled", style=draft.style,
                         key=draft.key if draft.key in KEYS else "C", mode=draft.mode, bpm=bpm,
                         seed=random.randrange(2**31), sections=sections)
    except ValueError as e:
        raise OnlineError("OpenAI returned an arrangement that could not be used.") from e


def _call(client: httpx.Client, url: str, body: dict) -> dict:
    try:
        r = client.post(url, json=body)
        r.raise_for_status()
        data = r.json()
    except httpx.HTTPStatusError as e:
        raise OnlineError(f"ModelsLab returned error {e.response.status_code}.") from e
    except (httpx.HTTPError, ValueError) as e:
        raise OnlineError("ModelsLab could not be reached.") from e
    if not isinstance(data, dict) or data.get("status") in ("error", "failed"):
        detail = data.get("message") if isinstance(data, dict) else None
        raise OnlineError(f"ModelsLab: {str(detail or 'the request failed')[:200]}")
    return data


def _download(client: httpx.Client, url: str) -> bytes | None:
    """The audio, or None while the file is not there yet."""
    if not str(url).startswith("https://"):
        raise OnlineError("ModelsLab returned an unexpected file address.")
    try:
        with client.stream("GET", url, follow_redirects=True) as r:
            if r.status_code in (403, 404):
                return None
            r.raise_for_status()
            kind = r.headers.get("content-type", "")
            if not kind.startswith(("audio/", "application/octet-stream", "binary/octet-stream")):
                raise OnlineError("ModelsLab returned a file that is not audio.")
            data = bytearray()
            for chunk in r.iter_bytes():
                data += chunk
                if len(data) > MAX_AUDIO_BYTES:
                    raise OnlineError("The file from ModelsLab is too large.")
            return bytes(data)
    except httpx.HTTPError as e:
        raise OnlineError("The finished audio could not be downloaded.") from e


def render_in_cloud(prompt: str, *, client: httpx.Client | None = None, patience: float = 240, pause: float = 4) -> tuple[bytes, str]:
    """Ask ModelsLab for a track and wait for it. Returns the audio and its file extension."""
    key = os.environ["MODELSLAB_API_KEY"]
    with client or httpx.Client(timeout=60) as http:
        data = _call(http, f"{MODELSLAB}/music_gen", {"key": key, "prompt": prompt, "base64": False, "temp": False})
        job, deadline = data.get("id"), time.monotonic() + patience
        while True:
            links = data.get("output") if data.get("status") == "success" else None
            if links:
                url = links[0] if isinstance(links, list) else links
                if audio := _download(http, url):
                    return audio, "wav" if audio[:4] == b"RIFF" else "mp3"
            if time.monotonic() > deadline:
                raise OnlineError("ModelsLab is still working on it after four minutes. Try again later.")
            if not links and not job:
                raise OnlineError("ModelsLab did not return a track.")
            time.sleep(pause)
            if not links:
                data = _call(http, f"{MODELSLAB}/fetch/{job}", {"key": key})
