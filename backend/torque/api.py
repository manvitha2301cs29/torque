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
import re
import tempfile
import time
from typing import Annotated, Literal, Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# load .env before the local imports, which read settings as soon as they load
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
load_dotenv()

from . import auth
from .autopilot import DEFAULT_DELAY, Autopilot
from .engine import Engine, repeatable_setting
from .faults import Faults
from .roles import customer_action, customer_view, mechanic_action, mechanic_view
from .llm import LLM
from .scenario import build_scenario
from .settings import MAX_AUDIO_BYTES, MAX_TEXT, cors_origins, production, validate_days
from .simulate import make_true_speed
from . import dms
from . import ideas as idea_box
from . import voice as stt
from . import whatsapp
from .db import kind as db_kind
from .store import Store
from .tune import load_global_defaults, summary as tuning_summary
from .users import DEMO_USERS, UsernameTaken, default_path

app = FastAPI(title="Torque — Autonomous Appointment & Dispatch Orchestrator")
app.add_middleware(CORSMiddleware, allow_origins=cors_origins(), allow_methods=["*"], allow_headers=["*"])

LOCK = threading.Lock()
# dms: imported repair-order lines; guests: QR-joined customers {username: job}
STATE = {"engine": None, "version": 0, "dms_lines": {}, "dms_sent": [], "guests": {}}
LLM_CLIENT = LLM()
FAULTS = Faults()


def phone_of(kind: str, key: str) -> Optional[str]:
    u = auth.USERS.find(role="customer", job=key) if kind == "job" else auth.USERS.find(role="mechanic", tech=key)
    return u.get("phone") if u else None


WHATSAPP = whatsapp.WhatsApp(phone_of)
STORE = Store(default_path())


def new_engine(seed: int = 7, realistic: bool = True, repeatable: Optional[bool] = None,
               scenario: Optional[tuple] = None) -> Engine:
    class _P:  # read technicians to draw "real" speeds for realistic job times
        pass
    p = _P()
    _, p.techs, *_ = build_scenario()
    ts = make_true_speed(random.Random(seed), p) if realistic else None
    STORE.new_run()
    STATE["dms_lines"], STATE["dms_sent"] = {}, []  # a new day forgets any imported repair orders
    auth.USERS.delete_guests()  # QR guests last one day: their sign-ins stop working here
    STATE["guests"] = {}
    mechanics = [u for u in auth.USERS.all() if u["role"] == "mechanic"]
    tuned, message = load_global_defaults()  # network-wide defaults; Agent 9 nudges them locally each evening
    e = Engine(llm=LLM_CLIENT, store=STORE, noise=realistic, seed=seed, true_speed=ts, extra_techs=mechanics,
               starved=FAULTS.solver_starved, repeatable=repeatable, config=tuned, scenario=scenario)
    e.say("A9", message, "info")
    e.notifier = WHATSAPP
    if not WHATSAPP.live and os.getenv("TORQUE_WHATSAPP_LIVE"):
        e.say("A8b", "WhatsApp stays simulated — missing: " + ", ".join(whatsapp.missing_settings()) + ".", "warn")
    return e


def engine() -> Engine:
    if STATE["engine"] is None:
        STATE["engine"] = new_engine()
    return STATE["engine"]


def log_claude_failure():
    engine().say("SYS", "Claude didn't answer — using built-in rules and templates for the next minute.", "warn")


LLM_CLIENT.on_unavailable = log_claude_failure


@app.middleware("http")
async def simulated_network_drop(request, call_next):
    path = request.url.path
    if FAULTS.network_down() and path.startswith("/api/") and path not in ("/api/health", "/api/faults"):
        return JSONResponse({"detail": "Network drop (simulated)"}, status_code=503)
    return await call_next(request)


def manager_view() -> dict:
    snap = engine().snapshot()
    snap["version"] = STATE["version"]
    snap["faults"] = FAULTS.view()
    snap["autopilot"] = AUTOPILOT.view()
    return snap


def reset_for_autopilot():
    # repeatable plans, so the demo tells the same story every time
    STATE["engine"] = new_engine(repeatable=True)


