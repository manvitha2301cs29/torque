"""
Simulator + benchmark.

Each simulated day starts from the demo workshop and adds random, seeded disruptions:
no-shows (drawn from each booking's predicted risk), a parts delay, walk-ins (Poisson per hour),
technicians stepping away, extra work found, and real job times that differ from the plan.
The same seed gives every method exactly the same day.

Methods compared:
  torque : Torque (CP-SAT, 3-level priorities, all agents)
  flat   : Torque with the old flat scoring (every late minute and every customer the same)
  fcfs   : manual rule, first come first served
  edd    : manual rule, earliest due date first

    python -m torque.simulate --days 20
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import time

import numpy as np

from .engine import Engine

WALKIN_TEXTS = [
    ("brakes failed, car not stopping properly", 0.30),
    ("car won't start, battery dead", 0.25),
    ("front tyre puncture", 0.20),
    ("AC not cooling at all", 0.15),
    ("strange knocking noise from the engine", 0.10),
]


def make_true_speed(rng: random.Random, engine: Engine) -> dict:
    """Real working speeds differ from what the system believes (Agent 3 must learn them)."""
    out = {}
    for t in engine.techs.values():
        drift = rng.gauss(1.06, 0.07)
        for skill in sorted(t.skills):  # set order changes between runs
            out[(t.id, skill)] = max(0.6, t.factor(skill) * drift * rng.uniform(0.95, 1.05))
    return out


def run_day(seed: int, policy: str = "torque", config: dict | None = None, time_limit: float = 0.3,
            verbose: bool = False, extra_techs: list | None = None, repeatable: bool | None = None) -> dict:
    rng = random.Random(seed)
    nrng = np.random.default_rng(seed)
    probe = Engine.__new__(Engine)  # cheap: only to read the scenario's technicians for true speeds
    from .scenario import build_scenario
    _, techs, *_ = build_scenario()
    probe.techs = techs
    true_speed = make_true_speed(rng, probe)
    e = Engine(policy=policy, sim=True, seed=seed, time_limit=time_limit, config=config, true_speed=true_speed,
               extra_techs=extra_techs, repeatable=repeatable)

    events: list[tuple[int, int, dict]] = []
    order = 0

    def add(t, ev):
        nonlocal order
        order += 1
        events.append((max(0, int(t)), order, ev))

    # no-shows drawn from each booking's predicted risk
    for j in e.jobs.values():
        if j.booking and rng.random() < j.no_show_risk:
            add(max(0, j.arrival - 1), {"type": "no_show", "job": j.id})
    # one parts delay
    if rng.random() < 0.8:
        cands = [o for o in e.ops.values() if o.parts and e.jobs[o.job_id].customer_type != "internal"]
        if cands:
            o = rng.choice(cands)
            add(rng.randint(15, 200), {"type": "part_delay", "op": o.id})
    # walk-ins: Poisson per hour
    for h, lam in e.triage.rate.items():
        for _ in range(int(nrng.poisson(lam * 0.8))):
            t = (h - 9) * 60 + rng.randint(0, 59)
            if t > 420:
                continue
            r, acc = rng.random(), 0.0
            text = WALKIN_TEXTS[-1][0]
            for txt, p in WALKIN_TEXTS:
                acc += p
                if r <= acc:
                    text = txt
                    break
            add(t, {"type": "walk_in", "description": text, "customer": f"Walk-in {order}", "car": "Walk-in car"})
    # technicians stepping away
    for _ in range(rng.randint(1, 2)):
        tech = rng.choice(["arun", "suresh", "deepa", "rahul"])
        add(rng.randint(60, 380), {"type": "tech_away", "tech": tech, "minutes": rng.randint(20, 50),
                                   "reason": rng.choice(["road test", "parts run", "away"])})
    # extra work found (customer approves 20 min later)
    add(rng.randint(90, 330), {"type": "extra_work_auto"})

    events.sort()
    for t, _, ev in events:
        if t > e.now:
            e.advance(t - e.now)
        if e.now >= 520:
            break
        if ev["type"] == "walk_in":
            q = e.triage.quote(ev["description"], ev["customer"], ev["car"])
            if q.get("ok", True) and q.get("start") is not None:
                e.triage.accept(q["id"])
        elif ev["type"] == "extra_work_auto":
            running = [o for o in e.ops.values() if o.status == "running" and e.jobs[o.job_id].customer_type != "internal"]
            if running:
                o = rng.choice(running)
                r = e.request_extra_work(o.job_id, "Extra repair found", 40, 2000)
                if r.get("ok"):
                    e.advance(20)
                    e.answer_approval(r["approval"], True)
        elif ev["type"] == "part_delay":
            if e.ops[ev["op"]].status in ("waiting", "running"):
                e.handle(ev)
        else:
            e.handle(ev)
    e.advance(600)
    m = e.metrics()
    m["policy"] = policy
    m["seed"] = seed
    m["replans"] = len(e.solve_times)
    m["max_solve_s"] = max(e.solve_times) if e.solve_times else 0
    m["cars_done"] = sum(1 for j in e.jobs.values() if j.status == "done" and j.customer_type != "internal")
    m["walkins"] = sum(1 for j in e.jobs.values() if j.id.startswith("W"))
    m["postponed_customers"] = sum(1 for j in e.jobs.values() if j.status not in ("done", "cancelled")
                                   and j.customer_type != "internal")
    m["late_cars"] = sum(1 for j in e.jobs.values() if j.status == "done" and j.promised is not None
                         and j.customer_type != "internal" and max(e.ops[o].actual_end or 0 for o in j.ops) > j.promised)
    if verbose:
        for l in e.log:
            print(f"{l['time']:>9} {l['agent_name']:<20}| {l['text'][:200]}")
    return m


def benchmark(days: int = 20, policies=("torque", "flat", "fcfs", "edd"), time_limit: float = 0.35,
              start_seed: int = 1) -> dict:
    rows = []
    t0 = time.time()
    for d in range(days):
        seed = start_seed + d
        for p in policies:
            rows.append(run_day(seed, p, time_limit=time_limit))
        print(f"day {d + 1}/{days} done ({time.time() - t0:.0f} s)", flush=True)
    keys = ["day_cost", "profit", "tech_productivity", "bay_utilization", "waiters_on_time_pct", "on_time_pct",
            "worst_lateness", "late_cars", "postponed_customers", "cars_done", "walkins", "max_solve_s"]
    summary = {}
    for p in policies:
        pr = [r for r in rows if r["policy"] == p]
        summary[p] = {k: round(statistics.mean(r[k] for r in pr), 2) for k in keys}
        summary[p]["max_solve_s"] = max(r["max_solve_s"] for r in pr)
    # win rate of Torque vs each baseline on lateness cost (lower is better; ties count as not losing)
    wins = {}
    for p in policies:
        if p == "torque":
            continue
        w = t = 0
        for s in range(start_seed, start_seed + days):
            a = next(r for r in rows if r["seed"] == s and r["policy"] == "torque")["day_cost"]
            b = next(r for r in rows if r["seed"] == s and r["policy"] == p)["day_cost"]
            w += a < b
            t += a == b
        wins[p] = {"better": w, "tie": t, "worse": days - w - t}
    return {"days": days, "summary": summary, "torque_vs": wins, "significance": significance(rows),
            "rows": rows, "seconds": round(time.time() - t0, 1)}


def significance(rows: list[dict]) -> dict:
    """Torque vs each baseline on paired days: Wilcoxon signed-rank p-value and bootstrap 95% CI of the
    mean difference (Torque minus baseline; negative day cost and positive profit favour Torque)."""
    from .stats import paired_comparison
    by = {(r["policy"], r["seed"]): r for r in rows}
    seeds = sorted({r["seed"] for r in rows if r["policy"] == "torque"})
    out = {}
    for p in sorted({r["policy"] for r in rows} - {"torque"}):
        paired = [s for s in seeds if (p, s) in by]
        out[p] = {k: paired_comparison([by["torque", s][k] for s in paired], [by[p, s][k] for s in paired])
                  for k in ("day_cost", "profit")}
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=20)
    ap.add_argument("--out", default="benchmark_results.json")
    ap.add_argument("--start-seed", type=int, default=1, help="first simulated day, to test other sets of days")
    ap.add_argument("--verbose-seed", type=int, default=None)
    a = ap.parse_args()
    if a.verbose_seed is not None:
        print(run_day(a.verbose_seed, verbose=True))
    else:
        res = benchmark(a.days, start_seed=a.start_seed)
        json.dump(res, open(a.out, "w"), indent=1, default=str)
        print(json.dumps(res["summary"], indent=1))
        print(json.dumps(res["torque_vs"], indent=1))
        print(json.dumps(res["significance"], indent=1))
