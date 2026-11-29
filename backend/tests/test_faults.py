"""Reliability: Claude off, optimizer starved and network drop never break the workshop."""
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from torque import api
from torque.engine import Engine
from torque.llm import LLM

from .test_core import check_rules

client = TestClient(api.app)
FALLBACK = "Fallback plan used — optimizer timed out"


@pytest.fixture
def server():
    """A clean server for tests that go through the API; undone afterwards."""
    def reset():
        api.FAULTS.__init__()
        api.LLM_CLIENT.switched_off, api.LLM_CLIENT.paused_until = False, 0.0
        api.STATE["engine"] = None
    reset()
    # fixed job times: with realistic variation a job running long briefly overlaps the next planned slot
    api.STATE["engine"] = api.new_engine(realistic=False)
    yield
    reset()


def bearer(username):
    token = client.post("/api/login", json={"username": username, "password": "torque123"}).json()["token"]
    return {"Authorization": "Bearer " + token}


class BrokenClaude:
    """Stands in for the Anthropic client when the API is unreachable."""
    def __init__(self):
        self.calls, self.messages = 0, self

    def create(self, **_):
        self.calls += 1
        raise ConnectionError("no route to api")


def test_claude_off_never_calls_claude_and_still_understands_hindi(server, monkeypatch):
    broken = BrokenClaude()
    monkeypatch.setattr(api.LLM_CLIENT, "client", broken)
    manager, mechanic = bearer("priya"), bearer("arun")
    r = client.post("/api/faults", json={"claude_off": True}, headers=manager).json()
    assert r["faults"]["claude_off"] and r["llm"] is False
    assert client.get("/api/health").json()["llm"] is False
    assert any("Claude is off" in line["text"] for line in r["log"])
    for text, kind in [("रवि की स्विफ्ट का वाटर पंप नहीं है", "part_delay"), ("विक्रम नहीं आया", "no_show"),
                       ("नई गाड़ी आई है, ब्रेक फेल हो गया", "walk_in")]:
        out = client.post("/api/intake", json={"text": text}, headers=manager).json()["result"]
        assert out["event"]["type"] == kind, text
    reply = client.post("/api/mechanic/say", json={"text": "अरुण आधा घंटा ब्रेक पे जा रहा है"}, headers=mechanic).json()["reply"]
    assert any("ऀ" <= ch <= "ॿ" for ch in reply)
    assert broken.calls == 0
    check_rules(api.engine())


def test_failing_claude_falls_back_quickly_and_is_logged(monkeypatch):
    llm = LLM(api_key="not-a-real-key")
    llm.client = broken = BrokenClaude()
    e = Engine(llm=llm)
    llm.on_unavailable = lambda: e.say("SYS", "Claude didn't answer", "warn")
    assert e.intake.parse("Vikram nahi aaya")["type"] == "no_show"
    assert not llm.enabled and broken.calls == 1
    assert e.intake.parse("Arun wapas aa gaya")["type"] == "tech_back"
    assert broken.calls == 1, "no second wait while Claude is paused"
    assert any(line["text"] == "Claude didn't answer" for line in e.log)


@pytest.mark.parametrize("text", ["ब्रेक फेल हो गया", "गाड़ी से धुआं आ रहा है", "brake fail ho gaya"])
def test_safety_rule_reads_hindi_and_hinglish(text):
    e = Engine()
    assert e.triage.classify(text)[1] is True
    assert e.intake.rules(text).type != "op_done"


def test_starved_solver_uses_the_fallback_and_stays_valid():
    e = Engine(starved=True)
    assert e.plan and any(line["text"].startswith(FALLBACK) for line in e.log)
    check_rules(e)
    e.advance(40)
    for event in ({"type": "part_delay", "customer": "Ravi", "part": "water pump"},
                  {"type": "tech_away", "tech": "Arun", "minutes": 30},
                  {"type": "no_show", "job": "C6"}):
        e.handle(event)
        e.approve_pending()
        check_rules(e)
    quote = e.handle({"type": "walk_in", "description": "brakes failed", "customer": "X", "car": "Punch"})["quote"]
    e.triage.accept(quote["id"])
    e.advance(600)
    check_rules(e)


def test_fallback_keeps_manager_pins():
    e = Engine(starved=True)
    oid, a = max(e.plan.items(), key=lambda kv: kv[1]["start"])
    e.pin(oid, a["bay"], a["tech"], a["start"])
    e.approve_pending()
    assert {k: e.plan[oid][k] for k in ("bay", "tech", "start")} == {k: a[k] for k in ("bay", "tech", "start")}
    check_rules(e)


def test_guardian_checks_a_fallback_plan_even_for_routine_changes(monkeypatch):
    e = Engine(starved=True)
    monkeypatch.setattr(e, "guardian_check", lambda ripple: (True, "big change"))
    version = e.plan_version
    result = e.replan("routine", auto=True)
    assert result["pending"] and e.pending and e.plan_version == version


def test_network_drop_blocks_then_resyncs(server):
    manager = bearer("priya")
    token = manager["Authorization"].split()[1]
    r = client.post("/api/faults", json={"network_drop_seconds": 30}, headers=manager).json()
    assert r["faults"]["network_drop_seconds"] > 0
    assert client.get("/api/health").json()["push"] == "off"
    assert client.get("/api/state", headers=manager).status_code == 503
    assert client.post("/api/advance", json={"minutes": 15}, headers=manager).status_code == 503
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws?token={token}") as ws:
            ws.receive_json()

    client.post("/api/faults", json={"network_drop_seconds": 0}, headers=manager)
    assert client.get("/api/health").json()["push"] == "on"
    after = client.post("/api/advance", json={"minutes": 15}, headers=manager).json()  # the queued action
    assert after["now"] == 15
    with client.websocket_connect(f"/ws?token={token}") as ws:
        snap = ws.receive_json()
    assert snap["now"] == 15
    assert any("Connection restored" in line["text"] for line in snap["log"])
    check_rules(api.engine())


def test_only_managers_can_inject_faults(server):
    assert client.post("/api/faults", json={"claude_off": True}, headers=bearer("arun")).status_code == 403
    assert client.post("/api/faults", json={"claude_off": True}).status_code == 401
