"""Previous plan vs current plan: the change list shown after every re-plan."""
import json

from torque.engine import Engine


def assignment(a):
    return {k: a[k] for k in ("start", "bay", "tech")}


def recommit(e):
    e.commit({"reason": "same plan again", "result": {"plan": dict(e.plan)}, "ripple": e.ripple(e.plan)})


def test_no_changes_when_nothing_moves():
    e = Engine()
    assert e.changes["items"] == [] and e.change_history == []  # the first plan has nothing to compare with
    recommit(e)
    assert e.changes["version"] == e.plan_version == 2
    assert e.changes["items"] == [] and e.change_history == []


def test_changes_after_a_technician_steps_away():
    e = Engine()
    e.advance(40)
    running = [o for o in e.ops.values() if o.status == "running" and o.actual_tech == "arun"]
    assert running, "the scenario needs Arun to be busy for this test"
    previous = {k: dict(v) for k, v in e.plan.items()}
    version = e.plan_version
    e.handle({"type": "tech_away", "tech": "Arun", "minutes": 30, "reason": "road test"})
    if e.pending:
        assert e.changes["version"] == version, "nothing changes until the manager approves"
        e.approve_pending()

    ch = e.changes
    assert ch["version"] == e.plan_version > version
    assert ch["reason"] == "Arun away" and ch["t"] == 40
    listed = {c["op"]: c for c in ch["items"]}

    # exactly the waiting work whose time, bay or technician differs
    moved = {oid for oid, a in e.plan.items()
             if oid in previous and e.ops[oid].status == "waiting" and assignment(a) != assignment(previous[oid])}
    assert moved == {oid for oid, c in listed.items() if c["kind"] == "moved"}
    for oid in moved:
        c = listed[oid]
        assert assignment(c["old"]) == assignment(previous[oid])
        assert assignment(c["new"]) == assignment(e.plan[oid])
        assert c["shift"] == e.plan[oid]["start"] - previous[oid]["start"]
        assert c["label"]

    paused = [c for c in ch["items"] if c["kind"] == "paused"]
    assert len(paused) == len(running)
    assert paused[0]["old"]["tech"] == "arun" and paused[0]["old"]["start"] == 40
    assert paused[0]["label"].startswith("Paused")

    snap = e.snapshot()
    assert snap["changes"] == ch and snap["change_history"][0] == ch
    json.dumps(snap["change_history"])

    recommit(e)  # a re-plan that moves nothing clears the latest list but keeps the history
    assert e.changes["items"] == [] and e.change_history[0]["reason"] == "Arun away"


def test_postponed_work_is_listed():
    e = Engine()
    victim = next(oid for oid, a in sorted(e.plan.items(), key=lambda kv: -kv[1]["start"]))
    plan = {k: v for k, v in e.plan.items() if k != victim}
    e.commit({"reason": "no room today", "result": {"plan": plan}, "ripple": e.ripple(plan)})
    [c] = e.changes["items"]
    assert c["op"] == victim and c["kind"] == "postponed" and c["new"] is None
