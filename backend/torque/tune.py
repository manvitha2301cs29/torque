"""
Global learning: tune the optimizer's soft weights with Optuna on simulated days.

    cd backend
    PYTHONPATH=. python -m torque.tune --trials 40 --days 8 --out tuned_weights.json

Tuned: customer-type weights, stability, and the two efficiency weights (finish early / even workload).
Never tuned: hard rules and the emergency level. The best weights are checked on held-out days; the server
loads them at startup only if they beat the defaults there, so a lucky fit on training days is never used.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path
from typing import Optional

from . import optimizer as opt

BACKEND = Path(__file__).resolve().parents[1]
DEFAULT_FILE = BACKEND / "tuned_weights.json"
TRAIN_SEED, HELD_OUT_SEED = 1000, 2000


def default_config() -> dict:
    return {"weights": dict(opt.TYPE_WEIGHT), "stability": 1.0, "efficiency": dict(opt.EFFICIENCY)}


def mean_cost(config: dict, seeds: list[int], time_limit: float, trial=None) -> float:
    """Mean day cost on these simulated days (repeatable planning, so the same weights give the same number)."""
    from .simulate import run_day
    costs = []
    for i, seed in enumerate(seeds):
        costs.append(run_day(seed, "torque", config=config, time_limit=time_limit, repeatable=True)["day_cost"])
        if trial is not None:
            import optuna
            trial.report(statistics.mean(costs), i)
            if trial.should_prune():
                raise optuna.TrialPruned()
    return statistics.mean(costs)


def suggest(trial) -> dict:
    """Roughly 0.5x to 3x of each default."""
    d = default_config()
    return {
        "weights": {**d["weights"],
                    "waiter": trial.suggest_float("waiter", 1.5, 9.0),
                    "dropoff": trial.suggest_float("dropoff", 0.5, 3.0),
                    "fleet": trial.suggest_float("fleet", 1.0, 6.0)},
        "stability": trial.suggest_float("stability", 0.5, 3.0),
        "efficiency": {"finish": trial.suggest_int("finish", 1, 3),
                       "balance": trial.suggest_int("balance", 1, 6)},
    }


def tune(trials: int, days: int, time_limit: float = 0.35, held_out_days: Optional[int] = None) -> dict:
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    train = list(range(TRAIN_SEED, TRAIN_SEED + days))
    held = list(range(HELD_OUT_SEED, HELD_OUT_SEED + (held_out_days or days)))
    t0 = time.time()
    study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=42),
                                pruner=optuna.pruners.MedianPruner(n_startup_trials=3, n_warmup_steps=1))
    study.enqueue_trial({"waiter": 3.0, "dropoff": 1.0, "fleet": 2.0, "stability": 1.0, "finish": 1, "balance": 2})
    study.optimize(lambda t: mean_cost(suggest(t), train, time_limit, t), n_trials=trials)
    best = suggest(optuna.trial.FixedTrial(study.best_params))
    default = default_config()
    result = {
        "config": best,
        "train": {"days": train, "tuned": round(study.best_value, 1),
                  "default": round(mean_cost(default, train, time_limit), 1)},
        "held_out": {"days": held, "tuned": round(mean_cost(best, held, time_limit), 1),
                     "default": round(mean_cost(default, held, time_limit), 1)},
        "trials": len(study.trials),
        "pruned": sum(t.state == optuna.trial.TrialState.PRUNED for t in study.trials),
        "sampler": "TPE (seed 42)", "time_limit": time_limit, "seconds": round(time.time() - t0, 1),
    }
    result["use"] = result["held_out"]["tuned"] < result["held_out"]["default"]
    return result


def load_global_defaults(path: Optional[Path] = None) -> tuple[Optional[dict], str]:
    """(config, message). The config is None when there's no file or it lost on held-out days."""
    path = Path(path or os.getenv("TORQUE_TUNED_WEIGHTS", DEFAULT_FILE))
    if not path.exists():
        return None, "No tuned weights file — using built-in defaults."
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        held = data["held_out"]
        if held["tuned"] >= held["default"]:
            return None, (f"Tuned weights skipped: held-out day cost ₹{held['tuned']:,.0f} is not better than "
                          f"the defaults (₹{held['default']:,.0f}).")
        return data["config"], (f"Network-wide tuned weights loaded: held-out day cost ₹{held['tuned']:,.0f} vs "
                                f"₹{held['default']:,.0f} with the defaults.")
    except (ValueError, KeyError, TypeError) as err:
        return None, f"Tuned weights file unreadable ({type(err).__name__}) — using built-in defaults."


def summary(path: Optional[Path] = None) -> dict:
    """For the dashboard: the tuning result without the long lists."""
    path = Path(path or os.getenv("TORQUE_TUNED_WEIGHTS", DEFAULT_FILE))
    config, message = load_global_defaults(path)
    if not path.exists():
        return {"available": False, "loaded": False, "message": message}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {"available": True, "loaded": config is not None, "message": message, "config": data.get("config"),
            "train": {k: v for k, v in data.get("train", {}).items() if k != "days"},
            "held_out": {k: v for k, v in data.get("held_out", {}).items() if k != "days"},
            "train_days": len(data.get("train", {}).get("days", [])),
            "held_out_days": len(data.get("held_out", {}).get("days", [])),
            "trials": data.get("trials"), "pruned": data.get("pruned"), "sampler": data.get("sampler")}


def main():
    ap = argparse.ArgumentParser(description="Tune optimizer weights on simulated days with Optuna")
    ap.add_argument("--trials", type=int, default=40)
    ap.add_argument("--days", type=int, default=8, help="training days per trial")
    ap.add_argument("--held-out-days", type=int, default=None, help="default: same as --days")
    ap.add_argument("--time-limit", type=float, default=0.35)
    ap.add_argument("--out", default=str(DEFAULT_FILE))
    a = ap.parse_args()
    res = tune(a.trials, a.days, a.time_limit, a.held_out_days)
    Path(a.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("config", "train", "held_out", "trials", "pruned", "use", "seconds")},
                     indent=1))


if __name__ == "__main__":
    main()
