"""The optimizer's guarantees: never worse than the rule plan, frozen jobs stay put, the whole day is balanced."""
import copy

from torque import optimizer as opt
from torque.baselines import greedy
from torque.engine import Engine
from torque.stress import scale_scenario


def problems():
    """Real planning problems: the demo day after disruptions, and a bigger day."""
    seen = []
    real = opt.solve

    def spy(p, *a, **k):
        seen.append(copy.deepcopy(p))
        return real(p, *a, **k)

    opt.solve = spy
    try:
        e = Engine(repeatable=True)
        e.advance(40)
        e.handle({"type": "part_delay", "customer": "Ravi", "part": "water pump"})
        e.approve_pending()
        e.advance(60)
        e.handle({"type": "walk_in", "description": "brakes failed", "customer": "X", "car": "Punch"})
        Engine(scenario=scale_scenario(40, 1), repeatable=True)
    finally:
        opt.solve = real
    return seen


PROBLEMS = problems()


def test_score_matches_the_model():
    """The guard's score is the model's own levels 1-2, so it can't prefer a plan the model rates worse."""
    for p in PROBLEMS[:4]:
        res = opt._solve(p, True, greedy(p, "edd")["plan"])
        if res["plan"] and "promises" in res["levels"]:
            level1, level2 = opt._priority_score(p, res["plan"])
            assert level2 <= res["levels"]["promises"]
            assert level1 <= res["levels"].get("emergency", 0) or level1 == 0


def test_never_worse_than_the_rule_plan():
    for p in PROBLEMS:
        res = opt.solve(p)
        rule = greedy(p, "edd", keep_frozen=True)["plan"]
        assert opt._priority_score(p, res["plan"]) <= opt._priority_score(p, rule)


def test_rule_plan_keeps_frozen_jobs():
    e = Engine(repeatable=True)
    frozen = []
    while not frozen and e.now < 300:  # find a moment when some job is about to start
        e.advance(5)
        p = e.build_problem()
        frozen = [o for o in p.ops if o.freeze]
    assert frozen, "the demo day should have work starting within 15 minutes"
    plan = greedy(p, "edd", keep_frozen=True)["plan"]
    for o in frozen:
        assert {k: plan[o.id][k] for k in ("start", "tech")} == {k: o.freeze[k] for k in ("start", "tech")}


def test_workload_counts_work_already_done():
    e = Engine(repeatable=True)
    e.advance(120)
    techs = {t["id"]: t for t in e.build_problem().techs}
    done = {o.actual_tech for o in e.ops.values() if o.status in ("done", "running")}
    assert done and all(techs[t]["worked"] > 0 for t in done)


def test_benchmark_baseline_is_unchanged():
    """The manual earliest-due-date rule in the benchmark must not get the optimizer's freeze rule."""
    e = Engine(repeatable=True)
    frozen = []
    while not frozen and e.now < 300:
        e.advance(5)
        p = e.build_problem()
        frozen = [o for o in p.ops if o.freeze]
    for o in p.ops:
        o.freeze = None
    plain = greedy(p, "edd")["plan"]
    for o in frozen:
        o.freeze = {"start": 999}  # an impossible frozen slot must be ignored by the baseline
    assert greedy(p, "edd")["plan"] == plain
