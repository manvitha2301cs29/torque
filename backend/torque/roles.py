"""
Role-specific views and actions (mechanic, customer) on top of the shared engine.
Every reply comes back in the language the person used (see lang.py).
"""
from __future__ import annotations

import re
from typing import Optional

from .lang import detect, reply
from .models import clock


# ---------------------------------------------------------------- helpers
def _where(e, bay: Optional[str]) -> str:
    return e.bays[bay].name if bay and bay in e.bays else "Road"


def _running_of(e, tid: str):
    return next((o for o in e.ops.values() if o.status == "running" and o.actual_tech == tid), None)


def _next_of(e, tid: str, n: int = 4) -> list:
    rows = [(a["start"], oid, a) for oid, a in e.plan.items()
            if a["tech"] == tid and oid in e.ops and e.ops[oid].status == "waiting"
            and e.jobs[e.ops[oid].job_id].status != "cancelled"]
    rows.sort()
    return rows[:n]


def _next_text(e, tid: str) -> str:
    nx = _next_of(e, tid, 1)
    if not nx:
        return "nothing more planned"
    s, oid, a = nx[0]
    o = e.ops[oid]
    return f"{o.name} on the {e.jobs[o.job_id].car}, {_where(e, a['bay'])}, {clock(s)}"


def _chosen_source(e) -> tuple[str, str]:
    for entry in reversed(e.log[-20:]):
        if entry.get("agent") == "A4":
            m = re.search(r"Chosen: (.+?) \(arrives (.+?)\)", entry.get("text", ""))
            if m:
                return m.group(1), m.group(2)
    return "the vendor", "soon"


def _needs_approval(res) -> bool:
    return isinstance(res, dict) and bool(res.get("pending"))


# ---------------------------------------------------------------- mechanic
def mechanic_view(e, user: dict) -> dict:
    tid = user["tech"]
    t = e.techs[tid]
    cur = _running_of(e, tid)
    current = None
    if cur:
        j = e.jobs[cur.job_id]
        end = e.run_end.get(cur.id, e.now)
        start = cur.actual_start or e.now
        pct = 0 if end <= start else max(0, min(100, round((e.now - start) / (end - start) * 100)))
        current = {"op": cur.id, "name": cur.name, "car": j.car, "customer": j.customer, "where": _where(e, cur.actual_bay),
                   "tools": [e.tools[x].name for x in cur.tools if x in e.tools], "parts": [e.parts[p].name for p in cur.parts if p in e.parts],
                   "started": clock(start), "finish": clock(end), "left": max(0, end - e.now), "progress": pct,
                   "emergency": j.emergency}
    nxt = []
    for s, oid, a in _next_of(e, tid):
        o = e.ops[oid]
        j = e.jobs[o.job_id]
        nxt.append({"op": oid, "start": clock(s), "name": o.name, "car": j.car, "where": _where(e, a["bay"]),
                    "minutes": a["end"] - a["start"], "type": j.customer_type, "emergency": j.emergency})
    away = next(({"until": clock(en), "reason": r} for s, en, r in t.away if s <= e.now < en), None)
    done = sum(1 for o in e.ops.values() if o.status == "done" and o.actual_tech == tid)
    return {
        "role": "mechanic", "now": e.now, "clock": e.clock if hasattr(e, "clock") else clock(e.now),
        "me": {"id": tid, "name": t.name, "skills": sorted(t.skills), "lunch": [clock(t.lunch[0]), clock(t.lunch[1])],
               "away": away, "done_today": done},
        "current": current, "next": nxt,
        "manager_reviewing": bool(e.pending),
        "messages": [m for m in e.messages if m["role"] == "technician" and m["to"] == t.name][-5:],
        "day_closed": e.day_closed,
    }


