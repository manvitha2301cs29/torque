"""
Manual dispatching rules, used as comparison baselines in the benchmark.

  FCFS : first come, first served (order of arrival / booking)
  EDD  : earliest due date first (earliest promised time first)

Each puts operations one at a time into the earliest slot where a matching
technician, bay and tools are free. No look-ahead, no trade-offs between cars.
"""
from __future__ import annotations

from .optimizer import Problem, duration_for, eligible_bays, eligible_techs


def _free(busy: list[tuple[int, int]], s: int, e: int) -> bool:
    return all(e <= bs or s >= be for bs, be in busy)


def _tool_ok(uses: list[tuple[int, int]], s: int, e: int, cap: int) -> bool:
    # check maximum overlap within [s, e)
    points = sorted({s} | {bs for bs, be in uses if s <= bs < e})
    for p in points:
        if sum(1 for bs, be in uses if bs <= p < be) >= cap:
            return False
    return True


def fixed_slot(op, P: Problem, keep_frozen: bool) -> dict:
    """A manager pin, or the frozen slot of work starting within 15 minutes, under the same conditions as the
    optimizer, so the rule plan never moves a job a mechanic is about to start."""
    if op.pin:
        return op.pin
    if not keep_frozen:
        return {}
    fz = op.freeze
    if fz and fz["start"] >= op.earliest and fz.get("tech") in {t["id"] for t in eligible_techs(op, P.techs)} \
            and (not op.needs_bay or fz.get("bay") in eligible_bays(op, P.bays)):
        return fz
    return {}


def greedy(P: Problem, rule: str = "fcfs", filler_due: int | None = None, keep_frozen: bool = False) -> dict:
    """filler_due and keep_frozen are for the optimizer's own rule plan only (warm start and the "never worse
    than the rule" check); the manual-rule baselines in the benchmark never use them, so they stay as they were."""
    bay_busy = {b["id"]: [] for b in P.bays}
    tech_busy = {t["id"]: [tuple(x) for x in t["blocks"]] for t in P.techs}
    tool_use = {k: [] for k in P.tools}
    car_busy: dict[str, list] = {}
    for r in P.running:
        if r.get("bay"):
            bay_busy.setdefault(r["bay"], []).append((r["start"], r["end"]))
        tech_busy.setdefault(r["tech"], []).append((r["start"], r["end"]))
        for tl in r.get("tools", []):
            tool_use.setdefault(tl, []).append((r["start"], r["end"]))
        car_busy.setdefault(r["job"], []).append((r["start"], r["end"]))

    # manager pins and frozen slots are hard rules: reserve them first so nothing else takes them
    reserved: dict[str, list] = {}
    by_tech = {t["id"]: t for t in P.techs}
    fixed = {op.id: fixed_slot(op, P, keep_frozen) for op in P.ops}
    for op in P.ops:
        pin = fixed[op.id]
        if pin.get("start") is None or pin.get("tech") not in by_tech:
            continue
        slot = (pin["start"], pin["start"] + duration_for(op, by_tech[pin["tech"]]))
        for busy in [tech_busy[pin["tech"]]] + ([bay_busy[pin["bay"]]] if pin.get("bay") in bay_busy else []):
            busy.append(slot)
            reserved.setdefault(op.id, []).append((busy, slot))

    def key(op):
        j = P.jobs[op.job]
        emerg = -1 if fixed[op.id] else 0 if j.get("emergency") else 1
        if rule == "edd":
            due = j["promised"] if j.get("promised") is not None else (
                filler_due if filler_due is not None and j.get("type") == "internal" else 10_000)
            return (emerg, due, op.id)
        return (emerg, j["arrival"], op.id)

    remaining = sorted(P.ops, key=key)
    plan, postponed, ends = {}, [], {}
    progress = True
    while remaining and progress:
        progress = False
        for op in list(remaining):
            if any(p in {o.id for o in remaining} for p in op.preds):
                continue  # predecessor not placed yet
            if any(p in postponed for p in op.preds):
                postponed.append(op.id)
                remaining.remove(op)
                progress = True
                continue
            earliest = max([op.earliest] + [ends[p] for p in op.preds if p in ends])
            best = None
            bays = eligible_bays(op, P.bays) if op.needs_bay else [None]
            techs = eligible_techs(op, P.techs)
            pin = fixed[op.id]
            for busy, slot in reserved.pop(op.id, []):
                busy.remove(slot)
            if pin.get("tech"):
                techs = [t for t in techs if t["id"] == pin["tech"]]
            if pin.get("bay") and op.needs_bay:
                bays = [x for x in bays if x == pin["bay"]]
            for t in techs:
                d = duration_for(op, t)
                cands = {earliest} | {e for _, e in tech_busy[t["id"]]} | {
                    e for b in bays if b for _, e in bay_busy[b]} | {e for _, e in car_busy.get(op.job, [])} | {
                    e for tl in op.tools for _, e in tool_use.get(tl, [])}
                if pin.get("start") is not None:
                    cands = {pin["start"]}
                for s in sorted(c for c in cands if c >= earliest):
                    e = s + d
                    if e > P.horizon:
                        break
                    if not _free(tech_busy[t["id"]], s, e) or not _free(car_busy.get(op.job, []), s, e):
                        continue
                    if any(not _tool_ok(tool_use.get(tl, []), s, e, P.tools.get(tl, 1)) for tl in op.tools):
                        continue
                    bay = next((b for b in bays if b is None or _free(bay_busy[b], s, e)), "none")
                    if bay == "none":
                        continue
                    if best is None or s < best[0]:
                        best = (s, e, t["id"], bay)
                    break
            remaining.remove(op)
            progress = True
            if best is None:
                postponed.append(op.id)
                continue
            s, e, tid, bay = best
            plan[op.id] = {"bay": bay, "tech": tid, "start": s, "end": e}
            ends[op.id] = e
            tech_busy[tid].append((s, e))
            if bay:
                bay_busy[bay].append((s, e))
            for tl in op.tools:
                tool_use.setdefault(tl, []).append((s, e))
            car_busy.setdefault(op.job, []).append((s, e))
    postponed += [o.id for o in remaining]
    return {"status": f"GREEDY-{rule.upper()}", "plan": plan, "postponed": postponed, "levels": {}, "seconds": 0.0}
