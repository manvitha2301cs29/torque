"""
Agent 7 - Dispatch optimizer (Google OR-Tools CP-SAT).

Plans EVERY waiting operation of EVERY car at once:
  which technician, which bay, what start time (or postpone to tomorrow).

Hard rules (never broken)
  * one operation per bay at a time, one per technician at a time
  * a car is in one place at a time (operations of a job never overlap)
  * operation order (diagnosis before repair ...)
  * skills and bay equipment must match
  * tools: never more operations using a tool than units exist (Cumulative)
  * lunch, absences and shift ends; work already running is locked
  * pinned operations stay where the manager put them

Goal, solved level by level (lexicographic: a later level can never make an earlier one worse):
  Level 1  emergencies start as early as possible (safety)
  Level 2  keep promises: growing lateness penalty x customer weight, SLA penalties, safety margin,
           postponements
  Level 3  elastic buffer: keep pausable filler work in the high walk-in hours
  Level 4  efficiency + staff comfort: finish early, fewer changes, balanced workload, preferred technicians
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from ortools.sat.python import cp_model

TYPE_WEIGHT = {"waiter": 3, "dropoff": 1, "fleet": 2, "internal": 0}
# efficiency level: weight on finishing early (keeps bays and technicians busy) and on an even workload
EFFICIENCY = {"finish": 1, "balance": 2}
LATE_TIERS = [(10, 10), (20, 30), (None, 80)]  # first 10 min: 10/min, next 20: 30/min, beyond: 80/min

# Repeatable mode only: solver work allowed per level, in CP-SAT deterministic units, for a 0.35 s time_limit.
# Counting work instead of seconds gives the same plan every run, on a busy or a slow machine too.
WORK_BUDGET = {"emergency": 0.05, "promises": 0.1, "buffer": 0.02, "efficiency": 0.008, "flat": 0.15}
STANDARD_TIME_LIMIT = 0.35
STARVED_TIME_LIMIT = 0.005  # fault injection: too little time to find any plan


def lateness_cost(late_min: float, ctype: str, sla: int = 0) -> int:
    """Same growing penalty the solver uses - for ripple scores and reports."""
    if late_min <= 0:
        return 0
    w = TYPE_WEIGHT.get(ctype, 1)
    rest, cost = late_min, 0
    for cap, rate in LATE_TIERS:
        take = rest if cap is None else min(rest, cap)
        cost += take * rate
        rest -= take
        if rest <= 0:
            break
    return int(round(w * cost + (sla if sla else 0)))


def postpone_cost(ctype: str, value: int) -> int:
    """Sending a customer's car home unfinished must always cost more than finishing it late today."""
    if ctype == "internal":
        return value // 10
    return lateness_cost(300, ctype) + 2000 + value


@dataclass
class ProblemOp:
    id: str
    job: str
    skill: str
    base: int
    equipment: set
    needs_bay: bool
    tools: list
    preds: list               # waiting predecessor op ids
    earliest: int
    fixed_bay: Optional[str] = None
    preferred_tech: Optional[str] = None
    pin: Optional[dict] = None
    freeze: Optional[dict] = None  # old assignment to keep (starts very soon)
    pausable: bool = False


@dataclass
class Problem:
    now: int
    horizon: int
    bays: list           # [{"id","equipment","kind"}]
    techs: list          # [{"id","skills","blocks":[(s,e)],"factor":{skill:f}}]
    tools: dict          # tool -> count
    ops: list            # [ProblemOp]
    running: list        # [{"id","job","bay","tech","start","end","tools"}]
    jobs: dict           # job -> {"promised","type","sla","emergency","arrival","value","known_end"}
    old_plan: dict = field(default_factory=dict)  # op -> {"bay","tech","start","end"}
    time_limit: float = 1.0
    mode: str = "lexi"          # "lexi" = 3-level priorities; "flat" = old flat scoring (for comparison)
    weights: dict = field(default_factory=lambda: dict(TYPE_WEIGHT))  # customer weights (tuned by Agent 9)
    stability: float = 1.0      # multiplier on change costs (tuned by Agent 9)
    efficiency: dict = field(default_factory=lambda: dict(EFFICIENCY))  # tuned by Optuna (tune.py)
    buffer_window: Optional[tuple] = None  # elastic buffer: hours with high walk-in risk (start, end)
    # True: same inputs give the same plan (one search). False: parallel searches, results vary a little.
    repeatable: bool = False
    starved: bool = False  # fault injection: no warm start, no retry, 5 ms


