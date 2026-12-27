"""The web server: plan a track, render it, keep it."""
import errno
import io
import os
import random
import re
import shutil
import sqlite3
import zipfile
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import ai, article, episode, script, voice
from .compose import compose
from .library import Library
from .midi import to_midi
from .plan import KEYS, STYLES, Style, TrackPlan, make_title, plan_from_text
from .synth import master, render_stems, to_wav

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
load_dotenv(ROOT / ".env")

AUDIO_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4"}

app = FastAPI(title="Loomtone")
library = Library(Path(os.getenv("LOOMTONE_DATA") or ROOT / "data"))


MIN_FREE = 300 * 1024 * 1024
DISK_FULL = "Your disk is almost full, so nothing was saved. Free up some space and try again."


@app.exception_handler(OSError)
@app.exception_handler(sqlite3.OperationalError)
def storage_problem(request, error):
    full = getattr(error, "errno", None) == errno.ENOSPC or "disk is full" in str(error)
    return JSONResponse({"detail": DISK_FULL if full else "Loomtone could not read or save a file. Try again."}, 507 if full else 500)


def _need_space():
    if shutil.disk_usage(library.audio).free < MIN_FREE:
        raise HTTPException(507, DISK_FULL)


class PlanRequest(BaseModel):
    prompt: str = Field(max_length=1000)
    seconds: int = Field(default=45, ge=10, le=180)
    use_ai: bool = False


class RenderRequest(BaseModel):
    plan: TrackPlan
    prompt: str = Field(default="", max_length=1000)


class CloudRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=1000)


class ScriptRequest(BaseModel):
    source: str = Field(min_length=4, max_length=200_000)
    length: Literal["short", "medium", "long"] = "short"
    use_ai: bool = False


