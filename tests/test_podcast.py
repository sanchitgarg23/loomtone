import sqlite3

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from loomtone import ai, article, episode, script, voice
from loomtone.app import app
from loomtone.library import Library
from loomtone.synth import RATE

client = TestClient(app)
POST = "Why bees matter\n\n" + "\n\n".join(
    f"Bees pollinate crop number {i} in the valley. Dr. Rao measured it for {i + 2} years. Farmers lose money when bees vanish." for i in range(30))


@pytest.fixture
def fake_voice(monkeypatch):
    said = []
    def speak(name, text):
        said.append((name, text))
        return np.sin(np.arange(RATE // 2) / 20).astype(np.float32) * 0.3
    monkeypatch.setattr(episode, "speak", speak)
    monkeypatch.setattr(voice, "available", lambda: [{"id": "mac:X", "name": "X"}, {"id": "mac:Y", "name": "Y"}])
    return said


def test_sentences_survive_abbreviations():
    assert script.sentences("Dr. Rao won. Then e.g. This happened! Done?") == ["Dr. Rao won.", "Then e.g. This happened!", "Done?"]


@pytest.mark.parametrize("length", script.WORDS)
def test_local_script_fits_and_keeps_order(length):
    s = script.write_locally(article.from_text(POST), length)
    body = " ".join(l.text for l in s.lines[2:-1])
    assert s.title == "Why bees matter" and "Why bees matter" in s.lines[0].text
    assert len(body.split()) <= script.WORDS[length]
    assert sum(len(l.text) for l in s.lines) <= script.MAX_SCRIPT
    assert {l.speaker for l in s.lines} == {"A", "B"}
    places = [POST.index(x) for x in script.sentences(body) if "crop number" in x]
    assert places == sorted(places)


def test_long_unbroken_text_is_still_valid():
    s = script.write_locally(article.from_text("word " * 1500), "long")
    assert sum(len(l.text) for l in s.lines) <= script.MAX_SCRIPT


def test_html_is_reduced_to_the_article():
    paras = "".join(f"<p>{p}</p>" for p in POST.split("\n\n")[1:8])
    a = article.from_html(f"<html><head><title>Why bees matter</title></head><body><nav><a href='/'>Home</a></nav><script>evil()</script><article><h1>Why bees matter</h1>{paras}</article></body></html>")
    text = " ".join(a.paragraphs)
    assert a.title == "Why bees matter" and "crop number 3" in text and "evil" not in text


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://localhost:8765/", "http://192.168.1.1/", "http://169.254.169.254/x", "http://[::1]/", "https://nope.invalid/"])
def test_private_and_missing_sites_are_refused(url):
    with pytest.raises(article.ArticleError):
        article.fetch(url)


def test_redirect_to_private_address_is_refused(monkeypatch):
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://127.0.0.1/"})))
    with pytest.raises(article.ArticleError, match="private"):
        article.fetch("http://93.184.215.14/", http)


def test_voice_list_and_levels():
    listing = "Samantha (English (US)) en_US    # Hi\nSamantha (English (US)) en_US    # Hi\nRishi               en_IN    # Hi\nZarvox              en_US    # Hi\nLekha               hi_IN    # x\n"
    assert [v["name"] for v in voice.parse_voices(listing)] == ["Lekha (Hindi)", "Rishi (Indian)", "Samantha (American)"]
    with pytest.raises(ai.OnlineError):
        voice.level(np.zeros(1000, dtype=np.float32))


def test_mix_puts_voices_over_quiet_music():
    tone = np.sin(np.arange(RATE * 4) / 20).astype(np.float32) * 0.4
    with_bed, starts = episode.mix([tone, tone], ["A", "B"], "lofi", 1, True)
    without, _ = episode.mix([tone, tone], ["A", "B"], "lofi", 1, False)
    assert starts == [5.5, 10.05] and np.abs(with_bed).max() <= 0.951
    rms = lambda x: float(np.sqrt((x**2).mean()))
    under = rms(with_bed[:, 7 * RATE:9 * RATE] - without[:, 7 * RATE:9 * RATE])
    assert 0 < under < rms(tone) / 5 < rms(with_bed[:, :3 * RATE])


def test_episode_from_text_to_library(fake_voice):
    draft = client.post("/api/script", json={"source": POST}).json()
    body = {"title": draft["title"], "lines": draft["lines"], "voices": {"A": "mac:X", "B": "mac:Y"}, "style": "ambient"}
    r = client.post("/api/episodes", json=body)
    assert r.status_code == 201, r.text
    t, url = r.json(), f"/api/tracks/{r.json()['id']}"
    assert t["engine"] == "episode" and t["script"]["lines"][0]["start"] == 5.5
    assert len(fake_voice) == len(draft["lines"]) and {n for n, _ in fake_voice} == {"mac:X", "mac:Y"}
    assert len(client.get(url + "/audio").content) > 1000
    assert client.get(url + "/midi").status_code == 409
    assert client.delete(url).status_code == 204


@pytest.mark.parametrize("change", [{"voices": {"A": "mac:X"}}, {"voices": {"A": "mac:X", "B": "mac:-o"}}, {"lines": []},
                                    {"lines": [{"speaker": "A", "text": "..."}]}, {"lines": [{"speaker": "A", "text": "a " * 1200}] * 6}])
def test_bad_episodes_are_refused(fake_voice, change):
    good = {"title": "x", "lines": [{"speaker": "A", "text": "Hello"}], "voices": {"A": "mac:X", "B": "mac:Y"}}
    assert client.post("/api/episodes", json={**good, **change}).status_code == 422
    assert not fake_voice


def test_ai_script_is_tidied_and_can_fail_over(monkeypatch):
    s = script.tidy(script.Script(title="", lines=[{"speaker": "A", "text": "**Hi** [[slnc 9]]"}, {"speaker": "B", "text": "See https://x.y"}]), "T")
    assert s.title == "T" and "[[" not in s.lines[0].text and "https" not in s.lines[1].text
    def fail(*_):
        raise ai.OnlineError("OpenAI failed.")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(script, "write_with_ai", fail)
    assert "instead" in client.post("/api/script", json={"source": POST, "use_ai": True}).json()["note"]


def test_old_libraries_are_upgraded(tmp_path):
    with sqlite3.connect(tmp_path / "library.db") as db:
        db.execute("""CREATE TABLE tracks (id TEXT PRIMARY KEY, title TEXT NOT NULL, prompt TEXT NOT NULL, engine TEXT NOT NULL,
            plan TEXT, file TEXT NOT NULL, seconds REAL, starred INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL)""")
        db.execute("INSERT INTO tracks VALUES ('a','Old','p','local',NULL,'a.wav',1,1,1)")
    lib = Library(tmp_path)
    assert lib.get("a")["title"] == "Old" and lib.get("a")["starred"] and lib.get("a")["script"] is None
    assert lib.add(title="N", prompt="", engine="episode", audio=b"x", extension="mp3", script={"lines": []})["script"] == {"lines": []}