def duration_for(op: ProblemOp, tech: dict) -> int:
    return max(5, int(round(op.base * tech["factor"].get(op.skill, 1.0))))


def eligible_bays(op: ProblemOp, bays: list) -> list[str]:
    if not op.needs_bay:
        return []
    out = []
    for b in bays:
        if op.fixed_bay and b["id"] != op.fixed_bay:
            continue
        if not set(op.equipment) <= set(b["equipment"]):
            continue
        if b["kind"] == "wash" and "wash" not in op.equipment:
            continue
        out.append(b["id"])
    return out


def eligible_techs(op: ProblemOp, techs: list) -> list[dict]:
    return [t for t in techs if op.skill in t["skills"]]


def _hint_lateness(P: Problem, plan: dict) -> int:
    """Lateness cost + unplanned penalty of a candidate warm-start plan (customer cars only)."""
    ends: dict = {}
    missing: set = set()
    for o in P.ops:
        end = plan.get(o.id, {}).get("end") if o.id in plan else None
        if end is None:
            missing.add(o.job)
            ends.setdefault(o.job, 0)
        else:
            ends[o.job] = max(ends.get(o.job, 0), end)
    cost = 0
    for jid, e in ends.items():
        j = P.jobs[jid]
        if j["type"] == "internal" or j.get("promised") is None:
            continue
        if jid in missing:
            cost += 100_000
        else:
            cost += lateness_cost(max(e, j.get("known_end", 0)) - j["promised"], j["type"])
    return cost


def _priority_score(P: Problem, plan: dict) -> tuple[int, int]:
    """Levels 1 and 2 of the objective for a finished plan, computed exactly as the model scores them
    (emergency waits; postponements, tiered lateness with the live customer weights, safety margin, SLA),
    so the optimizer's plan and the rule plan can be compared fairly."""
    ids = {o.id for o in P.ops}
    level1 = 0
    for jid, j in P.jobs.items():
        if j.get("emergency"):
            for o in P.ops:
                if o.job == jid and not any(p in ids for p in o.preds):
                    level1 += max(0, plan[o.id]["start"] - j["arrival"]) if o.id in plan else 10_000
    level2 = 0
    for jid, j in P.jobs.items():
        ops = [o for o in P.ops if o.job == jid]
        if not ops:
            continue
        if not all(o.id in plan for o in ops):
            level2 += postpone_cost(j["type"], j["value"])
        if j.get("promised") is None or j["type"] == "internal":
            continue
        end = max([j.get("known_end", 0)] + [plan[o.id]["end"] for o in ops if o.id in plan])
        late = max(0, end - j["promised"])
        a, b, c = min(late, 10), min(max(late - 10, 0), 20), max(late - 30, 0)
        w = P.weights.get(j["type"], 1)
        level2 += int(round(w * 10)) * a + int(round(w * 30)) * b + int(round(w * 80)) * c
        buf = max(30, j.get("margin", 0)) if j["type"] in ("waiter", "fleet") else 15
        level2 += int(round(2 * max(w, 1))) * min(buf, max(0, end + buf - j["promised"] - late))
        if j.get("sla") and late > 0:
            level2 += j["sla"]
    return level1, level2


