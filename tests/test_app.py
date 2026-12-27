import io
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from loomtone import ai
from loomtone.app import app, library

client = TestClient(app)


def make(prompt="short lofi"):
    plan = client.post("/api/plan", json={"prompt": prompt, "seconds": 10}).json()["plan"]
    r = client.post("/api/tracks", json={"plan": plan, "prompt": prompt})
    assert r.status_code == 201
    return r.json()


def test_a_track_from_start_to_finish():
    t = make()
    url = f"/api/tracks/{t['id']}"
    assert client.get("/").status_code == 200
    assert client.get(url + "/audio").content[:4] == b"RIFF"
    assert client.get(url + "/audio", headers={"Range": "bytes=0-99"}).status_code == 206
    assert client.get(url + "/midi").content[:4] == b"MThd"
    names = zipfile.ZipFile(io.BytesIO(client.get(url + "/stems").content)).namelist()
    assert sorted(names) == ["bass.wav", "chords.wav", "drums.wav", "melody.wav"]
    assert client.get(url + "/notes").json()
    edited = client.patch(url, json={"title": 'Ünï "x"\r\n/..', "starred": True}).json()
    assert edited["starred"] and edited["title"].startswith("Ün")
    assert client.get(url + "/midi").status_code == 200
    assert client.get("/api/tracks").json()[0]["id"] == t["id"]
    assert client.delete(url).status_code == 204
    assert client.get(url + "/audio").status_code == 404
    assert not (library.audio / t["file"]).exists()


def test_bad_requests():
    assert client.post("/api/tracks", json={"plan": {}}).status_code == 422
    assert client.delete("/api/tracks/nope").status_code == 404
    assert client.post("/api/cloud", json={"prompt": "hello"}).status_code == 409


def test_ai_failure_falls_back(monkeypatch):
    def fail(*_):
        raise ai.OnlineError("OpenAI did not answer.")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(ai, "arrange_with_ai", fail)
    r = client.post("/api/plan", json={"prompt": "house", "use_ai": True}).json()
    assert r["source"] == "local" and "instead" in r["note"] and r["plan"]["style"] == "house"


def test_model_answers_are_kept_in_bounds():
    section = {"name": "A" * 90, "bars": 900, "layers": ["bass", "bass"]}
    p = ai.from_draft(ai.Draft(title="", style="house", key="H", mode="minor", bpm=9000, sections=[section] * 40))
    assert p.bpm == 180 and p.key == "C" and p.seconds <= 180 and p.sections[0].layers == ["bass"]
    with pytest.raises(ai.OnlineError):
        ai.from_draft(ai.Draft(title="x", style="house", key="C", mode="minor", bpm=100, sections=[]))


def cloud(monkeypatch, replies):
    """Run a cloud render against scripted ModelsLab replies."""
    monkeypatch.setenv("MODELSLAB_API_KEY", "test")
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return replies.pop(0)
    result = lambda: ai.render_in_cloud("x", client=httpx.Client(transport=httpx.MockTransport(handler)), pause=0, patience=5)
    return result, seen


def test_cloud_waits_for_the_right_job(monkeypatch):
    run, seen = cloud(monkeypatch, [
        httpx.Response(200, json={"status": "processing", "id": 42}),
        httpx.Response(200, json={"status": "processing"}),
        httpx.Response(200, json={"status": "success", "output": ["https://files.test/a.mp3"]}),
        httpx.Response(200, content=b"ID3music", headers={"content-type": "audio/mpeg"})])
    assert run() == (b"ID3music", "mp3")
    assert seen[1].endswith("/fetch/42")


@pytest.mark.parametrize("replies", [
    [httpx.Response(200, json={"status": "error", "message": "Invalid key"})],
    [httpx.Response(500)],
    [httpx.Response(200, json={"status": "success", "output": ["http://10.0.0.1/a"]})],
    [httpx.Response(200, json={"status": "success", "output": ["https://f.test/a"]}), httpx.Response(200, text="<html>", headers={"content-type": "text/html"})],
])
def test_cloud_problems_are_explained(monkeypatch, replies):
    run, _ = cloud(monkeypatch, replies)
    with pytest.raises(ai.OnlineError):
        run()


def test_full_disk_is_explained_and_leaves_nothing_behind(monkeypatch):
    import errno
    from types import SimpleNamespace

    from loomtone import app as server
    plan = client.post("/api/plan", json={"prompt": "lofi", "seconds": 10}).json()["plan"]
    before = sorted(library.audio.iterdir())

    def full(*_):
        raise OSError(errno.ENOSPC, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(library, "_insert", full)
        r = client.post("/api/tracks", json={"plan": plan})
        assert r.status_code == 507 and "disk" in r.json()["detail"]
    assert sorted(library.audio.iterdir()) == before
    monkeypatch.setattr(server.shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    assert client.post("/api/tracks", json={"plan": plan}).status_code == 507
