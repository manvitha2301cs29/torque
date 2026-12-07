"""
Impact in rupees, from the simulated benchmark (benchmark_results.json).

    cd backend
    PYTHONPATH=. python -m torque.impact --working-days 300 --workshops 1 10 50

For each baseline: mean daily penalty saved, profit difference, extra cars finished and waiting customers on
time, each with a bootstrap 95% confidence interval over the paired simulated days. Annual figures simply
multiply by the assumptions given. Everything here is simulated, not measured at a real workshop.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy import stats

BACKEND = Path(__file__).resolve().parents[1]
NAMES = {"edd": "Earliest due date (rule)", "fcfs": "First come first served", "flat": "Old flat scoring"}
MEASURES = {  # key: (label, sign) - sign makes "good for Torque" positive
    "day_cost": ("Penalty cost saved per day (₹)", -1),
    "profit": ("Extra profit per day (₹)", 1),
    "cars_done": ("Extra cars finished per day", 1),
    "waiters_on_time_pct": ("Waiting customers on time (percentage points)", 1),
}


def interval(values: np.ndarray, seed: int = 0) -> list[float]:
    if np.all(values == values[0]):
        return [float(values[0])] * 2
    ci = stats.bootstrap((values,), np.mean, confidence_level=0.95, n_resamples=5000, method="percentile",
                         rng=np.random.default_rng(seed)).confidence_interval
    return [round(float(ci.low), 2), round(float(ci.high), 2)]


def impact(bench: dict, working_days: int = 300, workshops: tuple[int, ...] = (1, 10, 50)) -> dict:
    by = {(r["policy"], r["seed"]): r for r in bench["rows"]}
    seeds = sorted(s for p, s in by if p == "torque")
    out = {"simulated_days": len(seeds), "assumptions": {"working_days_per_year": working_days,
                                                         "workshops": list(workshops)},
           "label": f"Simulated over {len(seeds)} days — not measured at a real workshop", "vs": {}}
    for base in sorted({p for p, _ in by} - {"torque"}):
        paired = [s for s in seeds if (base, s) in by]
        res = {"name": NAMES.get(base, base), "days": len(paired)}
        for key, (label, sign) in MEASURES.items():
            diff = sign * (np.array([by["torque", s][key] for s in paired], float)
                           - np.array([by[base, s][key] for s in paired], float))
            low, high = interval(diff)
            res[key] = {"label": label, "per_day": round(float(diff.mean()), 2), "ci95": [low, high]}
        # profit already has penalties subtracted, so the two are reported side by side, never added up
        res["per_year"] = {str(w): {"profit": round(res["profit"]["per_day"] * working_days * w),
                                    "profit_ci95": [round(x * working_days * w) for x in res["profit"]["ci95"]],
                                    "penalty_saved": round(res["day_cost"]["per_day"] * working_days * w)}
                           for w in workshops}
        out["vs"][base] = res
    return out


def markdown(r: dict) -> str:
    def rs(x):
        return f"{'−' if x < 0 else ''}₹{abs(x):,.0f}"

    def big(x):  # lakh / crore, as an Indian audience reads it
        return f"₹{x / 1e7:.2f} crore" if abs(x) >= 1e7 else f"₹{x / 1e5:.1f} lakh"
    lines = [f"*{r['label']}. {r['assumptions']['working_days_per_year']} working days a year.*", "",
             "| Torque vs | Extra profit / day (95% CI) | Penalty saved / day (95% CI) | Extra cars / day | "
             + " | ".join(f"Extra profit / year, {w} workshop{'s' if w > 1 else ''}" for w in r["assumptions"]["workshops"])
             + " |", "|---|---|---|---|" + "---|" * len(r["assumptions"]["workshops"])]
    for v in r["vs"].values():
        p, c = v["profit"], v["day_cost"]
        lines.append(f"| {v['name']} | {rs(p['per_day'])} ({rs(p['ci95'][0])} to {rs(p['ci95'][1])}) | "
                     f"{rs(c['per_day'])} ({rs(c['ci95'][0])} to {rs(c['ci95'][1])}) | {v['cars_done']['per_day']:+.2f} | "
                     + " | ".join(big(v["per_year"][str(w)]["profit"]) for w in r["assumptions"]["workshops"]) + " |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Turn the simulated benchmark into rupees")
    ap.add_argument("--bench", default=str(BACKEND / "benchmark_results.json"))
    ap.add_argument("--working-days", type=int, default=300)
    ap.add_argument("--workshops", type=int, nargs="+", default=[1, 10, 50])
    ap.add_argument("--out", default=str(BACKEND / "impact_results.json"))
    a = ap.parse_args()
    r = impact(json.loads(Path(a.bench).read_text(encoding="utf-8")), a.working_days, tuple(a.workshops))
    r["markdown"] = markdown(r)
    Path(a.out).write_text(json.dumps(r, indent=1, ensure_ascii=False), encoding="utf-8")
    print(r["markdown"])


if __name__ == "__main__":
    main()