def publish():
    STATE["version"] += 1


AUTOPILOT = Autopilot(LOCK, reset_for_autopilot, engine, publish)


@app.on_event("startup")
def prepare_the_day():
    """Build the workshop day (model training, morning plan) right after start, not on the first visitor's click:
    on a small server that takes about a minute, and free hosting restarts after every sleep."""
    def build():
        with LOCK:
            engine()
    threading.Thread(target=build, daemon=True).start()
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def tell_dealer_system():
    """After every change: send repair-order lines whose status, technician, bay or times changed."""
    if not STATE["dms_lines"]:
        return
    now = dms.export_schedule(engine(), STATE["dms_lines"])
    updates = dms.status_changes(STATE["dms_sent"], now)
    STATE["dms_sent"] = now
    if not updates:
        return
    started = [u for u in updates if u["status"] in ("in progress", "completed")]
    for u in started[:3]:
        engine().say("DMS", f"Dealer system updated: {u['ro_number']} line {u['line_no']} {u['status']}"
                            f"{' (' + u['technician'] + ')' if u['technician'] else ''}.", "info")
    url = os.getenv("TORQUE_DMS_WEBHOOK_URL")
    if url:  # off the workshop lock: a slow dealer system must never hold up planning
        threading.Thread(target=post_updates, args=(url, updates), daemon=True).start()


def post_updates(url: str, updates: list):
    import httpx
    try:
        httpx.post(url, json={"source": "torque", "updates": updates}, timeout=5)
    except httpx.HTTPError as err:
        print(f"Dealer system webhook failed: {type(err).__name__}")


def changed(extra: Optional[dict] = None) -> dict:
    tell_dealer_system()
    STATE["version"] += 1
    snap = manager_view()
    if extra:
        snap["result"] = extra
    return snap


def jsonable(x):
    return json.loads(json.dumps(x, default=str))


# ---------------------------------------------------------------- models
Message = Annotated[str, Field(max_length=MAX_TEXT)]  # also caps what one request can cost in Claude calls


class Advance(BaseModel):
    minutes: int = 15


class Text(BaseModel):
    text: Message


class EventIn(BaseModel):
    type: str
    customer: Optional[str] = None
    job: Optional[str] = None
    car: Optional[str] = None
    tech: Optional[str] = None
    minutes: Optional[int] = None
    part: Optional[str] = None
    op: Optional[str] = None
    description: Optional[Message] = None
    reason: Optional[Message] = None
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


class FaultsIn(BaseModel):
    claude_off: Optional[bool] = None
    solver_starved: Optional[bool] = None
    network_drop_seconds: Optional[int] = None


class RoleAction(BaseModel):
    text: Optional[Message] = None
    lang: Optional[str] = None
    minutes: Optional[int] = None
    reason: Optional[Message] = None
    description: Optional[Message] = None
    cost: Optional[int] = None
    id: Optional[str] = None
    approved: Optional[bool] = None
    rating: Optional[str] = None


def ensure_technician(e: Engine, u: dict):
    """A mechanic added while the server is running joins the schedule from the next re-plan."""
    if u["tech"] not in e.techs:
        e.add_technician(u["tech"], u["name"], u["skills"])


def role_view(u: dict) -> dict:
    """This user's screen, with the demo caption if the autopilot is running."""
    return {**screen(u), "autopilot": AUTOPILOT.view()}


def screen(u: dict) -> dict:
    e = engine()
    if u["role"] == "mechanic":
        ensure_technician(e, u)
        return mechanic_view(e, u)
    if u["role"] == "customer":
        if not u.get("job") or u["job"] not in e.jobs:  # no car booked yet (or not in today's imported day)
            return {"role": "customer", "car": None, "me": {"name": u["name"], "car": u.get("car")}}
        return customer_view(e, u)
    return manager_view()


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
    if not auth.DEMO:  # production: no public accounts to offer
        return {"password_hint": None, "accounts": []}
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
        v = role_view(u)
        v["version"] = STATE["version"]
        return jsonable({"reply": r.get("reply"), "lang": r.get("lang"), "view": v})


