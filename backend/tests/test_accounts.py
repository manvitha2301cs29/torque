"""Sign-up and the user database."""
import pytest
from fastapi.testclient import TestClient

from torque import auth
from torque.api import app

client = TestClient(app)

CUSTOMER = {"username": "Lakshmi", "password": "s3cret-pass", "name": "Lakshmi", "phone": "9876543210",
            "car": "Tata Punch"}


def bearer(username, password):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_signup_always_creates_a_customer():
    body = {**CUSTOMER, "role": "manager", "tech": "arun", "job": "C1"}
    r = client.post("/api/signup", json=body)
    assert r.status_code == 201, r.text
    user = r.json()["user"]
    assert user["role"] == "customer" and "tech" not in user and "job" not in user
    assert "pw" not in user and "salt" not in user
    h = {"Authorization": "Bearer " + r.json()["token"]}
    assert client.get("/api/state", headers=h).status_code == 403
    assert client.get("/api/view", headers=h).json()["car"] is None
    assert client.post("/api/customer/ask", json={"text": "ready?"}, headers=h).status_code == 409
    with client.websocket_connect("/ws?token=" + r.json()["token"]) as ws:
        assert ws.receive_json()["car"] is None
    assert client.get("/api/view", headers=bearer("lakshmi", "s3cret-pass")).status_code == 200


@pytest.mark.parametrize("change,status", [
    ({"username": "priya"}, 409),
    ({"username": "NEHA"}, 409),
    ({"username": "a b"}, 400),
    ({"username": "shortpw", "password": "1234567"}, 400),
    ({"username": "nophone", "phone": "abc"}, 400),
    ({"username": "noname", "name": "  "}, 400),
])
def test_signup_rejects_bad_input(change, status):
    assert client.post("/api/signup", json={**CUSTOMER, **change}).status_code == status


def test_signup_cannot_take_over_a_staff_account():
    client.post("/api/signup", json={**CUSTOMER, "username": "farhan"})
    assert auth.USERS.get("farhan")["role"] == "manager"


def test_new_staff_can_sign_in_and_mechanics_are_in_the_schedule():
    assert client.get("/api/state", headers=bearer("neha", "staff-test-pass")).status_code == 200
    for name in ("amit", "imran", "sanjay"):
        view = client.get("/api/view", headers=bearer(name, "staff-test-pass")).json()
        assert view["me"]["id"] == name


def test_mechanic_added_while_running_gets_a_screen():
    client.get("/api/state", headers=bearer("priya", "torque123"))
    auth.USERS.create_staff("mechanic", "vijay", "vijay-pass-1", "Vijay", ["general"])
    h = bearer("vijay", "vijay-pass-1")
    assert client.get("/api/view", headers=h).json()["me"]["id"] == "vijay"
    assert client.post("/api/mechanic/back", json={}, headers=h).status_code == 200


def test_staff_without_a_password_cannot_sign_in(tmp_path):
    from torque.users import UserDB
    db = UserDB(str(tmp_path / "u.db"))
    assert db.verify("neha", "") is None and db.verify("neha", "torque123") is None
    db.set_password("neha", "chosen-pass-1")
    assert db.verify("neha", "chosen-pass-1")["role"] == "manager"
    # reopening keeps accounts and passwords
    assert UserDB(str(tmp_path / "u.db")).verify("neha", "chosen-pass-1")
