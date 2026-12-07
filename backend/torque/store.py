"""Event log, plan versions and feedback, so a day can be reviewed later (SQLite or PostgreSQL)."""
from __future__ import annotations

import json
import time

from . import db


class Store:
    def __init__(self, location: str):
        self.url = db.to_url(location)
        self.engine = db.engine_for(self.url)
        self.run = time.strftime("%Y%m%d-%H%M%S")

    def new_run(self):
        self.run = time.strftime("%Y%m%d-%H%M%S")

    def _insert(self, table, **row):
        with self.engine.begin() as c:  # one short transaction per write; the pool makes it thread-safe
            c.execute(table.insert().values(run=self.run, created=time.time(), **row))

    def log_event(self, e: dict):
        self._insert(db.events, t=e["t"], clock=e["time"], agent=e["agent"], kind=e["kind"], text=e["text"])

    def save_plan(self, version: int, t: int, plan: dict):
        self._insert(db.plans, version=version, t=t, plan=plan)

    def save_feedback(self, kind: str, payload: dict):
        self._insert(db.feedback, kind=kind, payload=json.loads(json.dumps(payload, default=str)))
