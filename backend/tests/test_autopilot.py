"""The scripted demo plays from start to finish on the real engine."""
import time

import pytest
from fastapi.testclient import TestClient

from torque import api, simulate
from torque.autopilot import STEPS

client = TestClient(api.app)


def bearer(username):
    token = client.post("/api/login", json={"username": username, "password": "torque123"}).json()["token"]
    return {"Authorization": "Bearer " + token}


@pytest.fixture(autouse=True)
def stop_after():
    yield
    api.AUTOPILOT.stop()
    api.STATE["engine"] = None


def test_whole_demo_plays_and_every_screen_gets_captions(monkeypatch):
    monkeypatch.setattr(simulate, "run_day", lambda **_: {"day_cost": 0})  # real validation: test_end_of_day.py
    api.AUTOPILOT.start(threaded=False)
    shown = []
    while True:
        more = api.AUTOPILOT.run_next()
        c = api.AUTOPILOT.caption
        assert api.AUTOPILOT.error is None, api.AUTOPILOT.error
        assert c["en"]["title"] and c["en"]["text"] and c["hi"]["title"] and c["hi"]["text"]
        shown.append(c["en"]["title"])
        if not more:
            break
    story = " | ".join(shown)
    for part in ("morning plan", "part is missing", "doesn't show up", "live quote", "manager accepts",
                 "mechanic steps away", "Extra repair", "says yes", "Why not", "day ends", "Demo complete"):
        assert part in story, f"{part!r} missing from: {story}"
    e = api.engine()
    assert e.repeatable and e.day_closed and api.AUTOPILOT.finished and api.AUTOPILOT.index == len(STEPS)
    assert any(j.customer == "Mr. Sharma" and j.status == "done" for j in e.jobs.values())
    assert any("दीपा" in line["text"] for line in e.log), "the Hindi message went through intake"
    for user in ("priya", "arun", "ravi"):
        view = client.get("/api/view", headers=bearer(user)).json()
        assert view["autopilot"]["caption"]["en"]["title"] == "Demo complete"


def test_controls_over_the_api():
    manager = bearer("priya")
    post = lambda **body: client.post("/api/demo/autopilot", json=body, headers=manager)
    assert client.post("/api/demo/autopilot", json={}, headers=bearer("arun")).status_code == 403

    def wait_for(step):
        end = time.time() + 5
        while api.AUTOPILOT.index < step and time.time() < end:
            time.sleep(0.02)
        assert api.AUTOPILOT.index >= step

    assert post(action="start", delay=60).json()["autopilot"]["active"]
    wait_for(1)
    assert post(action="pause").json()["autopilot"]["paused"]
    post(action="next")  # "next step" works while paused
    wait_for(2)
    assert api.AUTOPILOT.paused
    assert not post(action="resume").json()["autopilot"]["paused"]
    stopped = post(action="stop").json()["autopilot"]
    assert not stopped["active"] and stopped["caption"] is None
    post(action="start", delay=60)
    wait_for(1)
    client.post("/api/reset", json={}, headers=manager)  # resetting the day ends the demo
    assert not api.AUTOPILOT.active
    assert post(action="dance").status_code == 422
