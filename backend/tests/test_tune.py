"""Optuna tuning (global learning) and the rule that only held-out winners are used."""
import json

from torque import tune
from torque.engine import Engine


def test_small_study_is_reproducible_and_writes_valid_json(tmp_path):
    a = tune.tune(trials=2, days=1, time_limit=0.1)
    b = tune.tune(trials=2, days=1, time_limit=0.1)
    strip = lambda r: {k: v for k, v in r.items() if k != "seconds"}
    assert strip(a) == strip(b)
    assert a["trials"] == 2 and a["train"]["days"] != a["held_out"]["days"]
    assert set(a["config"]) == {"weights", "stability", "efficiency"}
    path = tmp_path / "tuned.json"
    path.write_text(json.dumps(a), encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8"))["held_out"]["default"] > 0


def write(tmp_path, tuned, default):
    path = tmp_path / "tuned.json"
    config = {"weights": {"waiter": 5.0, "dropoff": 1.0, "fleet": 2.0, "internal": 0}, "stability": 1.5,
              "efficiency": {"finish": 2, "balance": 3}}
    path.write_text(json.dumps({"config": config, "train": {"days": [1], "tuned": 1, "default": 2},
                                "held_out": {"days": [2], "tuned": tuned, "default": default}}), encoding="utf-8")
    return path


def test_weights_that_lost_on_held_out_days_are_ignored(tmp_path):
    config, message = tune.load_global_defaults(write(tmp_path, tuned=120.0, default=100.0))
    assert config is None and "skipped" in message


def test_held_out_winners_become_the_engine_defaults(tmp_path):
    config, message = tune.load_global_defaults(write(tmp_path, tuned=90.0, default=100.0))
    assert "loaded" in message
    e = Engine(config=config)
    assert e.weights["waiter"] == 5.0 and e.stability == 1.5 and e.efficiency == {"finish": 2, "balance": 3}
    assert e.build_problem().efficiency == {"finish": 2, "balance": 3}
    assert tune.load_global_defaults(tmp_path / "missing.json")[0] is None