def solve(problem: Problem, use_freeze: bool = True) -> dict:
    t0 = time.time()
    if problem.starved:
        res = _solve(problem, use_freeze)
        res["seconds"] = round(time.time() - t0, 2)
        return res
    # warm start: a fast earliest-due-date plan gives CP-SAT a good first solution
    from .baselines import greedy
    hint = greedy(problem, "edd", keep_frozen=use_freeze)["plan"]
    if problem.buffer_window and problem.now < problem.buffer_window[1]:
        # try a hint that puts pausable filler in the walk-in window; keep it only if no customer gets later
        alt = greedy(problem, "edd", filler_due=problem.buffer_window[0] + 30, keep_frozen=use_freeze)["plan"]
        if _hint_lateness(problem, alt) <= _hint_lateness(problem, hint):
            hint = alt
    res = _solve(problem, use_freeze, hint)
    if res["status"] in ("INFEASIBLE", "MODEL_INVALID", "UNKNOWN") and use_freeze:
        res = _solve(problem, False, hint)
        res["note"] = "freeze window relaxed"
    if problem.mode == "lexi" and res["plan"] and hint:
        # Guarantee: never worse than the quick rule plan we already have. On big days the search can run out of
        # budget before it even matches its own starting point; then the rule plan is used instead.
        if _priority_score(problem, hint) < _priority_score(problem, res["plan"]):
            res = {"status": "FEASIBLE", "plan": hint, "levels": res.get("levels", {}),
                   "postponed": [o.id for o in problem.ops if o.id not in hint], "kept_rule_plan": True,
                   "note": "earliest-due-date plan kept: it scored better on emergencies or promises"}
    res["seconds"] = round(time.time() - t0, 2)
    return res


def _extract(solver, V: dict) -> tuple[dict, list]:
    plan, postponed = {}, []
    for oid, v in V.items():
        if not solver.Value(v["p"]):
            postponed.append(oid)
            continue
        tech = next(t for t, yv in v["y"].items() if solver.Value(yv))
        bay = next((b for b, xv in v["x"].items() if solver.Value(xv)), None)
        plan[oid] = {"bay": bay, "tech": tech, "start": solver.Value(v["s"]), "end": solver.Value(v["e"])}
    return plan, postponed


