"""
"Ask for ideas": Claude proposes, the optimizer checks.

Claude reads the plan's at-risk cars and suggests up to 3 reassignments (a job to another technician or bay).
It never changes the plan: every idea is re-solved by CP-SAT with that choice forced, scored on the same
lateness cost the optimizer uses, and shown with its real effect. A manager can apply an idea only if the
check proves it lowers the cost. Without Claude, the same check runs on rule-based ideas.
"""
from __future__ import annotations

import copy
import itertools
from typing import Optional

from .models import clock

MAX_IDEAS = 3
CHECK_TIME_LIMIT = 0.12   # solver budget per check (a third of a normal re-plan): checks hold the workshop lock
CHECK_DEADLINE = 20.0     # seconds for all checks together, so a slow server never freezes for minutes
MAX_OPS_IN_PROMPT = 40
_ids = itertools.count(1)


def at_risk(e) -> list[dict]:
    """Customer cars ordered by how close (or past) their promised time the plan finishes."""
    proj = e.projected_finish(e.plan)
    out = []
    for j in e.active_jobs():
        if j.customer_type == "internal" or j.promised is None or j.status == "done" or proj.get(j.id) is None:
            continue
        out.append({"job": j.id, "car": j.car, "customer": j.customer, "type": j.customer_type,
                    "promised": j.promised, "finish": proj[j.id], "slack": j.promised - proj[j.id]})
    return sorted(out, key=lambda r: r["slack"])


def movable(e) -> list:
    return [o for o in e.ops.values() if o.status == "waiting" and o.id in e.plan and not o.pinned]


def context(e) -> dict:
    """What Claude sees: a snapshot of the plan. Read under the workshop lock, then Claude is called without it."""
    risk = at_risk(e)[:6]
    focus = {r["job"] for r in risk}
    ops = sorted(movable(e), key=lambda o: (o.job_id not in focus, e.plan[o.id]["start"]))[:MAX_OPS_IN_PROMPT]
    lines = []
    for o in ops:
        a = e.plan[o.id]
        able = [t.id for t in e.techs.values() if o.skill in t.skills]
        lines.append(f"{o.id}: {e.jobs[o.job_id].car} — {o.name}, {clock(a['start'])}–{clock(a['end'])}, "
                     f"tech {a['tech']}, bay {a['bay'] or 'road'}; skill {o.skill}; qualified: {', '.join(able)}")
    cars = [f"{r['car']} ({r['type']}, {r['customer']}): promised {clock(r['promised'])}, planned to finish "
            f"{clock(r['finish'])} ({'late by ' + str(-r['slack']) if r['slack'] < 0 else str(r['slack']) + ' min spare'})"
            for r in risk]
    return {"now": clock(e.now), "cars": cars, "ops": lines, "op_ids": [o.id for o in ops],
            "techs": sorted(e.techs), "bays": sorted(e.bays)}


def ask_claude(llm, ctx: dict) -> Optional[list[dict]]:
    if not (llm and llm.enabled) or not ctx["op_ids"]:
        return None
    schema = {"type": "object", "properties": {"ideas": {"type": "array", "maxItems": MAX_IDEAS, "items": {
        "type": "object", "properties": {
            "op": {"type": "string", "enum": ctx["op_ids"]},
            "tech": {"type": "string", "enum": ctx["techs"], "description": "another qualified technician"},
            "bay": {"type": "string", "enum": ctx["bays"], "description": "another bay, if that helps"},
            "why": {"type": "string", "description": "one short sentence for the workshop manager"}},
        "required": ["op", "why"]}}}, "required": ["ideas"]}
    out = llm.structured(
        system=("You help the manager of an Indian car workshop. A CP-SAT optimizer already made the plan; your ideas "
                "will each be re-checked by that optimizer, which may reject them. Suggest up to 3 reassignments "
                "(move one job to another qualified technician and/or bay) that could get at-risk cars out sooner. "
                "Only use technicians listed as qualified for the job."),
        user=f"Time now: {ctx['now']}\nCars closest to their promise:\n" + "\n".join(ctx["cars"] or ["none"])
             + "\n\nJobs not started yet:\n" + "\n".join(ctx["ops"]),
        tool_name="suggest_ideas", schema=schema, max_tokens=500)
    if not out:
        return None
    return [i for i in out.get("ideas", []) if isinstance(i, dict) and i.get("op")][:MAX_IDEAS]