@app.post("/api/customer/{action}")
def customer_do(action: str, body: RoleAction, u=Depends(auth.require("customer"))):
    if action not in ("ask", "approval", "rate"):
        raise HTTPException(404, "unknown action")
    if not u.get("job"):
        raise HTTPException(409, "The workshop hasn't booked your car yet")
    with LOCK:
        if u["job"] not in engine().jobs:
            raise HTTPException(409, "Your car isn't in today's workshop plan")
        r = customer_action(engine(), u, action, body.model_dump(exclude_none=True))
        changed()
        v = role_view(u)
        v["version"] = STATE["version"]
        return jsonable({"reply": r.get("reply"), "lang": r.get("lang"), "view": v})


# ---------------------------------------------------------------- manager endpoints
@app.get("/api/state")
def state(_u=Depends(MANAGER)):
    with LOCK:
        return jsonable(manager_view())


@app.post("/api/faults")
def set_faults(body: FaultsIn, _u=Depends(MANAGER)):
    """Switch demo faults on or off. Every change is written to the agent log."""
    with LOCK:
        e = engine()
        if body.claude_off is not None and body.claude_off != FAULTS.claude_off:
            FAULTS.claude_off = LLM_CLIENT.switched_off = body.claude_off
            if not body.claude_off:
                LLM_CLIENT.paused_until = 0.0
            e.say("SYS", "Fault injected: Claude is off — intake, triage and replies use built-in rules and templates."
                  if body.claude_off else "Claude switched back on.", "warn" if body.claude_off else "info")
        if body.solver_starved is not None and body.solver_starved != FAULTS.solver_starved:
            FAULTS.solver_starved = e.starved = body.solver_starved
            e.say("SYS", "Fault injected: optimizer starved (5 ms) — plans fall back to the earliest-due-date rule."
                  if body.solver_starved else "Optimizer back to normal.", "warn" if body.solver_starved else "info")
        if body.network_drop_seconds is not None:
            FAULTS.drop_network(body.network_drop_seconds)
            if FAULTS.network_down():
                e.say("SYS", f"Fault injected: network drop for {FAULTS.seconds_left()} s — screens keep the last plan "
                             f"and queue actions.", "warn")
        return jsonable(changed())


class AutopilotIn(BaseModel):
    action: Literal["start", "pause", "resume", "next", "stop"] = "start"
    delay: float = Field(DEFAULT_DELAY, ge=1, le=60)  # seconds between steps


@app.post("/api/demo/autopilot")
def autopilot(body: AutopilotIn = AutopilotIn(), _u=Depends(MANAGER)):
    """Play the scripted demo day live, step by step, with captions on every screen."""
    if body.action == "start":
        AUTOPILOT.start(body.delay)
    elif body.action == "next":
        AUTOPILOT.next()
    elif body.action == "stop":
        AUTOPILOT.stop()
    else:
        AUTOPILOT.pause(body.action == "pause")
    with LOCK:
        return jsonable(manager_view())


# ---------------------------------------------------------------- QR "join as customer" (demo mode)
GUEST_CARS = ["C2", "C3", "C4", "C5", "C6", "C7"]
JOIN_PER_IP, JOIN_TOTAL, JOIN_WINDOW = 5, 40, 600  # joins per address / in all, per 10 minutes
JOINS: dict[str, list[float]] = {}


class JoinIn(BaseModel):
    name: str = Field(min_length=1, max_length=30)


def free_guest_cars() -> list[str]:
    e = engine()
    taken = set(STATE["guests"].values())
    return [c for c in GUEST_CARS if c in e.jobs and e.jobs[c].status not in ("cancelled", "done") and c not in taken]


@app.get("/api/join/info")
def join_info():
    """For the QR code: the address to open (PUBLIC_URL when set) and how many demo cars are still free."""
    with LOCK:
        free = len(free_guest_cars()) if auth.DEMO else 0
    public = os.getenv("PUBLIC_URL", "").rstrip("/")
    return {"enabled": auth.DEMO, "url": public + "/join" if public else None, "free_cars": free}


