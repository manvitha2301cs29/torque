"""Step 0 fixes: no files outside the site, Hinglish absence phrases, a socket that never blocks, production mode."""
import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from torque import api
from torque.engine import Engine

BACKEND = Path(__file__).resolve().parents[1]
client = TestClient(api.app)


@pytest.mark.skipif(not api.DIST.exists(), reason="the built frontend is needed: npx vite build")
@pytest.mark.parametrize("path", [
    "/..%2F..%2Fbackend%2F.env", "/..%2F..%2Fbackend%2F.env.example", "/..%2F..%2Fbackend%2Frequirements.txt",
    "/%2e%2e/%2e%2e/backend/requirements.txt", "/%2e%2e%2f%2e%2e%2fbackend%2ftorque%2fapi.py",
    "/..%5C..%5Cbackend%5Crequirements.txt", "/%252e%252e/%252e%252e/backend/requirements.txt",
    "/assets/..%2F..%2F..%2Fbackend%2Frequirements.txt",
])
def test_no_files_outside_the_site(path):
    r = client.get(path)
    assert "fastapi" not in r.text and "ANTHROPIC" not in r.text and "import" not in r.text[:200]
    assert r.status_code in (200, 404)
    if r.status_code == 200:
        assert r.text == (api.DIST / "index.html").read_text(encoding="utf-8")


@pytest.mark.skipif(not api.DIST.exists(), reason="the built frontend is needed: npx vite build")
def test_real_site_files_still_load():
    assert client.get("/").status_code == 200
    asset = next((api.DIST / "assets").iterdir()).name
    assert client.get(f"/assets/{asset}").status_code == 200


@pytest.mark.parametrize("text,kind,minutes", [
    ("Deepa doctor ke paas gayi, ek ghanta", "tech_away", 60),
    ("Deepa chali gayi", "tech_away", 30),
    ("Deepa ja rahi hai, aadha ghanta", "tech_away", 30),
    ("Arun lunch pe gaya, aadha ghanta", "tech_away", 30),
    ("Suresh khana khane gaya", "tech_away", 30),
    ("Rahul aaj chutti pe hai", "tech_away", 30),
    ("Deepa aa gayi", "tech_back", None),
    ("Deepa wapas aayi", "tech_back", None),
    ("Arun is going for a road test, back in 30 minutes.", "tech_away", 30),
    ("Arun road test pe ja raha hai, ek ghante mein wapas aayega", "tech_away", 60),
    ("Arun is back", "tech_back", None),
])
def test_hinglish_absence_without_claude(text, kind, minutes):
    ev = Engine().intake.rules(text)
    assert ev.type == kind
    if minutes:
        assert ev.minutes == minutes


def test_socket_keeps_the_server_responsive_during_a_long_solve():
    """While a plan is being computed the workshop lock is held; other requests must still be answered."""
    token = client.post("/api/login", json={"username": "priya", "password": "torque123"}).json()["token"]
    released = threading.Event()

    def long_solve():
        with api.LOCK:
            released.wait(3)

    async def scenario():
        holder = threading.Thread(target=long_solve)
        holder.start()
        time.sleep(0.05)
        api.STATE["version"] += 1  # gives the socket something new to send
        start = time.monotonic()
        update = await asyncio.wait_for(asyncio.to_thread(api.socket_update, {"role": "manager"}, -1), 5)
        assert update is None and time.monotonic() - start >= api.SOCKET_LOCK_WAIT * 0.9  # skipped, didn't freeze
        released.set()
        holder.join()
        update = await asyncio.to_thread(api.socket_update, {"role": "manager"}, -1)
        assert update and update[1] == api.STATE["version"]

    asyncio.run(scenario())
    with client.websocket_connect(f"/ws?token={token}") as ws:
        assert "blocks" in ws.receive_json()


def test_long_messages_are_refused():
    token = client.post("/api/login", json={"username": "priya", "password": "torque123"}).json()["token"]
    r = client.post("/api/intake", json={"text": "x" * 2001}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 422


PRODUCTION_CHECK = r"""
import json
from fastapi.testclient import TestClient
from torque.api import app
c = TestClient(app)
cors = c.options("/api/health", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
print(json.dumps({
    "accounts": c.get("/api/demo_accounts").json(),
    "priya": c.post("/api/login", json={"username": "priya", "password": "torque123"}).status_code,
    "evil_cors": cors.headers.get("access-control-allow-origin"),
    "good_cors": c.options("/api/health", headers={"Origin": "https://torque.example",
                                                   "Access-Control-Request-Method": "GET"}).headers.get("access-control-allow-origin"),
    "env": c.get("/api/health").json()["env"],
}))
"""


def run_production(tmp_path, **env):
    # empty values, not missing ones: backend/.env must not fill them in
    full = {**os.environ, "PYTHONPATH": str(BACKEND), "TORQUE_ENV": "production", "TORQUE_SECRET": "",
            "TORQUE_CORS_ORIGINS": "", "TORQUE_DB": str(tmp_path / "prod.db"), **env}
    return subprocess.run([sys.executable, "-c", PRODUCTION_CHECK], capture_output=True, text=True, cwd=tmp_path,
                          env=full)


def test_production_needs_a_secret(tmp_path):
    r = run_production(tmp_path)
    assert r.returncode != 0 and "TORQUE_SECRET" in r.stderr


def test_production_has_no_demo_accounts_and_limits_cors(tmp_path):
    import json
    r = run_production(tmp_path, TORQUE_SECRET="s" * 40, TORQUE_CORS_ORIGINS="https://torque.example")
    assert r.returncode == 0, r.stderr[-800:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["accounts"] == {"password_hint": None, "accounts": []}
    assert out["priya"] == 401 and out["env"] == "production"
    assert out["evil_cors"] is None and out["good_cors"] == "https://torque.example"