def rule_ideas(e) -> list[dict]:
    """Without Claude: for the at-risk cars' next jobs, try each other qualified technician."""
    ideas = []
    for r in at_risk(e):
        nxt = sorted((o for o in movable(e) if o.job_id == r["job"]), key=lambda o: e.plan[o.id]["start"])
        for o in nxt[:1]:
            cur = e.plan[o.id]["tech"]
            for t in e.techs.values():
                if o.skill in t.skills and t.id != cur:
                    ideas.append({"op": o.id, "tech": t.id,
                                  "why": f"{t.name} also has the {o.skill} skill; might free up the {r['car']} sooner."})
                    if len(ideas) >= MAX_IDEAS:
                        return ideas
    return ideas


def not_checked(idea: dict) -> dict:
    return {"id": f"I{next(_ids)}", "op": idea.get("op"), "tech": idea.get("tech"), "bay": idea.get("bay"),
            "why": idea.get("why", "")[:200], "better": False, "possible": False, "text": f"Move {idea.get('op')}",
            "verdict": "Not checked: the server ran out of time for more checks. Ask again in a moment."}


def check(e, idea: dict, time_limit: float = CHECK_TIME_LIMIT) -> dict:
    """Re-solve with the idea forced and compare with the current plan (same cost the optimizer uses)."""
    op = e.ops.get(idea.get("op"))
    tech = idea.get("tech") if idea.get("tech") in e.techs else None
    bay = idea.get("bay") if idea.get("bay") in e.bays else None
    out = {"id": f"I{next(_ids)}", "op": idea.get("op"), "tech": tech, "bay": bay, "why": idea.get("why", "")[:200],
           "plan_version": e.plan_version, "better": False}
    if not op or op.status != "waiting" or op.id not in e.plan or not (tech or bay):
        return {**out, "possible": False, "verdict": "Not a job that can still be moved."}
    cur = e.plan[op.id]
    car = e.jobs[op.job_id].car
    what = " and ".join(x for x in (f"to {e.techs[tech].name}" if tech else "", f"to {e.bays[bay].name}" if bay else "") if x)
    out["text"] = f"Move {car}: {op.name} {what}"
    if (tech or cur["tech"]) == cur["tech"] and (bay or cur["bay"]) == cur["bay"]:
        return {**out, "possible": False, "verdict": "That is already the plan."}
    if tech and op.skill not in e.techs[tech].skills:
        return {**out, "possible": False, "verdict": f"Rejected: {e.techs[tech].name} doesn't have the {op.skill} skill."}
    if bay and not set(op.equipment) <= e.bays[bay].equipment:
        return {**out, "possible": False, "verdict": f"Rejected: {e.bays[bay].name} lacks the equipment."}
    test = copy.deepcopy(op)
    test.pinned = {"tech": tech, "bay": bay, "start": None}
    res = e.solve(e.build_problem(override_ops={op.id: test}, time_limit=time_limit))
    if res["status"] in ("INFEASIBLE", "MODEL_INVALID", "UNKNOWN") or op.id not in res["plan"]:
        return {**out, "possible": False, "verdict": "Rejected: no valid plan with that choice today."}
    rip = e.ripple(res["plan"])
    delta, home = rip["cost_delta"], rip["postponed"]
    better = delta < 0 and not home
    if better:
        verdict = f"Better: ₹{-delta:,} less in lateness penalties."
    elif home:
        verdict = "Worse: a customer's car would not be finished today."
    elif delta > 0:
        verdict = f"Worse: ₹{delta:,} more in lateness penalties."
    else:
        verdict = "No gain: the current plan is as good."
    delayed = [f"{d['customer']} +{d['minutes']} min" for d in rip["delayed"] if d["type"] != "internal"][:3]
    return {**out, "possible": True, "better": better, "cost_delta": delta, "verdict": verdict,
            "delays": delayed, "start": clock(res["plan"][op.id]["start"])}
