"""
What changed between the previous plan and the one just committed, so a re-plan can be seen at a glance.

Only work that hasn't started is compared: started and finished work can't move.
"""
from __future__ import annotations

from .models import clock


def _where(e, a: dict) -> str:
    bay = e.bays[a["bay"]].name if a.get("bay") else "Road"
    return f"{clock(a['start'])} · {bay} · {e.techs[a['tech']].name}"


def _differences(e, old: dict, new: dict) -> dict:
    """What differs, as short texts: {"time": "+25 min", "bay": "Bay 2 → Bay 3", "tech": "Arun → Rahul"}."""
    out = {}
    if new["start"] != old["start"]:
        out["time"] = f"{new['start'] - old['start']:+d} min"
    if new.get("bay") != old.get("bay"):
        before, after = (e.bays[x].name if x else "Road" for x in (old.get("bay"), new.get("bay")))
        out["bay"] = f"{before} → {after}"
    if new["tech"] != old["tech"]:
        out["tech"] = f"{e.techs[old['tech']].name} → {e.techs[new['tech']].name}"
    return out


def plan_changes(e, old_plan: dict) -> list[dict]:
    """Compare `old_plan` with the engine's current plan. Empty for the first plan of the day."""
    items = []
    for oid, op in e.ops.items():
        job = e.jobs[op.job_id]
        if op.status != "waiting" or job.status == "cancelled":
            continue
        old = old_plan.get(oid)
        # the rest of a job paused mid-way has a new id: compare it with where it was running
        paused = old is None and op.paused_from is not None
        old = op.paused_from if paused else old
        new = e.plan.get(oid)
        if old is None:
            continue  # brand-new work (walk-in, extra repair) has no previous position
        diff = _differences(e, old, new) if new else {}
        if new is None:
            kind, label = "postponed", "Moved to tomorrow"
        elif paused or diff:
            kind = "paused" if paused else "moved"
            label = " · ".join((["Paused"] if paused else []) + list(diff.values()))
        else:
            continue
        keep = ("start", "end", "bay", "tech")
        items.append({
            "op": oid, "job": job.id, "car": job.car, "customer": job.customer, "name": op.name, "kind": kind,
            "old": {k: old.get(k) for k in keep}, "new": {k: new.get(k) for k in keep} if new else None,
            "shift": new["start"] - old["start"] if new else None, "label": label, "diff": diff,
            "old_text": _where(e, old), "new_text": _where(e, new) if new else "tomorrow",
        })
    items.sort(key=lambda c: (c["new"]["start"] if c["new"] else 10_000, c["car"]))
    return items
