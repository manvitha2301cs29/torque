"""
FastAPI backend for the Torque dashboard.

    uvicorn torque.api:app --reload --port 8000

REST for actions, a WebSocket (/ws) that pushes the new state after every change.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import threading
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# load .env before the local imports, which read settings as soon as they load
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
load_dotenv()

from . import auth
from .engine import Engine
from .roles import customer_action, customer_view, mechanic_action, mechanic_view
from .llm import LLM
from .scenario import build_scenario
from .simulate import make_true_speed
from .store import Store
from .users import DEMO_USERS, UsernameTaken, default_path

app = FastAPI(title="Torque — Autonomous Appointment & Dispatch Orchestrator")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

LOCK = threading.Lock()
STATE = {"engine": None, "version": 0}
LLM_CLIENT = LLM()
STORE = Store(default_path())


def new_engine(seed: int = 7, realistic: bool = True) -> Engine:
    class _P:  # read technicians to draw "real" speeds for realistic job times
        pass
    p = _P()
    _, p.techs, *_ = build_scenario()
    ts = make_true_speed(random.Random(seed), p) if realistic else None
    STORE.new_run()
    mechanics = [u for u in auth.USERS.all() if u["role"] == "mechanic"]
    return Engine(llm=LLM_CLIENT, store=STORE, noise=realistic, seed=seed, true_speed=ts, extra_techs=mechanics)


def engine() -> Engine:
    if STATE["engine"] is None:
        STATE["engine"] = new_engine()
    return STATE["engine"]


def changed(extra: Optional[dict] = None) -> dict:
    STATE["version"] += 1
    snap = engine().snapshot()
    snap["version"] = STATE["version"]
    if extra:
        snap["result"] = extra
    return snap


def jsonable(x):
    return json.loads(json.dumps(x, default=str))


# ---------------------------------------------------------------- models
class Advance(BaseModel):
    minutes: int = 15


class Text(BaseModel):
    text: str


class EventIn(BaseModel):
    type: str
    customer: Optional[str] = None
    job: Optional[str] = None
    car: Optional[str] = None
    tech: Optional[str] = None
    minutes: Optional[int] = None
    part: Optional[str] = None
    op: Optional[str] = None
    description: Optional[str] = None
    reason: Optional[str] = None
    cost: Optional[int] = None
    customer_type: Optional[str] = None


class Pin(BaseModel):
    op: str
    bay: Optional[str] = None
    tech: Optional[str] = None
    start: Optional[int] = None


class WhyNot(BaseModel):
    op: str
    tech: Optional[str] = None
    bay: Optional[str] = None


class Rate(BaseModel):
    job: str
    rating: str


class Answer(BaseModel):
    approved: bool


class Reset(BaseModel):
    seed: int = 7
    realistic: bool = True


MANAGER = auth.require("manager")


class LoginIn(BaseModel):
    username: str
    password: str


class SignupIn(BaseModel):
    username: str
    password: str
    name: str
    phone: str
    car: str


class RoleAction(BaseModel):
    text: Optional[str] = None
    lang: Optional[str] = None
    minutes: Optional[int] = None
    reason: Optional[str] = None
    description: Optional[str] = None
    cost: Optional[int] = None
    id: Optional[str] = None
    approved: Optional[bool] = None
    rating: Optional[str] = None


def ensure_technician(e: Engine, u: dict):
    """A mechanic added while the server is running joins the schedule from the next re-plan."""
    if u["tech"] not in e.techs:
        e.add_technician(u["tech"], u["name"], u["skills"])


def role_view(u: dict) -> dict:
    e = engine()
    if u["role"] == "mechanic":
        ensure_technician(e, u)
        return mechanic_view(e, u)
    if u["role"] == "customer":
        if not u.get("job"):  # signed up, but no car booked in the workshop yet
            return {"role": "customer", "car": None, "me": {"name": u["name"], "car": u.get("car")}}
        return customer_view(e, u)
    s = e.snapshot()
    s["version"] = STATE["version"]
    return s


# ---------------------------------------------------------------- sign-in and role screens
@app.post("/api/login")
def do_login(body: LoginIn):
    r = auth.login(body.username, body.password)
    if not r:
        raise HTTPException(401, "Wrong username or password")
    return r


@app.post("/api/signup", status_code=201)
def do_signup(body: SignupIn):
    """Customers only. The role is never taken from the request."""
    try:
        return auth.signup_customer(body.username, body.password, body.name, body.phone, body.car)
    except UsernameTaken as err:
        raise HTTPException(409, str(err))
    except ValueError as err:
        raise HTTPException(400, str(err))


@app.get("/api/demo_accounts")
def demo_accounts():
    return {"password_hint": "torque123" if auth.DEMO_PASSWORD == "torque123" else None,
            "accounts": DEMO_USERS}


@app.get("/api/me")
def me(u=Depends(auth.current_user)):
    return {"user": auth.public(u)}


@app.get("/api/view")
def view(u=Depends(auth.current_user)):
    with LOCK:
        v = role_view(u)
        v["version"] = STATE["version"]
        return jsonable(v)


@app.post("/api/mechanic/{action}")
def mechanic_do(action: str, body: RoleAction, u=Depends(auth.require("mechanic"))):
    if action not in ("say", "done", "away", "back", "part", "extra"):
        raise HTTPException(404, "unknown action")
    with LOCK:
        ensure_technician(engine(), u)
        r = mechanic_action(engine(), u, action, body.model_dump(exclude_none=True))
        changed()
        v = mechanic_view(engine(), u)
        return jsonable({"reply": r.get("reply"), "lang": r.get("lang"), "view": v})


@app.post("/api/customer/{action}")
def customer_do(action: str, body: RoleAction, u=Depends(auth.require("customer"))):
    if action not in ("ask", "approval", "rate"):
        raise HTTPException(404, "unknown action")
    if not u.get("job"):
        raise HTTPException(409, "The workshop hasn't booked your car yet")
    with LOCK:
        r = customer_action(engine(), u, action, body.model_dump(exclude_none=True))
        changed()
        v = customer_view(engine(), u)
        return jsonable({"reply": r.get("reply"), "lang": r.get("lang"), "view": v})


# ---------------------------------------------------------------- manager endpoints
@app.get("/api/state")
def state(_u=Depends(MANAGER)):
    with LOCK:
        s = engine().snapshot()
        s["version"] = STATE["version"]
        return jsonable(s)


@app.post("/api/reset")
def reset(body: Reset = Reset(), _u=Depends(MANAGER)):
    with LOCK:
        STATE["engine"] = new_engine(body.seed, body.realistic)
        return jsonable(changed())


@app.post("/api/advance")
def advance(body: Advance, _u=Depends(MANAGER)):
    with LOCK:
        engine().advance(max(1, min(540, body.minutes)))
        return jsonable(changed())


@app.post("/api/intake")
def intake(body: Text, _u=Depends(MANAGER)):
    """Agent 1 understands the message (Claude or rules), Agent 2 routes it."""
    with LOCK:
        e = engine()
        ev = e.intake.parse(body.text)
        res = e.handle(ev) if ev.get("type") != "unknown" else {"ok": False}
        return jsonable(changed({"event": ev, "outcome": res}))


@app.post("/api/event")
def event(body: EventIn, _u=Depends(MANAGER)):
    with LOCK:
        e = engine()
        ev = {k: v for k, v in body.model_dump().items() if v is not None}
        res = e.handle(ev)
        return jsonable(changed({"outcome": res}))


@app.post("/api/quote/{qid}/accept")
def accept_quote(qid: str, _u=Depends(MANAGER)):
    with LOCK:
        r = engine().triage.accept(qid)
        if not r.get("ok"):
            raise HTTPException(404, "quote not found or already handled")
        return jsonable(changed(r))


@app.post("/api/quote/{qid}/decline")
def decline_quote(qid: str, _u=Depends(MANAGER)):
    with LOCK:
        return jsonable(changed(engine().triage.decline(qid)))


@app.post("/api/pending/approve")
def approve_pending(_u=Depends(MANAGER)):
    with LOCK:
        return jsonable(changed({"ok": engine().approve_pending()}))


@app.post("/api/pending/reject")
def reject_pending(_u=Depends(MANAGER)):
    with LOCK:
        return jsonable(changed({"ok": engine().reject_pending()}))


@app.post("/api/approval/{rid}")
def answer_approval(rid: str, body: Answer, _u=Depends(MANAGER)):
    with LOCK:
        return jsonable(changed(engine().answer_approval(rid, body.approved)))


@app.post("/api/pin")
def pin(body: Pin, _u=Depends(MANAGER)):
    with LOCK:
        if body.op not in engine().ops:
            raise HTTPException(404, "operation not found")
        return jsonable(changed(engine().pin(body.op, body.bay, body.tech, body.start)))


@app.post("/api/why_not")
def why_not(body: WhyNot, _u=Depends(MANAGER)):
    with LOCK:
        return jsonable(changed(engine().why_not(body.op, body.tech, body.bay)))


@app.post("/api/rate")
def rate(body: Rate, _u=Depends(MANAGER)):
    with LOCK:
        r = engine().rate(body.job, body.rating)
        STORE.save_feedback("rating", body.model_dump())
        return jsonable(changed(r))


@app.post("/api/end_of_day")
def end_of_day(_u=Depends(MANAGER)):
    with LOCK:
        e = engine()
        if e.now < 540:
            e.advance(540 - e.now)
        r = e.feedback_router.run(validate_days=2)
        STORE.save_feedback("end_of_day", r)
        return jsonable(changed(r))


@app.get("/api/benchmark")
def benchmark(_u=Depends(MANAGER)):
    p = Path(__file__).resolve().parents[1] / "benchmark_results.json"
    if not p.exists():
        raise HTTPException(404, "run: python -m torque.simulate --days 30")
    r = json.loads(p.read_text())
    r.pop("rows", None)
    return r


@app.post("/api/voice")
async def voice(audio: UploadFile = File(...), _u=Depends(MANAGER)):
    """Optional server-side Whisper. The dashboard uses the browser's speech recognition by default."""
    try:
        from faster_whisper import WhisperModel  # pip install faster-whisper
    except Exception:
        raise HTTPException(501, "Server-side Whisper not installed (pip install faster-whisper). "
                                 "Use the browser microphone button instead.")
    data = await audio.read()
    tmp = Path("/tmp/torque_voice.webm")
    tmp.write_bytes(data)
    model = WhisperModel(os.getenv("WHISPER_MODEL", "base"), compute_type="int8")
    segs, _ = model.transcribe(str(tmp))
    text = " ".join(s.text for s in segs).strip()
    with LOCK:
        e = engine()
        ev = e.intake.parse(text)
        res = e.handle(ev) if ev.get("type") != "unknown" else {"ok": False}
        return jsonable(changed({"transcript": text, "event": ev, "outcome": res}))


@app.get("/api/health")
def health():
    return {"ok": True, "llm": LLM_CLIENT.enabled, "llm_error": LLM_CLIENT.last_error,
            "solver": "repeatable" if engine().repeatable else "parallel"}


@app.websocket("/ws")
async def ws(sock: WebSocket):
    u = auth.read_token(sock.query_params.get("token"))
    if not u:
        await sock.close(code=4401)
        return
    await sock.accept()
    last = -1
    try:
        while True:
            if STATE["version"] != last and not LOCK.locked():
                with LOCK:
                    v = role_view(u)
                    v["version"] = last = STATE["version"]
                await sock.send_text(json.dumps(v, default=str))
            await asyncio.sleep(0.3)
    except WebSocketDisconnect:
        return


# ---------------------------------------------------------------- serve the built dashboard
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/")
    def index():
        return FileResponse(DIST / "index.html")

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        f = DIST / path
        return FileResponse(f if f.is_file() else DIST / "index.html")
