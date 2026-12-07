"""Illustrative dealer-system adapter: repair orders in, dispatch out."""
import json

import pytest
from fastapi.testclient import TestClient

from torque import api, dms
from torque.dms.adapter import template_for
from torque.engine import Engine

from .test_core import check_rules

client = TestClient(api.app)
SAMPLE = json.loads(api.SAMPLE_ROS.read_text(encoding="utf-8"))


def manager():
    token = client.post("/api/login", json={"username": "priya", "password": "torque123"}).json()["token"]
    return {"Authorization": "Bearer " + token}


@pytest.fixture(autouse=True)
def fresh_day():
    yield
    api.STATE["engine"] = None
    api.STATE["dms_lines"], api.STATE["dms_sent"] = {}, []


def test_op_codes_map_and_unknown_codes_are_handled():
    assert template_for("PMS-10K") == ("general_service", True)
    assert template_for("brk-pad-front") == ("brake_pads", True)
    assert template_for("ACCESSORY-FIT") == ("inspection", False)  # not mistaken for AC
    orders = [dms.RepairOrder(**ro) for ro in SAMPLE["repair_orders"]]
    scenario, lines, warnings = dms.import_day(orders)
    assert len(scenario[5]) == 8 and len(lines) == sum(len(ro.lines) for ro in orders)
    assert any("ACCESSORY-FIT" in w for w in warnings)
    e = Engine(scenario=scenario, repeatable=True)
    check_rules(e)
    assert e.parts["gasket"].stock == 0  # out of stock in the dealer system
    assert e.ops["RO-24117-2"].base_duration == 120  # the dealer's 2.0 labour hours


def test_import_plan_export_round_trip():
    h = manager()
    r = client.post("/api/dms/import", json={"repair_orders": SAMPLE["repair_orders"]}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 8 and body["warnings"]
    gasket = api.engine().ops["RO-24122-2"]  # head gasket marked out of stock in the dealer system
    assert gasket.parts_reserved and gasket.ready > 0  # Agent 4 already sourced it, and it's planned after arrival
    assert any(l["agent"] == "A4" and "Chosen" in l["text"] for l in api.engine().log)
    out = client.get("/api/dms/schedule", headers=h).json()["lines"]
    assert {x["ro_number"] for x in out} == {ro["ro_number"] for ro in SAMPLE["repair_orders"]}
    planned = [x for x in out if x["status"] == "scheduled"]
    assert planned and all(x["technician"] and x["start"] for x in planned)
    client.post("/api/advance", json={"minutes": 60}, headers=h)
    later = client.get("/api/dms/schedule", headers=h).json()["lines"]
    assert any(x["status"] in ("in progress", "completed") for x in later)
    assert any(line["agent"] == "DMS" and "updated" in line["text"] for line in api.engine().log)
    # demo customers aren't in this imported day: their screen says so instead of failing
    token = client.post("/api/login", json={"username": "ravi", "password": "torque123"}).json()["token"]
    assert client.get("/api/view", headers={"Authorization": "Bearer " + token}).json()["car"] is None


def test_bad_repair_orders_are_refused():
    bad = dict(SAMPLE["repair_orders"][0], promised_time="25:99")
    assert client.post("/api/dms/import", json={"repair_orders": [bad]}, headers=manager()).status_code == 422
    assert client.get("/api/dms/schedule", headers=manager()).status_code == 404
