"""
User database (SQLite or PostgreSQL, see db.py): customers, managers and mechanics.

Customers sign up themselves. Managers and mechanics are only created here, by someone with access to the server:

    python -m torque.users list
    python -m torque.users add --role mechanic --username vijay --name Vijay --skills general,brakes
    python -m torque.users add --role manager  --username asha  --name Asha
    python -m torque.users passwd neha
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import os
import re
import secrets
import time
from pathlib import Path
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from . import db
from .scenario import TEMPLATES

SKILLS = sorted({t[0] for t in TEMPLATES.values()})
MIN_PASSWORD, MAX_PASSWORD = 8, 128

# Public demo accounts (shown on the sign-in page). tech = technician id, job = the customer's car.
DEMO_USERS = [
    {"username": "priya", "name": "Priya", "role": "manager"},
    {"username": "arun", "name": "Arun", "role": "mechanic", "tech": "arun"},
    {"username": "suresh", "name": "Suresh", "role": "mechanic", "tech": "suresh"},
    {"username": "deepa", "name": "Deepa", "role": "mechanic", "tech": "deepa"},
    {"username": "rahul", "name": "Rahul", "role": "mechanic", "tech": "rahul"},
    {"username": "manoj", "name": "Manoj", "role": "mechanic", "tech": "manoj"},
    {"username": "ravi", "name": "Ravi", "role": "customer", "job": "C1"},
    {"username": "meena", "name": "Meena", "role": "customer", "job": "C2"},
    {"username": "kiran", "name": "Kiran", "role": "customer", "job": "C3"},
    {"username": "anil", "name": "Anil", "role": "customer", "job": "C4"},
    {"username": "pooja", "name": "Pooja", "role": "customer", "job": "C5"},
    {"username": "rohit", "name": "Rohit", "role": "customer", "job": "C7"},
]

# Staff added to the workshop. They cannot sign in until a password is set.
NEW_STAFF = [
    {"username": "neha", "name": "Neha", "role": "manager"},
    {"username": "farhan", "name": "Farhan", "role": "manager"},
    {"username": "amit", "name": "Amit", "role": "mechanic", "tech": "amit",
     "skills": ["engine", "brakes", "general", "road_test"]},
    {"username": "imran", "name": "Imran", "role": "mechanic", "tech": "imran",
     "skills": ["ac", "electrical", "ev", "diagnosis", "road_test"]},
    {"username": "sanjay", "name": "Sanjay", "role": "mechanic", "tech": "sanjay",
     "skills": ["wheels", "alignment", "general", "road_test"]},
]


def default_path() -> str:
    """The configured database URL (DATABASE_URL, or the TORQUE_DB SQLite file)."""
    return db.database_url()


def _hash(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000).hex()


def check_password(password: str):
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters.")


def _check_account(username: str, name: str):
    if not re.fullmatch(r"[a-z0-9_.]{3,30}", username):
        raise ValueError("Username must be 3 to 30 characters: letters, numbers, dot or underscore.")
    if not 1 <= len(name) <= 60:
        raise ValueError("Please enter a name (up to 60 characters).")


class UsernameTaken(ValueError):
    pass


class UserDB:
    def __init__(self, location: str, demo_password: str = "torque123", staff_password: Optional[str] = None,
                 demo: bool = True):
        """location: a database URL or a SQLite file path."""
        self.demo = demo
        self.url = db.to_url(location)
        self.engine = db.engine_for(self.url)
        self._seed(demo_password, staff_password)
        self._seed_phones()

    def _seed_phones(self):
        """TORQUE_DEMO_PHONES="ravi=+919876543210,arun=+91..." gives accounts a phone at every start
        (for real WhatsApp messages on hosts without a shell, where the users CLI can't be run)."""
        for pair in os.getenv("TORQUE_DEMO_PHONES", "").split(","):
            name, _, phone = pair.partition("=")
            if name.strip() and phone.strip() and self.get(name):
                self.set_phone(name, phone)

    def _seed(self, demo_password: str, staff_password: Optional[str]):
        for u in DEMO_USERS:
            if not self.demo:
                # production: public demo accounts can't sign in, even if an old database still has them
                with self.engine.begin() as c:
                    c.execute(db.users.update().where(db.users.c.username == u["username"]).values(salt=None, pw=None))
                continue
            if not self.get(u["username"]):
                self._insert(u, None)
            # demo passwords always follow TORQUE_DEMO_PASSWORD
            self._store_password(u["username"], demo_password)
        for u in NEW_STAFF:
            if not self.get(u["username"]):
                self._insert(u, None)
            if staff_password and not self.get(u["username"]).get("pw"):
                check_password(staff_password)
                self._store_password(u["username"], staff_password)

    def _insert(self, u: dict, password: Optional[str]):
        salt = secrets.token_bytes(16) if password else None
        row = {**u, "skills": ",".join(u["skills"]) if u.get("skills") else None,
               "salt": salt, "pw": _hash(password, salt) if password else None, "created": time.time()}
        cols = ("username", "name", "role", "tech", "job", "phone", "car", "skills", "salt", "pw", "created")
        try:
            with self.engine.begin() as c:
                c.execute(db.users.insert().values({k: row.get(k) for k in cols}))
        except IntegrityError:
            raise UsernameTaken("That username is already taken.")

    def _store_password(self, username: str, password: str):
        salt = secrets.token_bytes(16)
        with self.engine.begin() as c:
            c.execute(db.users.update().where(db.users.c.username == username)
                      .values(salt=salt, pw=_hash(password, salt)))

    def get(self, username: Optional[str]) -> Optional[dict]:
        with self.engine.connect() as c:
            row = c.execute(sa.select(db.users).where(db.users.c.username == (username or "").strip().lower())
                            ).mappings().first()
        if not row:
            return None
        u = {k: v for k, v in row.items() if v is not None and k != "id"}
        if "salt" in u:
            u["salt"] = bytes(u["salt"])  # PostgreSQL returns memoryview
        if "skills" in u:
            u["skills"] = u["skills"].split(",")
        return u

    def all(self) -> list[dict]:
        with self.engine.connect() as c:
            names = c.execute(sa.select(db.users.c.username).order_by(db.users.c.role, db.users.c.username)).scalars()
            names = list(names)
        return [self.get(n) for n in names]

    def verify(self, username: str, password: str) -> Optional[dict]:
        u = self.get(username)
        if not u or not u.get("pw") or not hmac.compare_digest(u["pw"], _hash(password or "", u["salt"])):
            return None
        return u

    def create_customer(self, username: str, password: str, name: str, phone: str, car: str) -> dict:
        username, name, phone, car = username.strip().lower(), name.strip(), phone.strip(), car.strip()
        _check_account(username, name)
        check_password(password)
        if not re.fullmatch(r"\+?[0-9 ]{10,15}", phone):
            raise ValueError("Enter a valid phone number (10 to 15 digits).")
        if not 1 <= len(car) <= 60:
            raise ValueError("Please enter your car model (up to 60 characters).")
        self._insert({"username": username, "name": name, "role": "customer", "phone": phone, "car": car}, password)
        return self.get(username)

    def create_staff(self, role: str, username: str, password: str, name: str, skills: Optional[list] = None):
        username, name = username.strip().lower(), name.strip()
        if role not in ("manager", "mechanic"):
            raise ValueError("Staff role must be manager or mechanic.")
        _check_account(username, name)
        check_password(password)
        u = {"username": username, "name": name, "role": role}
        if role == "mechanic":
            if not skills or not set(skills) <= set(SKILLS):
                raise ValueError(f"A mechanic needs skills from: {', '.join(SKILLS)}")
            u.update(tech=username, skills=skills)
        self._insert(u, password)

    def set_phone(self, username: str, phone: str):
        """Staff and demo accounts have no phone until it's set here (for real WhatsApp messages)."""
        if not self.get(username):
            raise ValueError("No such user.")
        if not re.fullmatch(r"\+?[0-9 ]{10,15}", phone.strip()):
            raise ValueError("Enter a valid phone number (10 to 15 digits).")
        with self.engine.begin() as c:
            c.execute(db.users.update().where(db.users.c.username == username.strip().lower())
                      .values(phone=phone.strip()))

    def create_guest(self, name: str, job: str) -> dict:
        """A temporary customer for one demo car (QR join). No password: the sign-in token is the only key."""
        username = "guest_" + secrets.token_hex(4)
        self._insert({"username": username, "name": name, "role": "customer", "job": job}, None)
        return self.get(username)

    def delete_guests(self) -> int:
        with self.engine.begin() as c:
            return c.execute(db.users.delete().where(db.users.c.username.like("guest\\_%", escape="\\"))).rowcount

    def find(self, **match) -> Optional[dict]:
        """First account whose fields equal `match`, e.g. find(role="customer", job="C1")."""
        return next((u for u in self.all() if all(u.get(k) == v for k, v in match.items())), None)

    def set_password(self, username: str, password: str):
        u = self.get(username)
        if not u:
            raise ValueError("No such user.")
        if any(d["username"] == u["username"] for d in DEMO_USERS):
            raise ValueError("Demo account passwords are set with TORQUE_DEMO_PASSWORD.")
        check_password(password)
        self._store_password(u["username"], password)


def _ask_password() -> str:
    password = getpass.getpass("New password: ")
    if getpass.getpass("Repeat password: ") != password:
        raise ValueError("Passwords don't match.")
    return password


def main():
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    ap = argparse.ArgumentParser(prog="python -m torque.users", description="Manage Torque accounts")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    add = sub.add_parser("add")
    add.add_argument("--role", required=True, choices=["manager", "mechanic"])
    add.add_argument("--username", required=True)
    add.add_argument("--name", required=True)
    add.add_argument("--skills", default="", help=f"mechanics only, comma separated: {','.join(SKILLS)}")
    sub.add_parser("passwd").add_argument("username")
    ph = sub.add_parser("phone", help="set a phone number for real WhatsApp messages")
    ph.add_argument("username")
    ph.add_argument("number")
    a = ap.parse_args()

    from .settings import production
    accounts = UserDB(default_path(), os.getenv("TORQUE_DEMO_PASSWORD", "torque123"), os.getenv("TORQUE_STAFF_PASSWORD"),
                demo=not production())
    print(f"Database: {db.safe_url(db.database_url())}")
    try:
        if a.cmd == "list":
            for u in accounts.all():
                print(f"{u['role']:<9} {u['username']:<16} {u['name']:<20}"
                      f"{'' if u.get('pw') else ' (no password set)'}")
        elif a.cmd == "add":
            skills = [s.strip() for s in a.skills.split(",") if s.strip()]
            accounts.create_staff(a.role, a.username, _ask_password(), a.name, skills)
            print(f"Added {a.role} '{a.username.lower()}'.")
        elif a.cmd == "phone":
            accounts.set_phone(a.username, a.number)
            print(f"Phone set for '{a.username.lower()}'.")
        else:
            accounts.set_password(a.username, _ask_password())
            print(f"Password updated for '{a.username.lower()}'.")
    except ValueError as err:
        raise SystemExit(str(err))


if __name__ == "__main__":
    main()
