"""SQLite store (demo): event log, plan versions and feedback, so a day can be reviewed later."""
from __future__ import annotations

import json
import sqlite3
import threading
import time


class Store:
    def __init__(self, path: str = "torque_demo.db"):
        self.path = path
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, run TEXT, t INTEGER, clock TEXT,
                agent TEXT, kind TEXT, text TEXT, created REAL);
            CREATE TABLE IF NOT EXISTS plans (id INTEGER PRIMARY KEY, run TEXT, version INTEGER, t INTEGER,
                plan TEXT, created REAL);
            CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY, run TEXT, kind TEXT, payload TEXT,
                created REAL);
        """)
        self.run = time.strftime("%Y%m%d-%H%M%S")

    def new_run(self):
        self.run = time.strftime("%Y%m%d-%H%M%S")

    def log_event(self, e: dict):
        with self.lock:
            self.db.execute("INSERT INTO events (run,t,clock,agent,kind,text,created) VALUES (?,?,?,?,?,?,?)",
                            (self.run, e["t"], e["time"], e["agent"], e["kind"], e["text"], time.time()))
            self.db.commit()

    def save_plan(self, version: int, t: int, plan: dict):
        with self.lock:
            self.db.execute("INSERT INTO plans (run,version,t,plan,created) VALUES (?,?,?,?,?)",
                            (self.run, version, t, json.dumps(plan), time.time()))
            self.db.commit()

    def save_feedback(self, kind: str, payload: dict):
        with self.lock:
            self.db.execute("INSERT INTO feedback (run,kind,payload,created) VALUES (?,?,?,?)",
                            (self.run, kind, json.dumps(payload, default=str), time.time()))
            self.db.commit()
