"""
No-show model for Agent 5: XGBoost with calibrated probabilities, or logistic regression.

Features are booking history only (lead days, slot hour, reminder reply, reschedules), never who the
customer is. TORQUE_NOSHOW_MODEL=xgboost (default) or logreg; if XGBoost can't be imported, logreg is used.
"""
from __future__ import annotations

import os
from functools import lru_cache

import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict

SEED = 7

try:
    from xgboost import XGBClassifier
    XGBOOST_ERROR = None
except Exception as err:  # pragma: no cover - depends on the installed packages
    XGBClassifier = None
    XGBOOST_ERROR = f"{type(err).__name__}: {err}"


def wanted_kind() -> str:
    return "logreg" if os.getenv("TORQUE_NOSHOW_MODEL", "xgboost").strip().lower() == "logreg" else "xgboost"


def active_kind() -> str:
    """The model actually used: XGBoost only when it is wanted and importable."""
    return "xgboost" if wanted_kind() == "xgboost" and XGBClassifier is not None else "logreg"


def make_model(kind: str, n_rows: int, seed: int = SEED):
    if kind == "logreg":
        return LogisticRegression(max_iter=500)
    # small, shallow trees for little data; one thread so the result never depends on scheduling
    xgb = XGBClassifier(max_depth=3, n_estimators=150, learning_rate=0.1, subsample=0.9, random_state=seed,
                        eval_metric="logloss", n_jobs=1, tree_method="hist")
    # boosted trees give over-confident scores: calibrate so "31% risk" means 31 in 100 bookings
    return CalibratedClassifierCV(xgb, method="isotonic" if n_rows >= 200 else "sigmoid", cv=3)


def fit(kind: str, X: np.ndarray, y: np.ndarray, seed: int = SEED):
    return make_model(kind, len(y), seed).fit(X, y)


def cross_validate(X: np.ndarray, y: np.ndarray, seed: int = SEED) -> dict:
    """5-fold AUC and Brier score for both models on the same folds."""
    folds = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    out = {}
    kinds = ["logreg"] + (["xgboost"] if XGBClassifier is not None else [])
    for kind in kinds:
        p = cross_val_predict(make_model(kind, int(len(y) * 0.8), seed), X, y, cv=folds, method="predict_proba")[:, 1]
        out[kind] = {"auc": round(float(roc_auc_score(y, p)), 3), "brier": round(float(brier_score_loss(y, p)), 3)}
    return out


@lru_cache(maxsize=4)
def initial(kind: str, rows: int, seed: int):
    """Model trained on the starting booking history, plus its evaluation. Cached: every workshop day
    (and every simulated day) starts from the same history, so it is trained once per process."""
    from .agents import synthetic_booking_history
    X, y = synthetic_booking_history(rows, seed)
    return fit(kind, X, y), cross_validate(X, y)


def describe(kind: str, scores: dict) -> str:
    def part(k):
        s = scores.get(k)
        name = "XGBoost" if k == "xgboost" else "logreg"
        return f"{name} AUC {s['auc']:.2f} / Brier {s['brier']:.2f}" if s else f"{name} not available"
    other = "logreg" if kind == "xgboost" else "xgboost"
    return f"{part(kind)} vs {part(other)} (5-fold cross-validation, booking features only)"
