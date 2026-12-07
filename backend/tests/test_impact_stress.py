"""Impact in rupees and bigger-day scenarios."""
from torque.impact import impact, markdown
from torque.stress import scale_scenario
from torque.engine import Engine

from .test_core import check_rules


def test_impact_is_paired_and_annualised():
    rows = []
    for seed in range(1, 7):
        rows.append({"policy": "torque", "seed": seed, "day_cost": 100, "profit": 1000 + seed, "cars_done": 8,
                     "waiters_on_time_pct": 80})
        rows.append({"policy": "edd", "seed": seed, "day_cost": 150, "profit": 900, "cars_done": 7.5,
                     "waiters_on_time_pct": 85})
    r = impact({"rows": rows}, working_days=300, workshops=(1, 10))
    edd = r["vs"]["edd"]
    assert edd["day_cost"]["per_day"] == 50 and edd["profit"]["per_day"] == 103.5
    assert edd["profit"]["ci95"][0] <= 103.5 <= edd["profit"]["ci95"][1]
    assert edd["waiters_on_time_pct"]["per_day"] == -5
    assert edd["per_year"]["10"]["profit"] == round(103.5 * 300 * 10)
    assert "not measured at a real workshop" in r["label"] and "lakh" in markdown(r)


def test_bigger_day_has_more_of_everything_and_valid_plans():
    bays, techs, tools, parts, branches, jobs, ops, tomorrow = scale_scenario(20, seed=1)
    assert len(jobs) == 20 and len(techs) == 15 and len(bays) == 15
    assert sum(t.skills == {"wash"} for t in techs.values()) == 3
    assert {j.customer_type for j in jobs.values()} == {"waiter", "dropoff", "fleet", "internal"}
    e = Engine(scenario=scale_scenario(20, seed=1), sim=True, repeatable=True)
    assert e.plan
    check_rules(e)
    assert scale_scenario(8)[5].keys() == Engine().jobs.keys()  # 8 cars is the normal demo day
