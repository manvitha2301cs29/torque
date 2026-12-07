"""
Copy accounts and logs from a SQLite file into PostgreSQL (one-off).

    python -m torque.migrate_sqlite_to_pg --from sqlite:///torque_demo.db --to postgresql+psycopg://user:pass@host:5432/torque

Users that already exist in the target (same username) are kept as they are. Logs are appended.
"""
from __future__ import annotations

import argparse

import sqlalchemy as sa

from . import db


def migrate(source: str, target: str) -> dict:
    src, dst = db.engine_for(db.to_url(source)), db.engine_for(db.to_url(target))
    counts = {}
    with src.connect() as s, dst.begin() as d:
        taken = set(d.execute(sa.select(db.users.c.username)).scalars())
        rows = [dict(r) for r in s.execute(sa.select(db.users)).mappings() if r["username"] not in taken]
        for r in rows:
            r.pop("id")
            if r["salt"] is not None:
                r["salt"] = bytes(r["salt"])
        if rows:
            d.execute(db.users.insert(), rows)
        counts["users"] = len(rows)
        for table in (db.events, db.plans, db.feedback):
            rows = [{k: v for k, v in r.items() if k != "id"} for r in s.execute(sa.select(table)).mappings()]
            if rows:
                d.execute(table.insert(), rows)
            counts[table.name] = len(rows)
    return counts


def main():
    ap = argparse.ArgumentParser(description="Copy Torque accounts and logs from SQLite to PostgreSQL")
    ap.add_argument("--from", dest="source", required=True, help="sqlite:///path or a file path")
    ap.add_argument("--to", dest="target", required=True, help="postgresql+psycopg://user:pass@host:5432/torque")
    a = ap.parse_args()
    counts = migrate(a.source, a.target)
    print(f"Copied into {db.safe_url(db.to_url(a.target))}: " + ", ".join(f"{n} {k}" for k, n in counts.items()))


if __name__ == "__main__":
    main()