@app.post("/api/join")
def join(body: JoinIn, request: Request):
    """A judge scans the QR code, types a first name and becomes the customer of one free demo car."""
    if not auth.DEMO:
        raise HTTPException(403, "Joining is only open in demo mode")
    name = re.sub(r"[^\w .'-]", "", body.name, flags=re.UNICODE).strip()[:30]
    if not name:
        raise HTTPException(422, "Please type your first name")
    now, ip = time.monotonic(), request.client.host if request.client else "?"
    recent = [t for t in JOINS.get(ip, []) if now - t < JOIN_WINDOW]
    everyone = [t for ts in JOINS.values() for t in ts if now - t < JOIN_WINDOW]
    if len(recent) >= JOIN_PER_IP or len(everyone) >= JOIN_TOTAL:
        raise HTTPException(429, "Too many joins right now — please wait a few minutes")
    JOINS[ip] = recent + [now]
    with LOCK:
        free = free_guest_cars()
        if not free:
            raise HTTPException(409, "All demo cars are taken — ask the presenter to reset the day")
        e = engine()
        job = e.jobs[free[0]]
        user = auth.USERS.create_guest(name, job.id)
        STATE["guests"][user["username"]] = job.id
        old = job.customer
        job.customer = name  # messages and the board now use the guest's name
        e.say("SYS", f"{name} joined from a phone as the customer of the {job.car} (was {old}).", "event")
        changed()
        return auth.session(user)


class DMSImport(BaseModel):
    repair_orders: list[dms.RepairOrder] = Field(min_length=1, max_length=200)


SAMPLE_ROS = Path(__file__).resolve().parents[1] / "samples" / "repair_orders_day.json"


@app.get("/api/dms/sample")
def dms_sample(_u=Depends(MANAGER)):
    """A sample day of repair orders (made-up data) to try the import with."""
    return json.loads(SAMPLE_ROS.read_text(encoding="utf-8"))


@app.post("/api/dms/import")
def dms_import(body: DMSImport, _u=Depends(MANAGER)):
    """Illustrative dealer-system adapter: load a day of repair orders and plan it."""
    AUTOPILOT.stop()
    scenario, lines, warnings = dms.import_day(body.repair_orders)
    with LOCK:
        e = new_engine(repeatable=True, scenario=scenario)
        STATE["engine"], STATE["dms_lines"] = e, lines
        STATE["dms_sent"] = dms.export_schedule(e, lines)
        e.say("DMS", f"Imported {len(scenario[5])} repair orders ({len(lines)} lines) from the dealer system."
              + (f" {len(warnings)} warning(s)." if warnings else ""), "event")
        for w in warnings:
            e.say("DMS", w, "warn")
        # parts the dealer system says are out of stock: Agent 4 sources them now, not when the job is due
        for oid in [o.id for o in e.ops.values() if any(e.parts[p].stock <= 0 for p in o.parts)]:
            e.parts_agent.handle_missing(oid, reason="dealer system: out of stock")
            e.approve_pending()  # importing the day is the manager's own action
        STATE["dms_sent"] = dms.export_schedule(e, lines)
        changed()
        return {"imported": len(scenario[5]), "lines": len(lines), "warnings": warnings,
                "schedule": STATE["dms_sent"]}


@app.get("/api/dms/schedule")
def dms_schedule(_u=Depends(MANAGER)):
    """Dispatch back to the dealer system: technician, bay, start, end and status per repair-order line."""
    with LOCK:
        if not STATE["dms_lines"]:
            raise HTTPException(404, "No repair orders imported today")
        return {"lines": dms.export_schedule(engine(), STATE["dms_lines"])}


@app.post("/api/reset")
def reset(body: Reset = Reset(), _u=Depends(MANAGER)):
    AUTOPILOT.stop()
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


