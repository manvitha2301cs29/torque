"""Accounts and the event store on SQLite, and on PostgreSQL when TEST_DATABASE_URL is set."""
import os
import uuid

import pytest
import sqlalchemy as sa

from torque import db
from torque.migrate_sqlite_to_pg import migrate
from torque.store import Store
from torque.users import UserDB, UsernameTaken

PG = os.getenv("TEST_DATABASE_URL")


@pytest.fixture(params=["sqlite"] + (["postgresql"] if PG else []))
def url(request, tmp_path):
    if request.param == "sqlite":
        return db.to_url(str(tmp_path / "t.db"))
    eng = db.engine_for(PG)  # PostgreSQL: start from empty tables
    with eng.begin() as c:
        for table in reversed(db.metadata.sorted_tables):
            c.execute(table.delete())
    return PG


def test_accounts(url):
    users = UserDB(url)
    assert users.verify("priya", "torque123")["role"] == "manager"
    u = users.create_customer("Lakshmi", "s3cret-pass", "Lakshmi", "9876543210", "Punch")
    assert u["role"] == "customer" and isinstance(u["salt"], bytes)
    with pytest.raises(UsernameTaken):
        users.create_customer("lakshmi", "s3cret-pass", "L", "9876543210", "Punch")
    users.create_staff("mechanic", "vijay", "vijay-pass-1", "Vijay", ["general", "brakes"])
    assert users.get("vijay")["skills"] == ["general", "brakes"]
    users.set_password("neha", "chosen-pass-1")
    assert UserDB(url).verify("neha", "chosen-pass-1")  # reopening keeps everything
    assert {"priya", "lakshmi", "vijay"} <= {x["username"] for x in users.all()}


def test_production_turns_off_demo_logins(url):
    UserDB(url)
    assert UserDB(url, demo=False).verify("priya", "torque123") is None


def test_store_writes_json(url):
    s = Store(url)
    s.log_event({"t": 5, "time": "9:05 am", "agent": "A7", "kind": "plan", "text": "hello"})
    s.save_plan(1, 5, {"C1-1": {"bay": "B1", "tech": "arun", "start": 0, "end": 20}})
    s.save_feedback("rating", {"job": "C1", "rating": "up", "when": uuid.UUID(int=1)})
    with s.engine.connect() as c:
        assert c.execute(sa.select(db.plans.c.plan)).scalar_one()["C1-1"]["tech"] == "arun"
        assert c.execute(sa.select(db.feedback.c.payload)).scalar_one()["rating"] == "up"
        assert c.execute(sa.select(db.events.c.text)).scalar_one() == "hello"


def test_database_url_settings(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("TORQUE_DB", str(tmp_path / "x.db"))
    assert db.database_url().startswith("sqlite:///") and db.database_url().endswith("/x.db")
    monkeypatch.setenv("DATABASE_URL", "postgres://u:secret@h:5432/torque")
    assert db.database_url() == "postgresql+psycopg://u:secret@h:5432/torque"
    assert "secret" not in db.safe_url(db.database_url())


def test_migration_copies_users_and_logs(tmp_path, url):
    source = str(tmp_path / "old.db")
    old = UserDB(source)
    old.create_customer("lakshmi", "s3cret-pass", "Lakshmi", "9876543210", "Punch")
    Store(source).log_event({"t": 1, "time": "9:01 am", "agent": "SYS", "kind": "info", "text": "old log"})
    UserDB(url)  # the target already has the demo and staff accounts
    counts = migrate(source, url)
    assert counts["users"] == 1 and counts["events"] == 1  # only lakshmi is new
    assert UserDB(url).verify("lakshmi", "s3cret-pass")