def _solve(P: Problem, use_freeze: bool, hint: Optional[dict] = None) -> dict:
    m = cp_model.CpModel()
    H = P.horizon
    BIG = H + 600
    bay_iv = {b["id"]: [] for b in P.bays}
    tech_iv = {t["id"]: [] for t in P.techs}
    tool_iv = {k: [] for k in P.tools}
    car_iv = {}
    tech_by_id = {t["id"]: t for t in P.techs}

    # ---- fixed blocks: running work, lunch, absences, shift edges
    for r in P.running:
        iv = m.NewIntervalVar(r["start"], r["end"] - r["start"], r["end"], f"run_{r['id']}")
        if r.get("bay"):
            bay_iv.setdefault(r["bay"], []).append(iv)
        tech_iv.setdefault(r["tech"], []).append(iv)
        for tl in r.get("tools", []):
            tool_iv.setdefault(tl, []).append(iv)
        car_iv.setdefault(r["job"], []).append(iv)
    for t in P.techs:
        for (s, e) in t["blocks"]:
            s, e = max(0, int(s)), min(BIG, int(e))
            if e > s:
                tech_iv[t["id"]].append(m.NewIntervalVar(s, e - s, e, f"blk_{t['id']}_{s}"))

    V = {}
    for op in P.ops:
        techs = eligible_techs(op, P.techs)
        bays = eligible_bays(op, P.bays)
        pres = m.NewBoolVar(f"p_{op.id}")
        durs = {t["id"]: duration_for(op, t) for t in techs}
        impossible = (not techs) or (op.needs_bay and not bays) or (
            op.earliest + (min(durs.values()) if durs else 9999) > H)
        if impossible:
            m.Add(pres == 0)
        s = m.NewIntVar(min(op.earliest, H), BIG, f"s_{op.id}")
        maxd = max(durs.values()) if durs else 0
        d = m.NewIntVar(0, maxd, f"d_{op.id}")
        e = m.NewIntVar(min(op.earliest, H), BIG + maxd, f"e_{op.id}")
        m.Add(e == s + d)
        m.Add(e <= H).OnlyEnforceIf(pres)

        y = {tid: m.NewBoolVar(f"y_{op.id}_{tid}") for tid in durs}
        m.Add(sum(y.values()) == 1).OnlyEnforceIf(pres)
        m.Add(sum(y.values()) == 0).OnlyEnforceIf(pres.Not())
        m.Add(d == sum(durs[t] * y[t] for t in y))
        for tid, yv in y.items():
            tech_iv[tid].append(m.NewOptionalFixedSizeIntervalVar(s, durs[tid], yv, f"ti_{op.id}_{tid}"))

        x = {}
        if op.needs_bay:
            x = {b: m.NewBoolVar(f"x_{op.id}_{b}") for b in bays}
            m.Add(sum(x.values()) == 1).OnlyEnforceIf(pres)
            m.Add(sum(x.values()) == 0).OnlyEnforceIf(pres.Not())
            for b, xv in x.items():
                bay_iv[b].append(m.NewOptionalIntervalVar(s, d, e, xv, f"bi_{op.id}_{b}"))

        gen = m.NewOptionalIntervalVar(s, d, e, pres, f"gi_{op.id}")
        car_iv.setdefault(op.job, []).append(gen)
        for tl in op.tools:
            tool_iv.setdefault(tl, []).append(gen)

        # manager pin
        if op.pin:
            pin = op.pin
            m.Add(pres == 1)
            if pin.get("start") is not None:
                m.Add(s == int(pin["start"]))
            if pin.get("tech") in y:
                m.Add(y[pin["tech"]] == 1)
            if pin.get("bay") in x:
                m.Add(x[pin["bay"]] == 1)
        # freeze window: jobs about to start keep their slot
        elif use_freeze and op.freeze:
            fz = op.freeze
            if fz.get("tech") in y and (not op.needs_bay or fz.get("bay") in x) and fz["start"] >= op.earliest:
                m.Add(pres == 1)
                m.Add(s == fz["start"])
                m.Add(y[fz["tech"]] == 1)
                if op.needs_bay:
                    m.Add(x[fz["bay"]] == 1)

        V[op.id] = dict(op=op, p=pres, s=s, e=e, d=d, x=x, y=y, durs=durs)

    # ---- warm-start hints: previous plan first, otherwise the fast greedy plan
    hint = hint or {}
    for oid, v in V.items():
        h = P.old_plan.get(oid) or hint.get(oid)
        if not h:
            continue
        m.AddHint(v["p"], 1)
        m.AddHint(v["s"], int(h["start"]))
        for tid, yv in v["y"].items():
            m.AddHint(yv, 1 if tid == h.get("tech") else 0)
        for b, xv in v["x"].items():
            m.AddHint(xv, 1 if b == h.get("bay") else 0)

    # ---- precedence: operation order inside a car
    for oid, v in V.items():
        for pid in v["op"].preds:
            if pid in V:
                m.Add(v["s"] >= V[pid]["e"]).OnlyEnforceIf([v["p"], V[pid]["p"]])
                m.AddImplication(v["p"], V[pid]["p"])  # no successor without its predecessor

    # ---- no double booking
    for ivs in bay_iv.values():
        if len(ivs) > 1:
            m.AddNoOverlap(ivs)
    for ivs in tech_iv.values():
        if len(ivs) > 1:
            m.AddNoOverlap(ivs)
    for ivs in car_iv.values():
        if len(ivs) > 1:
            m.AddNoOverlap(ivs)
    for tl, ivs in tool_iv.items():
        cap = P.tools.get(tl, 1)
        if ivs:
            m.AddCumulative(ivs, [1] * len(ivs), cap)

    # ---- Level 1: emergencies start fast
    l1_terms = []
    for jid, j in P.jobs.items():
        if not j.get("emergency"):
            continue
        firsts = [v for v in V.values() if v["op"].job == jid and not any(p in V for p in v["op"].preds)]
        for v in firsts:
            wait = m.NewIntVar(0, BIG, f"ew_{v['op'].id}")
            m.Add(wait >= v["s"] - j["arrival"]).OnlyEnforceIf(v["p"])
            l1_terms.append(wait)
            l1_terms.append(10000 * (1 - v["p"]))

    # ---- Level 2: keep promises
    l2_terms = []
    late_vars = {}
    for jid, j in P.jobs.items():
        jops = [v for v in V.values() if v["op"].job == jid]
        if not jops:
            continue
        done_today = m.NewBoolVar(f"dt_{jid}")
        for v in jops:
            m.AddImplication(done_today, v["p"])
        if j["type"] != "internal":
            l2_terms.append(postpone_cost(j["type"], j["value"]) * (1 - done_today))
        else:
            l2_terms.append(postpone_cost("internal", j["value"]) * (1 - done_today))
        if j.get("promised") is None or j["type"] == "internal":
            continue
        end_j = m.NewIntVar(0, BIG + 600, f"E_{jid}")
        m.Add(end_j >= j.get("known_end", 0))
        for v in jops:
            m.Add(end_j >= v["e"]).OnlyEnforceIf(v["p"])
        w = P.weights.get(j["type"], 1)
        a = m.NewIntVar(0, 10, f"la_{jid}")
        b = m.NewIntVar(0, 20, f"lb_{jid}")
        c = m.NewIntVar(0, BIG, f"lc_{jid}")
        m.Add(a + b + c >= end_j - j["promised"])
        if P.mode == "flat":
            l2_terms += [30 * a, 30 * b, 30 * c]   # old: every late minute costs the same, every customer the same
        else:
            l2_terms += [int(round(w * 10)) * a, int(round(w * 30)) * b, int(round(w * 80)) * c]
        if P.mode != "flat":
            # risk-aware: keep a safety margin before the promised time (real jobs often run long)
            # waiting and fleet customers are the risky promises: keep at least the P80 − P50 spread of their work
            buf = max(30, j.get("margin", 0)) if j["type"] in ("waiter", "fleet") else 15
            short = m.NewIntVar(0, buf, f"mg_{jid}")
            # soft: lateness itself (a+b+c) can absorb the rest, so being late is never forbidden
            m.Add(short + a + b + c >= end_j + buf - j["promised"])
            l2_terms.append(int(round(2 * max(w, 1))) * short)
        if j.get("sla"):
            is_late = m.NewBoolVar(f"sl_{jid}")
            m.Add(end_j <= j["promised"]).OnlyEnforceIf(is_late.Not())
            l2_terms.append(j["sla"] * is_late)
        late_vars[jid] = end_j

    # ---- Level 3: elastic buffer (its own level: can never cost a customer anything)
    # ---- Level 4: efficiency + stability
    l3_terms = []
    buffer_terms = []
    loads = {}
    for oid, v in V.items():
        op = v["op"]
        l3_terms.append(int(P.efficiency.get("finish", 1)) * v["e"])  # finish early, keep bays busy
        if op.pausable and P.buffer_window and P.now < P.buffer_window[1]:
            # elastic buffer: keep pausable filler work running during the high walk-in hours
            dist = m.NewIntVar(0, BIG, f"bw_{oid}")
            m.Add(dist >= P.buffer_window[0] - v["s"])
            m.Add(dist >= v["s"] - P.buffer_window[0])
            buffer_terms.append(dist)
        if op.preferred_tech and op.preferred_tech in v["y"]:
            l3_terms.append(15 * (1 - v["y"][op.preferred_tech]))
        old = P.old_plan.get(oid)
        if old:
            soon = old["start"] - P.now <= 60
            k = P.stability
            if old.get("tech") in v["y"]:
                l3_terms.append(int(round((50 if soon else 20) * k)) * (1 - v["y"][old["tech"]]))
            if old.get("bay") in v["x"]:
                l3_terms.append(int(round((50 if soon else 20) * k)) * (1 - v["x"][old["bay"]]))
            sh = m.NewIntVar(0, BIG, f"sh_{oid}")
            m.AddAbsEquality(sh, v["s"] - old["start"])
            l3_terms.append(max(1, int(round((3 if soon else 1) * k))) * sh)
        for tid, yv in v["y"].items():
            loads.setdefault(tid, []).append(v["durs"][tid] * yv)
    worker_loads = []
    for tid, terms in loads.items():
        if set(tech_by_id[tid]["skills"]) == {"wash"}:  # valets: not part of the technicians' workload balance
            continue
        lv = m.NewIntVar(0, 10 * BIG, f"load_{tid}")
        # the whole day counts: whoever worked hardest this morning gets less of what's left
        m.Add(lv == int(tech_by_id[tid].get("worked", 0)) + sum(terms))
        worker_loads.append(lv)
    if len(worker_loads) > 1:
        mx = m.NewIntVar(0, 10 * BIG, "load_max")
        mn = m.NewIntVar(0, 10 * BIG, "load_min")
        m.AddMaxEquality(mx, worker_loads)
        m.AddMinEquality(mn, worker_loads)
        l3_terms.append(int(P.efficiency.get("balance", 2)) * (mx - mn))

    solver = cp_model.CpSolver()
    if P.repeatable:
        # parallel workers race each other, so only a single worker gives the same answer every time
        solver.parameters.num_workers = 1
        solver.parameters.cp_model_probing_level = 0
        solver.parameters.symmetry_level = 0
        # wall-clock safety net only; the work budget is what normally stops the search
        solver.parameters.max_time_in_seconds = max(2.0, 8 * P.time_limit)
    else:
        solver.parameters.num_workers = 8
    levels, status_name = {}, "OPTIMAL"
    solution = None
    t_start = time.time()
    exprs = [("emergency", l1_terms), ("promises", l2_terms), ("buffer", buffer_terms), ("efficiency", l3_terms)]
    if P.mode == "flat":  # old flat scoring: everything mixed into one number
        exprs = [("flat", l1_terms + l2_terms + l3_terms + [12 * t for t in buffer_terms])]
    active = [n for n, t in exprs if t]
    for name, terms in exprs:
        if not terms:
            levels[name] = 0
            continue
        expr = sum(terms)
        m.Minimize(expr)
        if P.starved:
            solver.parameters.max_time_in_seconds = STARVED_TIME_LIMIT
        elif P.repeatable:
            solver.parameters.max_deterministic_time = WORK_BUDGET[name] * P.time_limit / STANDARD_TIME_LIMIT
        else:
            # time budget shared between the remaining levels: keeping promises gets most of it
            share = {"emergency": 0.2, "promises": 0.5, "buffer": 0.15, "efficiency": 0.25, "flat": 1.0}
            left = max(0.05, P.time_limit - (time.time() - t_start))
            rest = active[active.index(name):]
            tot = sum(share[n] for n in rest)
            solver.parameters.max_time_in_seconds = left * share[name] / tot if len(rest) > 1 else left
        st = solver.Solve(m)
        if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            if solution is None:
                return {"status": solver.StatusName(st), "plan": {}, "postponed": [], "levels": levels}
            status_name = "FEASIBLE"
            break  # a later level ran out of budget: keep the plan from the levels already solved
        if st == cp_model.FEASIBLE:
            status_name = "FEASIBLE"
        val = int(round(solver.ObjectiveValue()))
        levels[name] = val
        solution = _extract(solver, V)
        m.Add(expr <= val)
        # warm start the next level from this solution
        m.ClearHints()
        for v in V.values():
            m.AddHint(v["p"], solver.Value(v["p"]))
            m.AddHint(v["s"], solver.Value(v["s"]))
            for yv in v["y"].values():
                m.AddHint(yv, solver.Value(yv))
            for xv in v["x"].values():
                m.AddHint(xv, solver.Value(xv))

    plan, postponed = solution or _extract(solver, V)
    return {"status": status_name, "plan": plan, "postponed": postponed, "levels": levels}
