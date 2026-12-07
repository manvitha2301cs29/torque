"""
Database connection and tables (SQLAlchemy 2.0 Core), the same code for SQLite and PostgreSQL.

DATABASE_URL picks the database, e.g. postgresql+psycopg://user:pass@host:5432/torque.
Without it: TORQUE_DB (a SQLite file path, kept for older setups), else backend/torque_demo.db.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

BACKEND = Path(__file__).resolve().parents[1]
JSONColumn = sa.JSON().with_variant(JSONB(), "postgresql")  # JSONB on PostgreSQL, TEXT on SQLite

metadata = sa.MetaData()

users = sa.Table(
    "users", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("username", sa.String(30), nullable=False, unique=True),
    sa.Column("name", sa.String(60), nullable=False),
    sa.Column("role", sa.String(10), nullable=False),
    sa.Column("tech", sa.String(30)), sa.Column("job", sa.String(30)), sa.Column("phone", sa.String(20)),
    sa.Column("car", sa.String(60)), sa.Column("skills", sa.Text),
    sa.Column("salt", sa.LargeBinary), sa.Column("pw", sa.String(64)),
    sa.Column("created", sa.Float, nullable=False),
    sa.CheckConstraint("role IN ('manager', 'mechanic', 'customer')", name="users_role"),
)
events = sa.Table(
    "events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("run", sa.String(20)), sa.Column("t", sa.Integer), sa.Column("clock", sa.String(10)),
    sa.Column("agent", sa.String(10)), sa.Column("kind", sa.String(20)), sa.Column("text", sa.Text),
    sa.Column("created", sa.Float),
)
plans = sa.Table(
    "plans", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("run", sa.String(20)), sa.Column("version", sa.Integer), sa.Column("t", sa.Integer),
    sa.Column("plan", JSONColumn), sa.Column("created", sa.Float),
)
feedback = sa.Table(
    "feedback", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("run", sa.String(20)), sa.Column("kind", sa.String(20)), sa.Column("payload", JSONColumn),
    sa.Column("created", sa.Float),
)


def to_url(location: str) -> str:
    """A database URL as is; a bare file path becomes a SQLite URL."""
    return location if "://" in location else "sqlite:///" + Path(location).resolve().as_posix()


def database_url() -> str:
    if os.getenv("DATABASE_URL"):
        url = os.environ["DATABASE_URL"]
        # hosting platforms hand out postgres:// URLs; SQLAlchemy needs the driver named
        for old in ("postgres://", "postgresql://"):
            if url.startswith(old):
                return "postgresql+psycopg://" + url[len(old):]
        return url
    return to_url(os.getenv("TORQUE_DB") or str(BACKEND / "torque_demo.db"))


@lru_cache(maxsize=8)
def engine_for(url: str) -> sa.Engine:
    """One connection pool per database, shared by accounts and the log; tables created on first use."""
    kwargs = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    elif url.startswith("postgresql"):
        kwargs["connect_args"] = {"connect_timeout": 10}  # fail fast instead of hanging if the server is down
    eng = sa.create_engine(url, **kwargs)
    metadata.create_all(eng)
    return eng


def kind(url: str) -> str:
    return engine_for(url).dialect.name  # "sqlite" or "postgresql"


def safe_url(url: str) -> str:
    """The URL without its password, for messages."""
    return sa.make_url(url).render_as_string(hide_password=True)
