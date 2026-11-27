"""Core guarantees of Torque. Run: pytest -q"""
import itertools
import statistics

import pytest

from torque.agents import FEATURES, NoShowAgent
from torque.baselines import greedy
from torque.engine import Engine
from torque import optimizer as opt


def intervals(engine):
    """Every scheduled or executed operation as (op, start, end, bay, tech)."""
    out = []
    for o in engine.ops.values():
        if o.status == "cancelled":
            continue
        if o.status in ("done", "running") and o.actual_start is not None:
            e = o.actual_end if o.status == "done" else engine.run_end[o.id]
            out.append((o, o.actual_start, e, o.actual_bay, o.actual_tech))
        elif o.id in engine.plan:
            a = engine.plan[o.id]
            out.append((o, a["start"], a["end"], a["bay"], a["tech"]))
    return out


def overlaps(a, b):
    return a[1] < b[2] and b[1] < a[2]


def check_rules(engine):
    iv = intervals(engine)
    for a, b in itertools.combinations(iv, 2):
        if not overlaps(a, b):
            continue
        assert not (a[3] and a[3] == b[3]), f"bay double-booked: {a[0].id} / {b[0].id}"
        assert a[4] != b[4], f"technician double-booked: {a[0].id} / {b[0].id}"
        assert a[0].job_id != b[0].job_id, f"car in two places: {a[0].id} / {b[0].id}"
    for o, s, e, bay, tech in iv:
        assert o.skill in engine.techs[tech].skills, f"{tech} lacks skill {o.skill}"
        if bay:
            assert set(o.equipment) <= engine.bays[bay].equipment, f"{bay} lacks equipment for {o.id}"
    # tools never over capacity
    for tool, t in engine.tools.items():
        users = [x for x in iv if tool in x[0].tools]
        points = sorted({x[1] for x in users})
        for p in points:
            assert sum(1 for x in users if x[1] <= p < x[2]) <= t.count, f"{tool} over capacity at {p}"
    # order of operations inside each car
    ends = {x[0].id: x[2] for x in iv}
    starts = {x[0].id: x[1] for x in iv}
    for o, s, e, *_ in iv:
        for p in o.preds:
            if p in ends:
                assert ends[p] <= s, f"{o.id} starts before {p} ends"


def test_morning_plan_valid_and_fast():
    e = Engine()
    assert len(e.jobs) == 8 and len(e.ops) == 30, "demo day must be the 8-car / 30-operation day from the deck"
    check_rules(e)
    assert e.solve_times[0] < 0.45, f"re-plan took {e.solve_times[0]} s"
    assert e.metrics()["on_time_pct"] == 100


def test_replans_under_slide_claim():
    e = Engine()
    e.advance(40)
    e.handle({"type": "part_delay", "customer": "Ravi", "part": "water pump"})
    e.approve_pending()
    e.advance(30)
    e.handle({"type": "tech_away", "tech": "Arun", "minutes": 30, "reason": "road test"})
    e.approve_pending()
    assert max(e.solve_times) < 0.45
    assert statistics.mean(e.solve_times) < 0.4


def test_full_day_with_disruptions_never_breaks_rules():
    e = Engine(noise=True, seed=3)
    e.advance(40)
    e.handle({"type": "part_delay", "customer": "Ravi", "part": "water pump"}); e.approve_pending(); check_rules(e)
    e.advance(70)
    q = e.handle({"type": "walk_in", "description": "brakes failed", "customer": "X", "car": "Punch"})["quote"]
    assert q["urgent"] is True
    e.triage.accept(q["id"]); check_rules(e)
    e.advance(20)
    e.handle({"type": "tech_away", "tech": "Rahul", "minutes": 40, "reason": "parts run"}); e.approve_pending(); check_rules(e)
    e.advance(600)
    check_rules(e)
    assert all(j.status in ("done", "cancelled") for j in e.jobs.values())


def test_elastic_buffer_gives_emergency_instant_slot():
    e = Engine()
    e.advance(110)  # 10:50, used-car prep is running in the buffer window
    q = e.handle({"type": "walk_in", "description": "brakes failed, car not stopping", "customer": "X", "car": "Punch"})["quote"]
    assert q["buffer"] is not None, "pausable work should be paused for the emergency"
    assert q["start"] - e.now <= 5


def test_deadlock_watchdog_finds_cycle():
    e = Engine()
    cycles = e.watchdog(extra_holds={"A": {"scanner"}, "B": {"ev_kit"}},
                        extra_waits={"A": {"ev_kit"}, "B": {"scanner"}})
    assert cycles and set(cycles[0]) >= {"A", "B"}
    assert e.watchdog() == []


@pytest.mark.parametrize("text,etype", [
    ("Ravi ki Swift ka water pump nahi hai, part missing", "part_delay"),
    ("Arun road test pe ja raha hai, aadha ghanta", "tech_away"),
    ("Vikram nahi aaya", "no_show"),
    ("Walk-in: brakes failed", "walk_in"),
    ("Arun wapas aa gaya", "tech_back"),
])
def test_intake_rules_understand_hinglish(text, etype):
    e = Engine()
    ev = e.intake.rules(text)
    assert ev.type == etype
    if etype == "tech_away":
        assert ev.minutes == 30


def test_no_show_model_uses_booking_features_only():
    assert FEATURES == ["lead_days", "slot_hour", "reminder_confirmed", "reschedules"]
    e = Engine()
    for j in e.jobs.values():
        if j.booking:
            assert set(j.booking) == set(FEATURES)
    assert len(NoShowAgent.vec(e.jobs["C2"].booking)) == 4


def test_safety_rule_cannot_be_overridden():
    e = Engine()
    cat, urgent, _ = e.triage.classify("strange smoke from the bonnet")
    assert urgent is True


def test_greedy_baseline_is_valid():
    e = Engine(policy="edd")
    check_rules(e)


# ---------------------------------------------------------------- sign-in, roles, languages
def test_login_roles_and_language_replies():
    from fastapi.testclient import TestClient
    from torque.api import app
    from torque.lang import detect
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "arun", "password": "nope"}).status_code == 401
    tok = lambda u: {"Authorization": "Bearer " + c.post("/api/login", json={"username": u, "password": "torque123"}).json()["token"]}
    mech, cust = tok("arun"), tok("ravi")
    assert c.get("/api/state").status_code == 401          # signed out
    assert c.get("/api/state", headers=mech).status_code == 403   # mechanic can't open the manager board
    assert c.get("/api/view", headers=mech).json()["role"] == "mechanic"
    assert c.get("/api/view", headers=cust).json()["car"]["car"] == "Swift"
    assert detect("When will my car be ready?") == "en"
    assert detect("meri gaadi kab ready hogi?") == "hinglish"
    assert detect("मेरी गाड़ी कब तैयार होगी?") == "hi"
    r = c.post("/api/customer/ask", json={"text": "मेरी गाड़ी कब तैयार होगी?"}, headers=cust).json()
    assert any("ऀ" <= ch <= "ॿ" for ch in r["reply"])   # answered in Hindi
    r = c.post("/api/customer/ask", json={"text": "When will my car be ready?"}, headers=cust).json()
    assert "ready" in r["reply"].lower()
