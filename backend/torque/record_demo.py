"""
Record a scripted demo day from the REAL engine, for the shareable replay page.

    python -m torque.record_demo           ->  demo_recording.json
    python -m torque.record_demo --page    ->  also refreshes demo_page/demo.json (the shareable replay page)
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from .engine import Engine
from .scenario import build_scenario
from .simulate import make_true_speed


def snap_view(e: Engine) -> dict:
    s = e.snapshot()
    return {k: s[k] for k in ("now", "clock", "plan_version", "bays", "techs", "blocks", "jobs", "metrics",
                              "pending", "quotes", "approvals")}


def record(seed: int = 7, away_text: str = "Deepa doctor ke paas gayi, ek ghanta", away_at: int = 20) -> dict:
    class _P:
        pass
    p = _P()
    _, p.techs, *_ = build_scenario()
    e = Engine(noise=True, seed=seed, true_speed=make_true_speed(random.Random(seed), p), repeatable=True)
    steps = []
    mark = {"log": 0, "msg": 0}

    def step(title: str, story: str, highlight: str | None = None, extra: dict | None = None):
        s = snap_view(e)
        s["title"], s["story"], s["highlight"] = title, story, highlight
        s["log"] = e.log[mark["log"]:]
        s["messages"] = e.messages[mark["msg"]:]
        if extra:
            s.update(extra)
        mark["log"], mark["msg"] = len(e.log), len(e.messages)
        steps.append(json.loads(json.dumps(s, default=str)))

    step("9:00 am — the morning plan",
         "Torque plans all 8 cars (30 operations) together with OR-Tools CP-SAT. Agent 5 flags two risky bookings "
         "from booking history only and sends reminders. Agent 6 forecasts walk-ins and keeps pausable used-car "
         "work in the 10–12 window as an elastic buffer.")

    e.advance(40)
    step("9:00–9:40 — work starts", "Each operation passes the readiness gate, locks only its own tools, and "
         "unlocks them the moment it's done.")

    ev = e.intake.parse("Ravi ki Swift ka water pump nahi hai, part missing")
    e.handle(ev)
    needed = bool(e.pending)
    step("9:40 am — parts delay (Hinglish message)",
         "A technician types in Hinglish. Agent 1 turns it into a clean event; Agent 4 compares vendor vs two nearby "
         "branches on delay cost + transport, and picks the cheapest. The optimizer re-plans everyone so no bay waits.",
         "parts", {"approval_needed": needed})
    if e.pending:
        e.approve_pending()
        step("9:40 am — manager approves", "Agent 8a asked for approval because several jobs move; the manager approves.")

    e.advance(15)
    e.handle({"type": "no_show", "job": "C6"})
    step("9:55 am — no-show", f"Vikram's City ({round(100 * e.jobs['C6'].no_show_risk)}% predicted risk) doesn't arrive. The slot is freed and standby work "
         "is pulled forward, so the bay doesn't sit idle.", "noshow")

    e.advance(55)
    q = e.handle({"type": "walk_in", "description": "brakes failed, car not stopping properly",
                  "customer": "Mr. Sharma", "car": "Tata Punch"})["quote"]
    step("10:50 am — urgent walk-in: live quote",
         "A hard safety rule marks failed brakes as urgent. Agent 6 asks the optimizer for a live quote before "
         "saying yes, and uses the elastic buffer: it pauses used-car preparation so the emergency starts now. "
         "The ripple score shows who is affected.", "quote", {"quote": q})
    e.triage.accept(q["id"])
    step("10:50 am — walk-in accepted", "The emergency starts immediately; the paused filler work resumes later.")

    e.advance(away_at)
    e.handle(e.intake.parse(away_text))
    step(f"{e.snapshot()['clock']} — technician steps away",
         "A technician leaves for an hour (typed in Hinglish). Agent 3 plans the absence with a safety buffer, pauses "
         "any running job (the car leaves the lift so the bay is free) and the optimizer re-plans around her.", "away", {"approval_needed": bool(e.pending)})
    if e.pending:
        e.approve_pending()

    e.advance(30)
    r = e.handle({"type": "extra_work", "job": "C5", "description": "Rear wiper motor replacement",
                  "minutes": 40, "cost": 1800})
    step("11:40 am — extra work found", "Agent 8b asks Pooja on WhatsApp (photo + price). The bay isn't held while "
         "she decides.", "approval")
    e.answer_approval(r["approval"], True)
    step("11:45 am — customer says yes", "The extra step is inserted into her car's work order and the day is "
         "re-planned; her promised time moves by the agreed 40 minutes.")

    waiting = [o for o in e.ops.values() if o.status == "waiting" and o.id in e.plan and o.skill in ("general",)]
    if waiting:
        op = waiting[0]
        alt = next((t for t in ("rahul", "deepa", "arun") if t != e.plan[op.id]["tech"]), "rahul")
        w = e.why_not(op.id, alt)
        step(f"“Why not {e.techs[alt].name}?”", "The manager asks for an alternative. Torque re-solves with that "
             "choice forced and compares the cost, so the AI is never a black box.", "whynot", {"why": w})

    e.advance(600)
    for j in e.jobs.values():
        if j.status == "done" and j.customer_type != "internal":
            late = max(e.ops[o].actual_end or 0 for o in j.ops) > (j.promised or 10_000)
            e.rate(j.id, "down" if late else "up")
    step("6:00 pm — day complete", "Every car is delivered. Customers rate “ready on time?” with one tap.")

    rep = e.feedback_router.run(validate_days=2)
    step("End of day — Agent 9 learns", "Agent 9 routes the day's feedback to the right agents, tests the proposed "
         "updates on simulated days, and lets them go live only if they win.", "learn", {"eod": rep})
    return {"steps": steps, "solve_times": e.solve_times}


PAGE_METRICS = ("tech_productivity", "bay_utilization", "waiters_on_time", "on_time_pct", "worst_lateness", "profit",
                "last_solve_s")
PAGE_BLOCK = ("id", "job", "customer", "car", "name", "type", "status", "start", "end", "bay", "tech", "emergency",
              "pausable", "tools")
PAGE_JOB = ("id", "customer", "car", "type", "status", "promised_clock", "finish_clock", "late", "no_show_risk", "rating")


def page_data(data: dict) -> dict:
    """The smaller format the replay page (demo_page/index.html) reads."""
    first = data["steps"][0]
    steps = []
    for s in data["steps"]:
        out = {k: s[k] for k in ("title", "story", "highlight", "clock", "now", "plan_version")}
        out["metrics"] = {k: s["metrics"].get(k) for k in PAGE_METRICS}
        out["blocks"] = [{k: b.get(k) for k in PAGE_BLOCK} for b in s["blocks"]]
        out["jobs"] = [{k: j.get(k) for k in PAGE_JOB} for j in s["jobs"]]
        out["log"] = [{"a": l["agent"], "t": l["text"]} for l in s["log"]]
        out["msgs"] = [{k: m[k] for k in ("time", "to", "role", "text")} for m in s["messages"]]
        for k in ("approval_needed", "quote", "why", "eod"):
            if k in s:
                out[k] = s[k]
        steps.append(out)
    return {"bays": [{"id": b["id"], "name": b["name"]} for b in first["bays"]],
            "techs": [{"id": t["id"], "name": t["name"]} for t in first["techs"]],
            "solve_times": data["solve_times"], "steps": steps}


if __name__ == "__main__":
    import sys
    out = Path(__file__).resolve().parents[1] / "demo_recording.json"
    data = record()
    out.write_text(json.dumps(data, default=str))
    print(f"{len(data['steps'])} steps recorded -> {out}; solve times {data['solve_times']}")
    if "--page" in sys.argv:
        page = Path(__file__).resolve().parents[2] / "demo_page" / "demo.json"
        page.write_text(json.dumps(page_data(json.loads(json.dumps(data, default=str))), ensure_ascii=False),
                        encoding="utf-8")
        print(f"replay page data -> {page}")
