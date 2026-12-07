"""Voice: Whisper with a fake model (no download in tests)."""
import threading

import pytest
from fastapi.testclient import TestClient

from torque import api, voice

client = TestClient(api.app)


def bearer(username):
    token = client.post("/api/login", json={"username": username, "password": "torque123"}).json()["token"]
    return {"Authorization": "Bearer " + token}


class FakeWhisper:
    loads = 0

    def __init__(self):
        FakeWhisper.loads += 1
        self.calls = []

    def transcribe(self, path, language=None, vad_filter=True):
        self.calls.append((open(path, "rb").read(), language))
        text = "दीपा आधा घंटा ब्रेक पे जा रही है" if language == "hi" else "Arun road test pe ja raha hai, aadha ghanta"
        return [type("Segment", (), {"text": text})()], None


@pytest.fixture
def fake(monkeypatch):
    FakeWhisper.loads = 0
    monkeypatch.setattr(voice, "_model", None)
    monkeypatch.setattr(voice, "_load_model", FakeWhisper)
    monkeypatch.setattr(voice, "available", lambda: True)
    api.STATE["engine"] = api.new_engine(realistic=False)
    yield
    api.STATE["engine"] = None


def upload(path, user, data=b"RIFF....", kind="audio/webm;codecs=opus", lang="en"):
    return client.post(path, files={"audio": ("clip.webm", data, kind)}, data={"lang": lang}, headers=bearer(user))


def test_mechanic_voice_goes_through_say(fake):
    r = upload("/api/voice/mechanic", "deepa", lang="hi")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "दीपा" in body["transcript"] and body["view"]["me"]["away"]
    assert any("ऀ" <= ch <= "ॿ" for ch in body["reply"])  # answered in Hindi


def test_model_is_loaded_once_even_with_parallel_requests(fake):
    threads = [threading.Thread(target=voice.model) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    upload("/api/voice", "priya")
    assert FakeWhisper.loads == 1
    assert voice.model().calls[-1] == (b"RIFF....", "en")


def test_manager_voice_reaches_intake(fake):
    r = upload("/api/voice", "priya")
    assert r.status_code == 200 and r.json()["result"]["event"]["type"] == "tech_away"


def test_rejects_non_audio_large_files_and_wrong_roles(fake):
    assert upload("/api/voice/mechanic", "arun", kind="text/plain").status_code == 415
    assert upload("/api/voice/mechanic", "arun", data=b"x" * (10_000_001)).status_code == 413
    assert upload("/api/voice", "arun").status_code == 403
    assert upload("/api/voice/mechanic", "ravi").status_code == 403


def test_501_when_whisper_is_not_installed(monkeypatch):
    monkeypatch.setattr(voice, "available", lambda: False)
    assert upload("/api/voice/mechanic", "arun").status_code == 501
    assert client.get("/api/health").json()["whisper"] is False