@app.post("/api/ideas")
def ask_for_ideas(_u=Depends(MANAGER)):
    """Claude proposes up to 3 reassignments; each is re-solved by CP-SAT and shown with its real cost."""
    with LOCK:
        ctx = idea_box.context(engine())
    proposals = idea_box.ask_claude(LLM_CLIENT, ctx)  # outside the lock: the other screens keep updating
    source = "Claude" if proposals else "rules"
    with LOCK:
        e = engine()
        if proposals is None:
            proposals = idea_box.rule_ideas(e)
        deadline = time.monotonic() + idea_box.CHECK_DEADLINE
        checked = [idea_box.check(e, i) if time.monotonic() < deadline else idea_box.not_checked(i)
                   for i in proposals]
        e.ideas = {c["id"]: c for c in checked}
        good = sum(c["better"] for c in checked)
        e.say("IDEAS", f"{len(checked)} idea(s) from {source}, each re-checked by the optimizer: {good} would lower "
                       f"the lateness cost." if checked else f"No ideas from {source}: nothing to move.", "decision")
        changed()
        return jsonable({"source": source, "ideas": checked})


@app.post("/api/ideas/{iid}/apply")
def apply_idea(iid: str, _u=Depends(MANAGER)):
    """Apply a checked idea, only if a fresh check on the current plan still says it's better."""
    with LOCK:
        e = engine()
        old = e.ideas.get(iid)
        if not old:
            raise HTTPException(404, "Unknown idea — ask again")
        fresh = idea_box.check(e, old)
        if not fresh["better"]:
            raise HTTPException(409, f"Not applied: {fresh['verdict']}")
        e.say("IDEAS", f"Manager applied: {fresh['text']} ({fresh['verdict']})", "decision")
        result = e.pin(fresh["op"], fresh["bay"], fresh["tech"], None)
        e.ideas = {}
        return jsonable(changed({"applied": fresh, "outcome": result}))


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
        r = e.feedback_router.run(validate_days=validate_days())
        STORE.save_feedback("end_of_day", r)
        return jsonable(changed(r))


@app.get("/api/benchmark")
def benchmark(_u=Depends(MANAGER)):
    p = Path(__file__).resolve().parents[1] / "benchmark_results.json"
    if not p.exists():
        raise HTTPException(404, "run: python -m torque.simulate --days 30")
    r = json.loads(p.read_text(encoding="utf-8"))
    r.pop("rows", None)
    folder = p.parent
    if (folder / "impact_results.json").exists():  # python -m torque.impact
        r["impact"] = json.loads((folder / "impact_results.json").read_text(encoding="utf-8"))
    if (folder / "stress_results.json").exists():  # python -m torque.stress
        stress = json.loads((folder / "stress_results.json").read_text(encoding="utf-8"))
        r["stress"] = {k: v["summary"] if isinstance(v, dict) else v for k, v in stress.items()}
    return r


@app.get("/api/tuning")
def tuning(_u=Depends(MANAGER)):
    """Optuna tuning summary: training and held-out day cost, and whether the weights are in use."""
    return tuning_summary()


async def transcript_of(audio: UploadFile, lang: Optional[str]) -> str:
    """Whisper on a worker thread, so other screens keep updating while it runs."""
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    try:
        stt.check_upload(audio.content_type, len(data))
        return (await run_in_threadpool(stt.transcribe, data, audio.content_type, lang))[:MAX_TEXT]
    except stt.VoiceError as err:
        raise HTTPException(err.status, str(err))


def twilio_params(request: Request, form) -> tuple[str, dict]:
    """The URL Twilio signed (PUBLIC_URL behind a proxy) and the posted fields."""
    public = os.getenv("PUBLIC_URL", "").rstrip("/")
    url = public + request.url.path if public else str(request.url)
    return url, {k: v for k, v in form.items()}


