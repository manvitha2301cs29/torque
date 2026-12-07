"""SciPy statistics: walk-in forecast, job-time quantiles, benchmark significance."""
from torque import simulate
from torque.engine import Engine
from torque.stats import WalkInForecast, job_time_quantiles, paired_comparison


def test_walk_in_chances_are_probabilities_with_an_interval():
    view = Engine().triage.buffer_view()
    assert len(view) == 9
    for h in view:
        assert 0 <= h["p_low"] <= h["p"] <= h["p_high"] <= 1


def test_forecast_starts_at_the_old_rates_and_moves_toward_observed_counts():
    f = WalkInForecast({10: 0.9, 13: 0.4})
    assert abs(f.rate(10) - 0.9) < 1e-9
    width = f.chance_interval(10)[1] - f.chance_interval(10)[0]
    for _ in range(10):
        f.observe_day({10: 3})  # busy mornings; no walk-ins at 1 pm
    assert 0.9 < f.rate(10) < 3 and f.rate(13) < 0.4
    assert f.chance_interval(10)[1] - f.chance_interval(10)[0] < width  # more data, narrower interval


def test_end_of_day_updates_the_forecast_even_without_walk_ins():
    e = Engine()
    before = dict(e.triage.rate)
    e.triage.learn_day({})
    assert all(e.triage.rate[h] < before[h] for h in before)


def test_p80_is_above_p50_and_local_data_takes_over():
    prior = job_time_quantiles([1.2, 1.3], prior_median=1.0)
    assert prior["source"] == "network prior" and prior["p80"] > prior["p50"] == 1.0
    local = job_time_quantiles([1.2, 1.3, 1.25, 1.4, 1.15, 1.3], prior_median=1.0)
    assert local["source"] == "local" and 1.15 < local["p50"] < 1.4 and local["p80"] > local["p50"]


def test_technician_plans_with_today_p50_after_enough_jobs():
    e = Engine()
    for _ in range(5):
        e.feedback["durations"].append({"tech": "arun", "skill": "engine", "base": 100, "actual": 130})
    e.feedback["durations"][-1]["actual"] = 140
    e.technician.observe("arun", "engine")
    assert 1.25 < e.techs["arun"].plan_factor("engine") < 1.4
    est = e.snapshot()["techs"][0]["estimates"]["engine"]
    assert est["source"] == "local" and est["p80"] >= est["p50"]


def test_benchmark_reports_significance():
    rows = []
    for seed in (1, 2, 3, 4):
        for policy, cost in (("torque", 100 + seed), ("edd", 130 + 2 * seed)):
            rows.append({"policy": policy, "seed": seed, "day_cost": cost, "profit": 1000 - cost})
    sig = simulate.significance(rows)["edd"]["day_cost"]
    assert sig["mean_difference"] < 0 and 0 < sig["wilcoxon_p"] <= 1
    assert sig["ci95"][0] <= sig["mean_difference"] <= sig["ci95"][1]
    assert paired_comparison([1, 2], [1, 2])["wilcoxon_p"] == 1.0
