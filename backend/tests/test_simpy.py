"""The SimPy day driver.

It can't match the old loop exactly, by design: walk-ins come from exponential gaps (a Poisson process) instead of
a count per hour, technicians come back when they said they would, and other work continues while a customer
decides on extra work (the old loop paused everything for those 20 minutes). So the old and new drivers are
compared on what must hold for both, not on equal numbers.
"""
from functools import lru_cache

import simpy

from torque.simulate import STOP, run_day, run_day_legacy

SEEDS = (2, 3)


@lru_cache(maxsize=None)
def day(seed: int, legacy: bool = False) -> dict:
    return (run_day_legacy if legacy else run_day)(seed, repeatable=True)


def test_same_seed_same_day():
    a, b = day(2), run_day(2, repeatable=True)
    drop = lambda m: {k: v for k, v in m.items() if not k.endswith("solve_s")}
    assert drop(a) == drop(b)


def test_events_run_in_time_order_and_stop_on_time():
    for seed in SEEDS:
        m = day(seed)
        times = m["event_times"]
        assert times == sorted(times) and all(t < STOP for t in times)
        assert m["events"].get("tech_back", 0) <= m["events"].get("tech_away", 0)  # none come back after 5:40 pm
        assert m["events"].get("approval", 0) <= m["events"].get("extra_work", 0)


def test_both_drivers_report_the_same_measures():
    for seed in SEEDS:
        new, old = day(seed), day(seed, legacy=True)
        assert set(old) <= set(new)
        for m in (new, old):
            assert m["seed"] == seed and m["policy"] == "torque"
            assert m["cars_done"] + m["postponed_customers"] <= 8 + m["walkins"]
            assert m["day_cost"] >= 0
    assert simpy.__version__