class EpisodeRequest(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    lines: list[script.Line] = Field(min_length=1, max_length=200)
    voices: dict[Literal["A", "B"], str]
    style: Style = "lofi"
    bed: bool = True
    source: str = Field(default="", max_length=2000)

    @field_validator("lines")
    @classmethod
    def not_too_long(cls, lines):
        if sum(len(l.text) for l in lines) > script.MAX_SCRIPT:
            raise ValueError("The script is too long. Keep it under about 13 minutes of speech.")
        if not all(re.search(r"\w", l.text) for l in lines):
            raise ValueError("One line has no words in it. Fill it in or remove it.")
        return lines


class TrackEdit(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=80)
    starred: bool | None = None


def _track(track_id: str) -> dict:
    track = library.get(track_id)
    if not track:
        raise HTTPException(404, "That track is no longer in the library.")
    return track


def _plan(track: dict) -> TrackPlan:
    if not track["plan"]:
        raise HTTPException(409, "This one is audio only, so there are no notes or stems to export.")
    return TrackPlan(**{**track["plan"], "title": track["title"]})


def _attachment(track: dict, suffix: str) -> dict:
    name = re.sub(r"[^A-Za-z0-9]+", "-", track["title"]).strip("-").lower() or "track"
    return {"Content-Disposition": f'attachment; filename="{name}{suffix}"'}


@app.get("/api/status")
def status():
    return {"arranger": bool(os.getenv("OPENAI_API_KEY")), "cloud": bool(os.getenv("MODELSLAB_API_KEY")),
            "styles": list(STYLES), "keys": KEYS, "voices": voice.available()}


@app.post("/api/plan")
def make_plan(req: PlanRequest):
    if req.use_ai and os.getenv("OPENAI_API_KEY"):
        try:
            return {"plan": ai.arrange_with_ai(req.prompt, req.seconds), "source": "ai", "note": None}
        except ai.OnlineError as e:
            return {"plan": plan_from_text(req.prompt, req.seconds), "source": "local",
                    "note": f"{e} Arranged on this computer instead."}
    return {"plan": plan_from_text(req.prompt, req.seconds), "source": "local", "note": None}


@app.post("/api/tracks", status_code=201)
def render(req: RenderRequest):
    _need_space()
    plan = req.plan
    audio = to_wav(master(render_stems(plan, compose(plan))))
    return library.add(title=plan.title, prompt=req.prompt, engine="local", audio=audio, extension="wav",
                       plan=plan.model_dump(), seconds=plan.seconds)


@app.post("/api/cloud", status_code=201)
def cloud(req: CloudRequest):
    _need_space()
    if not os.getenv("MODELSLAB_API_KEY"):
        raise HTTPException(409, "Add MODELSLAB_API_KEY to the .env file to use cloud renders.")
    try:
        audio, extension = ai.render_in_cloud(req.prompt)
    except ai.OnlineError as e:
        raise HTTPException(502, str(e)) from e
    return library.add(title=make_title(hash(audio)), prompt=req.prompt, engine="cloud", audio=audio, extension=extension)


@app.post("/api/script")
def write_script(req: ScriptRequest):
    try:
        post = article.read(req.source)
    except article.ArticleError as e:
        raise HTTPException(422, str(e)) from e
    note = None
    if req.use_ai and os.getenv("OPENAI_API_KEY"):
        try:
            return {**script.write_with_ai(post, req.length).model_dump(), "source": post.source, "note": None}
        except ai.OnlineError as e:
            note = f"{e} Picked out the key sentences instead."
    try:
        return {**script.write_locally(post, req.length).model_dump(), "source": post.source, "note": note}
    except ai.OnlineError as e:
        raise HTTPException(422, str(e)) from e


@app.post("/api/episodes", status_code=201)
def record_episode(req: EpisodeRequest):
    _need_space()
    known = {v["id"] for v in voice.available()}
    if not known:
        raise HTTPException(409, "No voices found. Use a Mac, or add OPENAI_API_KEY to the .env file.")
    if set(req.voices) != {"A", "B"} or not set(req.voices.values()) <= known:
        raise HTTPException(422, "Pick a voice for both presenters.")
    try:
        audio, extension, seconds, starts = episode.record(req.lines, req.voices, req.style, random.randrange(2**31), req.bed)
    except ai.OnlineError as e:
        raise HTTPException(502, str(e)) from e
    saved = {"lines": [{**l.model_dump(), "start": s} for l, s in zip(req.lines, starts)],
             "voices": req.voices, "style": req.style, "bed": req.bed, "source": req.source}
    return library.add(title=req.title, prompt=req.source, engine="episode", audio=audio, extension=extension,
                       seconds=seconds, script=saved)


@app.get("/api/tracks")
def tracks():
    return library.all()


@app.get("/api/tracks/{track_id}/notes")
def notes(track_id: str):
    return [[n.layer, round(n.start, 3), round(n.length, 3), n.pitch] for n in compose(_plan(_track(track_id)))]


@app.patch("/api/tracks/{track_id}")
def edit(track_id: str, req: TrackEdit):
    _track(track_id)
    return library.update(track_id, req.title, req.starred)


@app.delete("/api/tracks/{track_id}", status_code=204)
def remove(track_id: str):
    _track(track_id)
    library.remove(track_id)


@app.get("/api/tracks/{track_id}/audio")
def audio(track_id: str, download: bool = False):
    track = _track(track_id)
    path = library.audio / track["file"]
    if not path.exists():
        raise HTTPException(404, "The audio file for this track is missing.")
    return FileResponse(path, media_type=AUDIO_TYPES[path.suffix],
                        headers=_attachment(track, path.suffix) if download else None)


@app.get("/api/tracks/{track_id}/midi")
def midi(track_id: str):
    track = _track(track_id)
    plan = _plan(track)
    return Response(to_midi(plan, compose(plan)), media_type="audio/midi", headers=_attachment(track, ".mid"))


@app.get("/api/tracks/{track_id}/stems")
def stems(track_id: str):
    track = _track(track_id)
    plan = _plan(track)
    parts = render_stems(plan, compose(plan))
    # One shared level, so the stems keep their balance when stacked in a mixer.
    peak = max(float(abs(p).max()) for p in parts.values()) or 1
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as z:
        for layer, part in parts.items():
            z.writestr(f"{layer}.wav", to_wav(part / peak * 0.9))
    return Response(buffer.getvalue(), media_type="application/zip", headers=_attachment(track, "-stems.zip"))


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
