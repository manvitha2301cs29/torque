"""Agent 5's no-show model: XGBoost (calibrated) or logistic regression, booking features only."""
import numpy as np

from torque import noshow_model as nm
from torque.agents import FEATURES, synthetic_booking_history
from torque.engine import Engine


def test_risks_are_probabilities_and_repeatable():
    a, b = Engine(), Engine()
    risks = [j.no_show_risk for j in a.jobs.values() if j.booking]
    assert all(0 <= r <= 1 for r in risks) and len(set(risks)) > 1
    X, y = synthetic_booking_history(300, 3)
    p1 = nm.fit("xgboost", X, y).predict_proba(X)[:, 1]
    p2 = nm.fit("xgboost", X, y).predict_proba(X)[:, 1]
    assert np.array_equal(p1, p2) and p1.min() >= 0 and p1.max() <= 1
    assert risks == [j.no_show_risk for j in b.jobs.values() if j.booking]


def test_default_is_xgboost_and_both_models_are_scored():
    e = Engine()
    report = e.metrics()["noshow_model"]
    assert report["model"] == "xgboost" and set(report["cross_validation"]) == {"xgboost", "logreg"}
    for s in report["cross_validation"].values():
        assert 0.5 < s["auc"] <= 1 and 0 <= s["brier"] <= 0.25
    assert any("No-show model: XGBoost AUC" in line["text"] for line in e.log)


def test_logreg_when_asked(monkeypatch):
    monkeypatch.setenv("TORQUE_NOSHOW_MODEL", "logreg")
    e = Engine()
    assert e.noshow.kind == "logreg" and e.metrics()["noshow_model"]["model"] == "logreg"


def test_falls_back_when_xgboost_is_missing(monkeypatch):
    monkeypatch.setattr(nm, "XGBClassifier", None)
    monkeypatch.setattr(nm, "XGBOOST_ERROR", "ImportError: test")
    e = Engine()
    assert e.noshow.kind == "logreg"
    assert any("XGBoost isn't available" in line["text"] for line in e.log)


def test_only_booking_features_and_retrain_keeps_the_model_type():
    assert FEATURES == ["lead_days", "slot_hour", "reminder_confirmed", "reschedules"]
    e = Engine()
    assert e.noshow.X.shape[1] == len(FEATURES)
    r = e.noshow.retrain([{"features": [10, 9, 0, 2], "showed": 0}, {"features": [1, 9, 1, 0], "showed": 1}])
    assert r["model"] == "xgboost" and r["total"] == 802
    assert e.noshow.model.n_features_in_ == len(FEATURES)
