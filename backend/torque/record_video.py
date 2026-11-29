"""
Record the autopilot demo in the presenter view as a backup video for the stage.

    pip install playwright
    python -m playwright install chromium
    cd frontend && npx vite build          (once, so the server has screens to show)
    cd ../backend
    python -m torque.record_video          ->  backend/demo_video.webm (1600x900)

By default it starts its own server with a throwaway database. With --url it records a server that is
already running, and restarts that server's workshop day.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SIZE = {"width": 1600, "height": 900}


def call(url: str, body: dict | None = None, token: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=60) as r:
        return json.load(r)


def start_server(folder: str) -> tuple[subprocess.Popen, str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "PYTHONPATH": str(BACKEND), "TORQUE_DB": str(Path(folder) / "video.db"),
           "TORQUE_REPEATABLE": "1"}
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "torque.api:app", "--port", str(port),
                               "--log-level", "warning"], cwd=BACKEND, env=env)
    url = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            call(url + "/api/health")
            return server, url
        except OSError:
            if server.poll() is not None:
                break
            time.sleep(0.5)
    server.kill()
    raise SystemExit("The server didn't start.")


def launch(playwright):
    """Playwright's own Chromium, or an installed Chrome / Edge."""
    problem = None
    for options in ({}, {"channel": "chrome"}, {"channel": "msedge"}):
        try:
            return playwright.chromium.launch(**options)
        except Exception as e:  # try the next browser
            problem = e
    raise SystemExit(f"No browser found. Run: python -m playwright install chromium\n{problem}")


def record(url: str, out: Path, delay: float, folder: str):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit("Run: pip install playwright && python -m playwright install chromium")
    password = os.getenv("TORQUE_DEMO_PASSWORD", "torque123")
    token = call(url + "/api/login", {"username": "priya", "password": password})["token"]
    with sync_playwright() as p:
        browser = launch(p)
        context = browser.new_context(viewport=SIZE, record_video_dir=folder, record_video_size=SIZE)
        page = context.new_page()
        page.goto(url)
        if "<div id=\"root\">" not in page.content():
            raise SystemExit("No screens to record. Build them first: cd frontend && npx vite build")
        page.get_by_role("button", name="Open presenter view").click()
        page.get_by_text("Presenter view", exact=True).wait_for()
        page.wait_for_timeout(2000)
        call(url + "/api/demo/autopilot", {"action": "start", "delay": delay}, token)
        step, deadline = 0, time.time() + 600
        while time.time() < deadline:
            state = call(url + "/api/state", token=token)["autopilot"]
            if state["step"] != step:
                step = state["step"]
                print(f"step {step}/{state['total']}: {(state['caption'] or {}).get('en', {}).get('title', '')}",
                      flush=True)
            if state["finished"] or not state["active"]:
                break
            page.wait_for_timeout(500)
        if not state["finished"] or state["error"]:
            raise SystemExit(f"The demo didn't finish: {state['error'] or 'stopped or timed out'}")
        page.wait_for_timeout(int(delay * 1000))
        video = page.video
        context.close()  # finishes writing the video
        video.save_as(out)
        browser.close()


def main():
    ap = argparse.ArgumentParser(description="Record the demo as a backup video")
    ap.add_argument("--url", help="record a server that is already running (its day is restarted)")
    ap.add_argument("--out", default=str(BACKEND / "demo_video.webm"))
    ap.add_argument("--delay", type=float, default=7.0, help="seconds per step (1-60)")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        server, url = (None, a.url.rstrip("/")) if a.url else start_server(folder)
        try:
            record(url, out, a.delay, folder)
        finally:
            if server:
                server.terminate()
                server.wait(timeout=15)
    print(f"Saved {out} ({out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