@app.post("/api/whatsapp/inbound")
async def whatsapp_inbound(request: Request):
    """A customer's WhatsApp reply. YES/NO (or haan/nahi) answers extra work; anything else is a question."""
    url, params = twilio_params(request, await request.form())
    if not whatsapp.signature_ok(url, params, request.headers.get("X-Twilio-Signature")):
        raise HTTPException(403, "Invalid Twilio signature")
    sender = whatsapp.digits(params.get("From"))
    text = (params.get("Body") or "").strip()[:MAX_TEXT]
    user = next((u for u in auth.USERS.all() if u["role"] == "customer" and u.get("job")
                 and whatsapp.digits(u.get("phone")) == sender), None) if sender else None

    def answer() -> str:
        if not user:
            return "Sorry, we couldn't find a car booked under this number."
        with LOCK:
            r = customer_action(engine(), user, "ask", {"text": text})
            changed()
            return r.get("reply") or "Thanks!"
    reply = await run_in_threadpool(answer)
    from xml.sax.saxutils import escape
    return Response(f"<?xml version='1.0' encoding='UTF-8'?><Response><Message>{escape(reply)}</Message></Response>",
                    media_type="application/xml")


@app.post("/api/whatsapp/status")
async def whatsapp_status(request: Request):
    """Twilio delivery updates (queued, sent, delivered, read, failed) for messages we sent."""
    url, params = twilio_params(request, await request.form())
    if not whatsapp.signature_ok(url, params, request.headers.get("X-Twilio-Signature")):
        raise HTTPException(403, "Invalid Twilio signature")
    found = WHATSAPP.update_status(params.get("MessageSid", ""), params.get("MessageStatus", ""))
    if found:
        publish()
    return {"ok": found}


@app.post("/api/voice")
async def voice(audio: UploadFile = File(...), lang: Optional[str] = Form(None), _u=Depends(MANAGER)):
    """Manager: spoken message -> Agent 1 intake, like typing it."""
    text = await transcript_of(audio, lang)

    def handle() -> dict:
        with LOCK:  # held while re-planning: never on the event loop
            e = engine()
            ev = e.intake.parse(text)
            res = e.handle(ev) if ev.get("type") != "unknown" else {"ok": False}
            return jsonable(changed({"transcript": text, "event": ev, "outcome": res}))
    return await run_in_threadpool(handle)


@app.post("/api/voice/mechanic")
async def mechanic_voice(audio: UploadFile = File(...), lang: Optional[str] = Form(None),
                         u=Depends(auth.require("mechanic"))):
    """Mechanic: spoken message, handled exactly like a typed one ("say")."""
    text = await transcript_of(audio, lang)
    if not text:
        raise HTTPException(422, "Couldn't hear anything — please try again.")
    out = await run_in_threadpool(mechanic_do, "say", RoleAction(text=text, lang=lang), u)
    return {**out, "transcript": text}


def package_version(name: str) -> Optional[str]:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version(name)
    except PackageNotFoundError:
        return None


