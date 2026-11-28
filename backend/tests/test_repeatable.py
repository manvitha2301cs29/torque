"""The same inputs must give the same plan, so demos, tests and benchmarks can be trusted."""
import os
import subprocess
import sys
from pathlib import Path

from torque import optimizer as opt
from torque.engine import Engine

from .test_core import check_rules

BACKEND = Path(__file__).resolve().parents[1]


def disrupted_day():
    e = Engine(repeatable=True)
    e.advance(40)
    e.handle({"type": "part_delay", "customer": "Ravi", "part": "water pump"})
    e.approve_pending()
    e.advance(70)
    e.handle({"type": "walk_in", "description": "brakes failed", "customer": "X", "car": "Punch"})
    return e


def test_same_inputs_give_same_plan():
    a, b = disrupted_day(), disrupted_day()
    assert a.plan == b.plan
    assert [q["start"] for q in a.quotes.values()] == [q["start"] for q in b.quotes.values()]


def test_simulated_speeds_do_not_depend_on_the_process():
    code = ("import random, types; from torque.scenario import build_scenario; "
            "from torque.simulate import make_true_speed; "
            "shop = types.SimpleNamespace(techs=build_scenario()[1]); "
            "print(sorted(make_true_speed(random.Random(1), shop).items()))")
    out = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=BACKEND,
                          env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(BACKEND)}).stdout
           for seed in ("1", "2")}
    assert len(out) == 1


def test_job_times_do_not_depend_on_start_order():
    ends = []
    for order in (("C3-1", "C4-1"), ("C4-1", "C3-1")):
        e = Engine(noise=True, seed=5, repeatable=True)
        for oid in order:
            e._start(e.ops[oid], e.plan[oid])
        ends.append({oid: e.run_end[oid] for oid in order})
    assert ends[0] == ends[1]


def test_plan_survives_when_a_later_level_runs_out_of_budget(monkeypatch):
    monkeypatch.setitem(opt.WORK_BUDGET, "efficiency", 0.0)
    e = Engine(repeatable=True)
    assert e.plan and e.metrics()["on_time_pct"] == 100
    assert not any("fallback" in line["text"] for line in e.log)


def test_default_parallel_mode_is_valid():
    e = Engine(repeatable=False)
    check_rules(e)
    # speed and on-time share vary from run to run in this mode, so only the hard rules are asserted
    e.advance(40)
    e.handle({"type": "part_delay", "customer": "Ravi", "part": "water pump"})
    e.approve_pending()
    check_rules(e)
