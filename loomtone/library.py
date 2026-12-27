"""Saved tracks: details in SQLite, audio files beside it."""
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4


class Library:
    def __init__(self, folder: Path):
        self.audio = folder / "audio"
        self.audio.mkdir(parents=True, exist_ok=True)
        self.db = folder / "library.db"
        with closing(self._open()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS tracks (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, prompt TEXT NOT NULL, engine TEXT NOT NULL,
                plan TEXT, file TEXT NOT NULL, seconds REAL, starred INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL)""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(tracks)")}
            if "script" not in columns:  # libraries made before podcasts existed
                db.execute("ALTER TABLE tracks ADD COLUMN script TEXT")

    def _open(self):
        db = sqlite3.connect(self.db)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _row(row) -> dict:
        track = dict(row)
        track["plan"] = json.loads(track["plan"]) if track["plan"] else None
        track["script"] = json.loads(track["script"]) if track["script"] else None
        track["starred"] = bool(track["starred"])
        return track

    def add(self, *, title, prompt, engine, audio: bytes, extension, plan=None, seconds=None, script=None) -> dict:
        track_id = uuid4().hex
        file = f"{track_id}.{extension}"
        try:
            (self.audio / file).write_bytes(audio)
            self._insert(track_id, title, prompt, engine, plan, file, seconds, script)
        except Exception:  # never leave half a track behind
            (self.audio / file).unlink(missing_ok=True)
            raise
        return self.get(track_id)

    def _insert(self, track_id, title, prompt, engine, plan, file, seconds, script):
        with closing(self._open()) as db, db:
            db.execute("""INSERT INTO tracks (id, title, prompt, engine, plan, file, seconds, script, created)
                          VALUES (?,?,?,?,?,?,?,?,?)""",
                       (track_id, title, prompt, engine, json.dumps(plan) if plan else None, file, seconds,
                        json.dumps(script) if script else None, time.time()))

    def get(self, track_id: str) -> dict | None:
        with closing(self._open()) as db:
            row = db.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
        return self._row(row) if row else None

    def all(self) -> list[dict]:
        with closing(self._open()) as db:
            rows = db.execute("SELECT * FROM tracks ORDER BY starred DESC, created DESC").fetchall()
        return [self._row(r) for r in rows]

    def update(self, track_id: str, title: str | None = None, starred: bool | None = None) -> dict | None:
        with closing(self._open()) as db, db:
            db.execute("UPDATE tracks SET title = COALESCE(?, title), starred = COALESCE(?, starred) WHERE id = ?",
                       (title, None if starred is None else int(starred), track_id))
        return self.get(track_id)

    def remove(self, track_id: str) -> bool:
        track = self.get(track_id)
        if not track:
            return False
        with closing(self._open()) as db, db:
            db.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
        (self.audio / track["file"]).unlink(missing_ok=True)
        return True