def mechanic_action(e, user: dict, action: str, body: dict) -> dict:
    tid, name = user["tech"], user["name"]
    lang = body.get("lang") or "en"
    text = (body.get("text") or "").strip()
    llm = e.llm
    if action == "say":
        if not text:
            return {"reply": "", "lang": lang}
        lang = detect(text)
        ev = e.intake.parse(text if name.lower() in text.lower() else f"[{name}] {text}")
        # fill in what a mechanic means by "I" / "this car"
        if ev["type"] in ("tech_away", "tech_back") and not ev.get("tech"):
            ev["tech"] = name
        cur = _running_of(e, tid)
        if ev["type"] in ("op_done", "extra_work", "part_delay") and not ev.get("customer") and not ev.get("job"):
            if cur:
                ev["job"] = cur.job_id
            elif ev["type"] == "part_delay":
                nx = [e.ops[oid] for _, oid, _ in _next_of(e, tid, 6) if e.ops[oid].parts]
                if nx:
                    ev["op"] = nx[0].id
        if ev["type"] == "unknown":
            e.say("A2", f"Couldn't match {name}'s message to an action.", "warn")
            return {"reply": reply(llm, "unknown", lang, text), "lang": lang}
        action, body = ev["type"], {**body, **ev}

    if action in ("done", "op_done"):
        cur = _running_of(e, tid)
        if not cur:
            return {"reply": reply(llm, "failed", lang, text, why="no job is running for you right now"), "lang": lang}
        res = e.mark_done(cur.id)
        return {"reply": reply(llm, "done", lang, text, next=_next_text(e, tid)), "lang": lang, "result": res}

    if action in ("away", "tech_away"):
        mins = int(body.get("minutes") or 30)
        res = e.technician.away(tid, mins, body.get("reason") or "away")
        t = e.techs[tid]
        until = next((clock(en) for s, en, r in reversed(t.away) if s <= e.now < en), clock(e.now + mins))
        also = "need_approval" if _needs_approval(res) else None
        return {"reply": reply(llm, "away", lang, text, also=also, until=until), "lang": lang, "result": res}

    if action in ("back", "tech_back"):
        res = e.technician.back(tid)
        return {"reply": reply(llm, "back", lang, text, next=_next_text(e, tid)), "lang": lang, "result": res}

    if action in ("part", "part_delay"):
        op = body.get("op")
        if not op and body.get("job") is None and not body.get("customer"):
            cur = _running_of(e, tid)
            if cur and cur.parts:
                op = cur.id
            else:
                cand = [e.ops[oid] for _, oid, _ in _next_of(e, tid, 6) if e.ops[oid].parts]
                op = cand[0].id if cand else None
        ev = {"op": op, "job": body.get("job"), "customer": body.get("customer"), "part": body.get("part")}
        op_id = e.resolve_op_for_part(ev)
        if not op_id:
            return {"reply": reply(llm, "failed", lang, text, why="none of your jobs uses a part"), "lang": lang}
        o = e.ops[op_id]
        res = e.parts_agent.handle_missing(op_id, reason="reported")
        src, eta = _chosen_source(e)
        part = next((e.parts[p].name for p in o.parts if p in e.parts), "part")
        also = "need_approval" if _needs_approval(res) else None
        return {"reply": reply(llm, "part_delay", lang, text, also=also, part=part, car=e.jobs[o.job_id].car, source=src, eta=eta),
                "lang": lang, "result": res}

    if action in ("extra", "extra_work"):
        jid = e.resolve_job(body) if (body.get("job") or body.get("customer")) else None
        if not jid:
            cur = _running_of(e, tid)
            jid = cur.job_id if cur else None
        if not jid:
            return {"reply": reply(llm, "failed", lang, text, why="start a job first, then report extra work"), "lang": lang}
        res = e.request_extra_work(jid, body.get("description") or "Extra repair found",
                                   int(body.get("minutes") or 30), int(body.get("cost") or 1500))
        return {"reply": reply(llm, "extra", lang, text, customer=e.jobs[jid].customer), "lang": lang, "result": res}

    if action in ("no_show", "walk_in"):
        res = e.handle(body)
        return {"reply": reply(llm, "customer_other", lang, text), "lang": lang, "result": res}

    return {"reply": reply(llm, "unknown", lang, text), "lang": lang}


