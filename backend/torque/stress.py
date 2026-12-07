"""
Stress test: how planning time and quality hold up on bigger workshop days.

    cd backend
    PYTHONPATH=. python -m torque.stress --sizes 8 20 40 80 --runs 5

scale_scenario(n_cars, seed) builds a realistic bigger day: bays, technicians, valets, tools and parts grow with the
number of cars; jobs use the same templates and the same mix of waiting, drop-off, fleet and internal cars.
For each size we measure the first full plan, re-plans after a random disruption, the solver status, and the
plan's lateness cost against the greedy earliest-due-date rule on the same day. Two settings are compared:
  standard  the live setting (0.35 s budget for every plan)
  adaptive  a 2 s budget for the first morning plan, 0.35 s for re-plans (warm start + 15-min freeze as always)
Results go to backend/stress_results.json.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import random
import statistics
import time
from pathlib import Path

from .engine import Engine
from .scenario import build_scenario, make_ops

BACKEND = Path(__file__).resolve().parents[1]
BASE_CARS = 8


def scale_scenario(n_cars: int, seed: int = 0):
    """A bigger (or equal) version of the demo day with n_cars cars."""
    bays, techs, tools, parts, branches, jobs, ops, tomorrow = build_scenario()
    k = max(1, math.ceil(n_cars / BASE_CARS))
    if n_cars == BASE_CARS:
        return bays, techs, tools, parts, branches, jobs, ops, tomorrow
    rng = random.Random(seed)
    new_bays, new_techs = {}, {}
    for i in range(k):
        for b in bays.values():
            c = copy.deepcopy(b)
            c.id, c.name = f"{b.id}-{i + 1}", f"{b.name} ({i + 1})"
            new_bays[c.id] = c
        for t in techs.values():
            c = copy.deepcopy(t)
            c.id, c.name = f"{t.id}{i + 1}", f"{t.name} {i + 1}"
            new_techs[c.id] = c
    for t in tools.values():
        t.count *= k
    for p in parts.values():
        p.stock *= k
    templates = list(jobs.values())
    steps = {j.id: [ops[o].name for o in j.ops] for j in templates}
    names = {"Diagnosis": "diagnosis", "General service": "general_service", "Brake pads": "brake_pads",
             "Water pump replacement": "water_pump", "Head gasket": "gasket", "AC repair": "ac_repair",
             "Wheel alignment": "alignment", "Tyre replacement": "tyres", "Battery replacement": "battery",
             "Road test": "road_test", "Wash": "wash", "Used-car preparation": "used_car_prep",
             "Inspection": "inspection"}
    new_jobs, new_ops = {}, {}
    for n in range(n_cars):
        base = templates[n % len(templates)] if n < len(templates) else rng.choice(templates)
        j = copy.deepcopy(base)
        j.id = f"S{n + 1}"
        j.customer = f"{base.customer.split()[0]} {n + 1}"
        shift = 0 if n < len(templates) else rng.choice([0, 0, 15, 30, 45, 60])
        j.arrival = base.arrival + shift
        if j.promised is not None:
            j.promised = min(540, base.promised + shift)
        o = make_ops(j.id, [names[s] for s in steps[base.id]], ready=j.arrival)
        for x in o:
            x.pausable = base.customer_type == "internal" and x.name == "Used-car preparation"
            new_ops[x.id] = x
        j.ops = [x.id for x in o]
        new_jobs[j.id] = j
    return new_bays, new_techs, tools, parts, branches, new_jobs, new_ops, tomorrow


def day_cost(e: Engine) -> int:
    return e.metrics()["day_cost"]


def sent_home(e: Engine) -> int:
    """Customer cars the plan leaves unfinished today."""
    proj = e.projected_finish(e.plan)
    return sum(1 for j in e.active_jobs() if j.customer_type != "internal" and proj.get(j.id) is None)


def run_once(n_cars: int, seed: int, first_limit: float, replan_limit: float) -> dict:
    e = Engine(scenario=scale_scenario(n_cars, seed), sim=True, seed=seed, time_limit=first_limit, repeatable=True)
    first = e.solve_times[0]  # the morning plan's solve (not model training at startup)
    first_status = "fallback" if any("Fallback plan" in l["text"] for l in e.log) else (
        "all today" if len(e.plan) == sum(1 for o in e.ops.values() if o.status == "waiting") else "some tomorrow")
    plan_cost, plan_home, plan_profit = day_cost(e), sent_home(e), e.metrics()["profit"]
    kept_rule = any("never worse than the rule" in l["text"] for l in e.log)
    edd = Engine(scenario=scale_scenario(n_cars, seed), sim=True, seed=seed, policy="edd")
    edd_cost, edd_home, edd_profit = day_cost(edd), sent_home(edd), edd.metrics()["profit"]

    e.time_limit = replan_limit
    e.advance(60)
    rng = random.Random(seed)
    busy = sorted({o.actual_tech for o in e.ops.values() if o.status == "running"} - {None})
    tech = rng.choice(busy or sorted(e.techs))
    times = []  # wall-clock from the disruption to the new plan (or live quote), as the manager waits for it
    for event in ({"type": "tech_away", "tech": e.techs[tech].name, "minutes": 30},
                  {"type": "walk_in", "description": "brakes failed", "customer": "Stress", "car": "Car"}):
        t0 = time.perf_counter()
        e.handle(event)
        times.append(time.perf_counter() - t0)
    statuses = ["fallback" if "Fallback plan" in l["text"] else None for l in e.log]
    return {"cars": n_cars, "ops": len(e.ops), "techs": len(e.techs), "bays": len(e.bays), "seed": seed,
            "first_plan_s": round(first, 3), "first_status": first_status,
            "replan_s": [round(x, 3) for x in times], "fallbacks": sum(1 for s in statuses if s),
            "plan_cost": plan_cost, "edd_cost": edd_cost, "plan_sent_home": plan_home, "edd_sent_home": edd_home,
            "plan_profit": plan_profit, "edd_profit": edd_profit, "kept_rule_plan": kept_rule}


def summarise(rows: list[dict]) -> dict:
    out = {}
    for n in sorted({r["cars"] for r in rows}):
        rs = [r for r in rows if r["cars"] == n]
        rep = sorted(x for r in rs for x in r["replan_s"])
        p95 = rep[min(len(rep) - 1, math.ceil(0.95 * len(rep)) - 1)] if rep else None
        out[str(n)] = {"ops": rs[0]["ops"], "techs": rs[0]["techs"], "bays": rs[0]["bays"],
                       "first_plan_s_median": round(statistics.median(r["first_plan_s"] for r in rs), 3),
                       "replan_s_median": round(statistics.median(rep), 3) if rep else None, "replan_s_p95": p95,
                       "all_planned_today": sum(r["first_status"] == "all today" for r in rs), "runs": len(rs),
                       "fallback_plans": sum(r["fallbacks"] for r in rs),
                       "lateness_cost": round(statistics.mean(r["plan_cost"] for r in rs)),
                       "edd_lateness_cost": round(statistics.mean(r["edd_cost"] for r in rs)),
                       "cars_unfinished": round(statistics.mean(r["plan_sent_home"] for r in rs), 1),
                       "edd_cars_unfinished": round(statistics.mean(r["edd_sent_home"] for r in rs), 1),
                       "profit": round(statistics.mean(r["plan_profit"] for r in rs)),
                       "edd_profit": round(statistics.mean(r["edd_profit"] for r in rs)),
                       "rule_plan_kept": sum(r["kept_rule_plan"] for r in rs)}
    return out


def main():
    ap = argparse.ArgumentParser(description="Stress test the planner on bigger days")
    ap.add_argument("--sizes", type=int, nargs="+", default=[8, 20, 40, 80])
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--out", default=str(BACKEND / "stress_results.json"))
    a = ap.parse_args()
    result = {"note": "Simulated days on one laptop; repeatable planning; times are wall-clock seconds."}
    for mode, first_limit in (("standard", 0.35), ("adaptive", 2.0)):
        rows = []
        for n in a.sizes:
            for seed in range(1, a.runs + 1):
                rows.append(run_once(n, seed, first_limit, 0.35))
                print(f"{mode} {n} cars, run {seed}: first {rows[-1]['first_plan_s']} s "
                      f"({rows[-1]['first_status']}), re-plans {rows[-1]['replan_s']}", flush=True)
        result[mode] = {"summary": summarise(rows), "rows": rows}
    Path(a.out).write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps({m: result[m]["summary"] for m in ("standard", "adaptive")}, indent=1))


if __name__ == "__main__":
    main()
