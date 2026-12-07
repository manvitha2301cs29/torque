"""Ask for ideas: Claude proposes, the optimizer checks, only proven improvements can be applied."""
import pytest
from fastapi.testclient import TestClient

from torque import api, ideas
from torque.engine import Engine

from .test_core import check_rules

client = TestClient(api.app)


def manager():
    token = client.post("/api/login", json={"username": "priya", "password": "torque123"}).json()["token"]
    return {"Authorization": "Bearer " + token}


class FakeClaude:
    """Returns fixed ideas: one sensible, one breaking a skill rule, one about a job that can't move."""
    enabled = True

    def __init__(self, ideas_):
        self.ideas, self.prompts = ideas_, []

    def structured(self, system, user, tool_name, schema, max_tokens=400):
        self.prompts.append((user, schema))
        return {"ideas": self.ideas}


@pytest.fixture
def day():
    api.STATE["engine"] = e = api.new_engine(realistic=False, repeatable=True)
    e.advance(40)
    e.handle({"type": "part_delay", "customer": "Ravi", "part": "water pump"})
    e.approve_pending()
    yield e
    api.STATE["engine"] = None


def test_claude_ideas_are_checked_and_rule_breakers_rejected(day, monkeypatch):
    op = next(o for o in ideas.movable(day) if o.skill == "road_test")
    other = next(t for t in day.techs.values() if "road_test" in t.skills and t.id != day.plan[op.id]["tech"])
    no_skill = next(t for t in day.techs.values() if op.skill not in t.skills)
    fake = FakeClaude([{"op": op.id, "tech": other.id, "why": "free earlier"},
                       {"op": op.id, "tech": no_skill.id, "why": "a bad idea"},
                       {"op": "nope", "tech": other.id, "why": "unknown job"}])
    monkeypatch.setattr(api, "LLM_CLIENT", fake)
    before = dict(day.plan)
    r = client.post("/api/ideas", headers=manager()).json()
    assert r["source"] == "Claude" and len(r["ideas"]) == 3
    assert r["ideas"][0]["possible"] and "verdict" in r["ideas"][0]
    assert not r["ideas"][1]["possible"] and "skill" in r["ideas"][1]["verdict"]
    assert not r["ideas"][2]["possible"]
    assert day.plan == before  # asking never changes the plan
    user_text, schema = fake.prompts[0]
    assert "promised" in user_text and op.id in schema["properties"]["ideas"]["items"]["properties"]["op"]["enum"]


def test_without_claude_rule_ideas_are_checked(day):
    r = client.post("/api/ideas", headers=manager()).json()  # tests run without a Claude key
    assert r["source"] == "rules"
    assert all("verdict" in i for i in r["ideas"])
    check_rules(day)


def test_only_better_ideas_can_be_applied(day):
    worse = None
    for o in ideas.movable(day):
        for t in day.techs.values():
            if o.skill in t.skills and t.id != day.plan[o.id]["tech"]:
                c = ideas.check(day, {"op": o.id, "tech": t.id})
                if c["possible"] and not c["better"]:
                    worse = c
                    break
        if worse:
            break
    assert worse, "expected at least one idea that isn't an improvement"
    day.ideas = {worse["id"]: worse}
    r = client.post(f"/api/ideas/{worse['id']}/apply", headers=manager())
    assert r.status_code == 409 and "Not applied" in r.json()["detail"]
    assert client.post("/api/ideas/I999999/apply", headers=manager()).status_code == 404


def test_a_proven_improvement_is_applied_as_a_pin():
    e = Engine(repeatable=True)
    e.advance(40)
    op, alt = next((o, t) for o in ideas.movable(e) for t in e.techs.values()
                   if o.skill in t.skills and t.id != e.plan[o.id]["tech"])
    c = ideas.check(e, {"op": op.id, "tech": alt.id})
    c["better"] = True  # pretend it was better, to test applying through the engine
    e.pin(c["op"], c["bay"], c["tech"], None)
    assert e.plan[op.id]["tech"] == alt.id and e.ops[op.id].pinned
    check_rules(e)
