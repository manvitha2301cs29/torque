"""QR join: a judge becomes the customer of one free demo car, for one day."""
import pytest
from fastapi.testclient import TestClient

from torque import api

client = TestClient(api.app)


@pytest.fixture(autouse=True)
def fresh_day():
    api.JOINS.clear()
    api.STATE["engine"] = api.new_engine(realistic=False)
    yield
    api.JOINS.clear()
    api.STATE["engine"] = None


def join(name):
    return client.post("/api/join", json={"name": name})


def test_guest_gets_one_car_and_sees_only_it():
    r = join("Asha")
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["user"]["role"] == "customer" and s["user"]["job"] == "C2" and "pw" not in s["user"]
    h = {"Authorization": "Bearer " + s["token"]}
    view = client.get("/api/view", headers=h).json()
    assert view["car"]["id"] == "C2" and view["car"]["customer"] == "Asha"
    assert client.get("/api/state", headers=h).status_code == 403
    assert join("Ben").json()["user"]["job"] == "C3"  # the next judge gets the next free car
    assert client.get("/api/join/info").json()["free_cars"] == 4


def test_cars_run_out_and_reset_ends_guest_sign_ins():
    tokens = [join(f"Judge {i}").json()["token"] for i in range(5)]
    api.JOINS.clear()  # not testing the rate limit here
    tokens.append(join("Sixth").json()["token"])
    r = join("Seventh")
    assert r.status_code == 409 and "taken" in r.json()["detail"]
    api.STATE["engine"] = api.new_engine(realistic=False)  # what "Reset day" does
    assert client.get("/api/view", headers={"Authorization": "Bearer " + tokens[0]}).status_code == 401
    assert join("New day").json()["user"]["job"] == "C2"


def test_rate_limit_and_name_rules():
    for i in range(5):
        assert join(f"Guest {i}").status_code == 200
    assert join("One too many").status_code == 429
    api.JOINS.clear()
    assert join("<<>>").status_code == 422
    assert join("").status_code == 422