@app.get("/api/stack")
def stack():
    """Which technologies are active right now (public: judges can check it without signing in)."""
    tuned, tuned_message = load_global_defaults()
    in_container = bool(os.getenv("TORQUE_CONTAINER")) or Path("/.dockerenv").exists()  # set by our Dockerfile
    e = STATE["engine"]
    model = e.noshow.report() if e else None
    rows = [
        ("Claude API", "Agent 1 intake, Agent 6 triage, Agent 8b replies (tool use, structured output)",
         LLM_CLIENT.enabled, "on" if LLM_CLIENT.enabled else "off: built-in rules and templates"),
        ("Whisper (faster-whisper)", "server-side speech-to-text for browsers without speech recognition",
         stt.available(), "installed" if stt.available() else "not installed: browser speech recognition only"),
        ("OR-Tools CP-SAT", "Agent 7 optimizer: every scheduling decision", True,
         f"ortools {package_version('ortools')}, " + ("repeatable search" if repeatable_setting() else "parallel search")),
        ("XGBoost", "Agent 5 no-show risk (calibrated)", bool(model and model["model"] == "xgboost"),
         (f"live model: {model['model']}" if model else "loads with the first workshop day")),
        ("scikit-learn", "calibration, cross-validation, logistic regression fallback", True,
         package_version("scikit-learn")),
        ("NumPy", "booking history, simulation random streams", True, package_version("numpy")),
        ("SciPy", "Gamma-Poisson walk-in forecast, log-normal P50/P80 job times, Wilcoxon + bootstrap", True,
         package_version("scipy")),
        ("Optuna", "network-wide weights tuned on simulated days, checked on held-out days",
         tuning_summary()["available"], tuned_message),
        ("SimPy", "simulated days for the benchmark, tuning and end-of-day validation", True,
         package_version("simpy")),
        ("FastAPI + Pydantic", "REST API, WebSocket push, request validation", True,
         f"fastapi {package_version('fastapi')}, pydantic {package_version('pydantic')}"),
        ("Database", "accounts, event log, plan versions, feedback (SQLAlchemy Core)", True, db_kind(STORE.url)),
        ("WebSockets", "live push to every screen", True, "/ws"),
        ("WhatsApp via Twilio", "Agent 8b messages and replies", WHATSAPP.live,
         "live (allow-listed numbers)" if WHATSAPP.live else "simulated: missing " + ", ".join(whatsapp.missing_settings())),
        ("React, Vite, Tailwind, vis-timeline", "manager board, mechanic and customer screens, Gantt", DIST.exists(),
         "built" if DIST.exists() else "not built: cd frontend && npx vite build"),
        ("pytest", "test suite (cd backend && pytest -q)", package_version("pytest") is not None, package_version("pytest")),
        ("Docker", "Dockerfile, docker-compose.yml, render.yaml", in_container,
         "running in a container" if in_container else "not in a container now"),
    ]
    return {"env": "production" if production() else "demo",
            "items": [{"name": n, "used_for": u, "active": bool(a), "detail": d} for n, u, a, d in rows]}


@app.get("/api/health")
def health():
    return {"ok": True, "llm": LLM_CLIENT.enabled, "llm_error": LLM_CLIENT.last_error,
            "solver": "starved" if FAULTS.solver_starved else "normal", "repeatable": STATE["engine"].repeatable if STATE["engine"] else repeatable_setting(),
            "push": "off" if FAULTS.network_down() else "on", "env": "production" if production() else "demo",
            "db": db_kind(STORE.url), "whisper": stt.available(),
            "whatsapp": "twilio" if WHATSAPP.live else "simulated"}


SOCKET_LOCK_WAIT = 2.0  # seconds; a socket skips a round rather than wait for a long solve


def socket_update(u: dict, last: int) -> Optional[tuple[str, int]]:
    """Worker thread: the user's screen as JSON if it changed since `last`, else None.
    The workshop lock is held during CP-SAT solves, so it must never be waited for on the event loop."""
    if not LOCK.acquire(timeout=SOCKET_LOCK_WAIT):
        return None
    try:
        if FAULTS.just_restored():
            engine().say("SYS", "Connection restored — screens resynced.", "info")
            STATE["version"] += 1
        if STATE["version"] == last:
            return None
        v = role_view(u)
        v["version"] = STATE["version"]
        return json.dumps(v, default=str), STATE["version"]
    finally:
        LOCK.release()


@app.websocket("/ws")
async def ws(sock: WebSocket):
    if FAULTS.network_down():
        await sock.close(code=4503)
        return
    u = auth.read_token(sock.query_params.get("token"))
    await sock.accept()
    if not u:  # accepted first so the browser receives the code and doesn't mistake this for being offline
        await sock.close(code=4401)
        return
    last = -1
    try:
        while True:
            if FAULTS.network_down():
                await sock.close(code=4503)
                return
            if STATE["version"] != last or FAULTS.restore_pending():
                update = await asyncio.to_thread(socket_update, u, last)
                if update:
                    text, last = update
                    await sock.send_text(text)
            await asyncio.sleep(0.3)
    except (WebSocketDisconnect, RuntimeError):  # RuntimeError: sending after the browser went away
        return


# ---------------------------------------------------------------- serve the built dashboard
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/")
    def index():
        return FileResponse(DIST / "index.html")

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        # only files inside the built site: "..%2F" in the URL must never reach .env or the database
        f = (DIST / path).resolve()
        inside = f.is_relative_to(DIST.resolve()) and f.is_file()
        return FileResponse(f if inside else DIST / "index.html")