# ---------------------------------------------------------------- customer
def customer_view(e, user: dict) -> dict:
    j = e.jobs[user["job"]]
    proj = e.projected_finish(e.plan)
    ops = [e.ops[o] for o in j.ops if o in e.ops]
    if j.status == "done":
        eta = max((o.actual_end or 0) for o in ops)
    else:
        eta = proj.get(j.id)
    steps = []
    for o in ops:
        if o.status in ("done", "running"):
            s, en, tech = o.actual_start, (o.actual_end if o.status == "done" else e.run_end.get(o.id)), o.actual_tech
        else:
            a = e.plan.get(o.id, {})
            s, en, tech = a.get("start"), a.get("end"), a.get("tech")
        steps.append({"name": o.name, "status": o.status, "start": clock(s) if s is not None else None,
                      "end": clock(en) if en is not None else None,
                      "tech": e.techs[tech].name if tech in e.techs else None})
    current = next((s for s in steps if s["status"] == "running"), None)
    return {
        "role": "customer", "now": e.now, "clock": clock(e.now),
        "car": {"id": j.id, "car": j.car, "customer": j.customer, "type": j.customer_type, "status": j.status,
                "promised": clock(j.promised) if j.promised is not None else None,
                "eta": clock(eta) if eta is not None else None,
                "late": (max(0, eta - j.promised) if (eta is not None and j.promised is not None) else 0),
                "rating": j.rating, "value": j.value},
        "steps": steps, "current": current,
        "approvals": [a for a in e.approvals.values() if a["job"] == j.id and a["status"] == "waiting"],
        "messages": [m for m in e.messages if m["role"] == "customer" and m["to"] == j.customer][-6:],
        "day_closed": e.day_closed,
    }


YES = {"yes", "haan", "han", "ha", "ok", "okay", "theek", "thik", "kar do", "karo", "हाँ", "हां", "ठीक", "कर दो"}
NO = {"no", "nahi", "nahin", "mat", "na", "नहीं", "मत"}


def customer_action(e, user: dict, action: str, body: dict) -> dict:
    jid = user["job"]
    j = e.jobs[jid]
    text = (body.get("text") or "").strip()
    lang = detect(text) if text else (body.get("lang") or "en")
    llm = e.llm

    def eta_now():
        v = customer_view(e, user)["car"]["eta"]
        return v or "–"

    if action == "approval":
        rid = body.get("id")
        ap = e.approvals.get(rid)
        if not ap or ap["job"] != jid:
            return {"reply": reply(llm, "failed", lang, text, why="that request isn't for your car"), "lang": lang}
        res = e.answer_approval(rid, bool(body.get("approved")))
        return {"reply": reply(llm, "approved" if body.get("approved") else "declined", lang, text, eta=eta_now()),
                "lang": lang, "result": res}

    if action == "rate":
        if j.status != "done":
            return {"reply": reply(llm, "failed", lang, text, why="you can rate after pickup"), "lang": lang}
        res = e.rate(jid, body.get("rating"))
        return {"reply": "", "lang": lang, "result": res}

    if action == "ask":
        low = text.lower()
        words = set(re.findall(r"[\wऀ-ॿ]+", low))
        waiting = [a for a in e.approvals.values() if a["job"] == jid and a["status"] == "waiting"]
        if waiting and (words & YES or words & NO):
            approved = bool(words & YES) and not (words & NO)
            e.answer_approval(waiting[0]["id"], approved)
            return {"reply": reply(llm, "approved" if approved else "declined", lang, text, eta=eta_now()), "lang": lang}
        v = customer_view(e, user)
        e.say("A8b", f"{j.customer} asked: “{text}”", "info")
        if j.status == "done":
            return {"reply": reply(llm, "eta_done", lang, text, car=j.car), "lang": lang}
        if any(w in low for w in ("when", "kab", "ready", "time", "eta", "कब", "तैयार", "status", "kitna", "how long")) or len(words) <= 3:
            from .lang import template
            step = v["current"]["name"] if v["current"] else template("waiting_step", lang)
            return {"reply": reply(llm, "eta", lang, text, car=j.car, eta=v["car"]["eta"] or "today", step=step),
                    "lang": lang}
        return {"reply": reply(llm, "customer_other", lang, text), "lang": lang}

    return {"reply": "", "lang": lang}
