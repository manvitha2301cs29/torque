"""
Statistics with SciPy: walk-in forecast (Gamma–Poisson), job-time quantiles (log-normal), benchmark tests.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import stats

# ------------------------------------------------------------------ walk-ins per hour (Agent 6)
PRIOR_DAYS = 5          # the starting forecast counts as this many days of history
CREDIBLE = (0.1, 0.9)   # 80% credible interval


class WalkInForecast:
    """Rate λ per hour with a Gamma(α, β) belief; walk-ins in an hour ~ Poisson(λ).
    A day with k walk-ins in an hour updates α += k, β += 1 (conjugate update)."""

    def __init__(self, prior_rate: dict[int, float], prior_days: float = PRIOR_DAYS):
        self.alpha = {h: lam * prior_days for h, lam in prior_rate.items()}
        self.beta = {h: float(prior_days) for h in prior_rate}

    def rate(self, hour: int) -> float:
        return self.alpha[hour] / self.beta[hour]

    def rates(self) -> dict[int, float]:
        return {h: self.rate(h) for h in sorted(self.alpha)}

    def observe_day(self, counts: dict[int, int]):
        for h in self.alpha:
            self.alpha[h] += counts.get(h, 0)
            self.beta[h] += 1

    def chance(self, hour: int) -> float:
        """Chance of at least one walk-in in this hour."""
        return float(stats.poisson.sf(0, self.rate(hour)))

    def chance_interval(self, hour: int) -> tuple[float, float]:
        lo, hi = stats.gamma.ppf(CREDIBLE, a=self.alpha[hour], scale=1 / self.beta[hour])
        return float(stats.poisson.sf(0, lo)), float(stats.poisson.sf(0, hi))


# ------------------------------------------------------------------ job times (Agent 3)
MIN_OBSERVATIONS = 5
NETWORK_SIGMA = 0.15    # spread of actual/standard time across the network, used before there is local data
Z80 = float(stats.norm.ppf(0.8))


def job_time_quantiles(ratios: list[float], prior_median: float) -> dict:
    """P50 and P80 of actual ÷ standard time. Log-normal fit once there are enough observations."""
    if len(ratios) >= MIN_OBSERVATIONS and len(set(ratios)) > 1:
        shape, _, scale = stats.lognorm.fit(ratios, floc=0)
        return {"p50": float(scale), "p80": float(stats.lognorm.ppf(0.8, shape, loc=0, scale=scale)),
                "n": len(ratios), "source": "local"}
    return {"p50": prior_median, "p80": prior_median * math.exp(Z80 * NETWORK_SIGMA), "n": len(ratios),
            "source": "network prior"}


# ------------------------------------------------------------------ benchmark significance
def paired_comparison(torque: list[float], other: list[float], seed: int = 0) -> dict:
    """Torque minus a baseline on the same simulated days: Wilcoxon signed-rank test + bootstrap 95% CI."""
    diff = np.asarray(torque, float) - np.asarray(other, float)
    out = {"mean_difference": round(float(diff.mean()), 1), "days": int(len(diff))}
    if np.all(diff == 0):
        return {**out, "wilcoxon_p": 1.0, "ci95": [0.0, 0.0]}
    out["wilcoxon_p"] = round(float(stats.wilcoxon(diff).pvalue), 4)
    ci = stats.bootstrap((diff,), np.mean, confidence_level=0.95, n_resamples=5000, method="percentile",
                         rng=np.random.default_rng(seed)).confidence_interval
    out["ci95"] = [round(float(ci.low), 1), round(float(ci.high), 1)]
    return out
