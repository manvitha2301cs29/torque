"""
Real WhatsApp messages through Twilio (Agent 8b). Off unless every setting below is present:

    TORQUE_WHATSAPP_LIVE=1
    TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WHATSAPP_FROM (e.g. whatsapp:+14155238886 for the sandbox)
    TORQUE_WHATSAPP_ALLOWLIST=+919876543210,+91...   (numbers that joined the sandbox; defaults to the
                                                      numbers in TORQUE_DEMO_PHONES="ravi=+91...,arun=+91...")

Only people with a phone number in the users table and on the allow-list get real messages; everything else
stays "WhatsApp (simulated)". Sending happens on a background thread so a slow Twilio call never holds up a
re-plan. Simulated days (benchmark, tuning, validation) never reach this module.
"""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
from typing import Callable, Optional

DELAY_UPDATE_GAP = 600  # seconds: at most one delay update per car per 10 minutes


def digits(phone: Optional[str]) -> str:
    """Comparable form of a phone number: its last 10 digits (Indian numbers with or without +91)."""
    return re.sub(r"\D", "", phone or "")[-10:]


def e164(phone: str) -> str:
    """+91XXXXXXXXXX form Twilio needs: digits only; a bare 10-digit number is taken as Indian."""
    d = re.sub(r"\D", "", phone or "")
    return "+" + ("91" + d if len(d) == 10 else d)


# Twilio error codes seen most when setting up the sandbox, with what to do
TWILIO_HINTS = {
    20003: "Twilio rejected the Account SID or Auth Token: copy both again",
    21211: "the phone number is not valid: use +91 and 10 digits",
    21212: "TWILIO_WHATSAPP_FROM is not valid: use whatsapp:+14155238886",
    21654: "this Twilio account only sends templates: send 'hi' to the sandbox first, or set TWILIO_CONTENT_SID",
    63007: "TWILIO_WHATSAPP_FROM is not a WhatsApp sender: use whatsapp:+14155238886",
    63015: "this phone has not joined the sandbox: send the join code to +1 415 523 8886",
    63016: "more than 24 h since this phone last wrote to the sandbox: send it any message first",
}


def settings() -> dict:
    return {"live": os.getenv("TORQUE_WHATSAPP_LIVE", "").strip().lower() in ("1", "true", "yes"),
            "sid": os.getenv("TWILIO_ACCOUNT_SID", ""), "token": os.getenv("TWILIO_AUTH_TOKEN", ""),
            "from": os.getenv("TWILIO_WHATSAPP_FROM", ""),
            "allow": {digits(p) for p in allow_list() if digits(p)}}


def allow_list() -> list[str]:
    """TORQUE_WHATSAPP_ALLOWLIST, or else the numbers given in TORQUE_DEMO_PHONES."""
    listed = os.getenv("TORQUE_WHATSAPP_ALLOWLIST", "")
    if listed.strip():
        return listed.split(",")
    return [pair.partition("=")[2] for pair in os.getenv("TORQUE_DEMO_PHONES", "").split(",")]


def missing_settings() -> list[str]:
    s = settings()
    need = {"TORQUE_WHATSAPP_LIVE=1": s["live"], "TWILIO_ACCOUNT_SID": s["sid"], "TWILIO_AUTH_TOKEN": s["token"],
            "TWILIO_WHATSAPP_FROM": s["from"], "TORQUE_WHATSAPP_ALLOWLIST or TORQUE_DEMO_PHONES": s["allow"]}
    return [k for k, ok in need.items() if not ok]


class WhatsApp:
    """Decides which messages really go out and sends them from a background thread."""

    def __init__(self, phone_of: Callable[[str, str], Optional[str]], client=None):
        """phone_of(kind, key): the phone number of a customer (kind "job", key job id) or mechanic ("tech")."""
        self.phone_of = phone_of
        self._client = client
        self._queue: "queue.Queue[tuple[dict, str]]" = queue.Queue()
        self._last_delay: dict[tuple, float] = {}
        self._worker: Optional[threading.Thread] = None
        self.by_sid: dict[str, dict] = {}

    @property
    def live(self) -> bool:
        return not missing_settings()

    def client(self):
        if self._client is None:
            from twilio.rest import Client
            s = settings()
            self._client = Client(s["sid"], s["token"])
        return self._client

    def deliver(self, message: dict, job: Optional[str] = None, tech: Optional[str] = None,
                purpose: Optional[str] = None):
        """Called by the Communicator for every message. Marks it Twilio and queues it if it may go out."""
        if not self.live or not (job or tech):
            return
        phone = self.phone_of("job", job) if job else self.phone_of("tech", tech)
        if not phone or digits(phone) not in settings()["allow"]:
            return
        if purpose == "delay":
            key = (digits(phone), job)
            if time.monotonic() - self._last_delay.get(key, -DELAY_UPDATE_GAP) < DELAY_UPDATE_GAP:
                message["channel_note"] = "delay update not sent: one per 10 minutes"
                return
            self._last_delay[key] = time.monotonic()
        message.update(channel="WhatsApp (Twilio)", status="queued", phone="…" + digits(phone)[-4:])
        self._queue.put((message, e164(phone)))
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()

    def _run(self):
        while True:
            try:
                message, phone = self._queue.get(timeout=30)
            except queue.Empty:
                return
            self.send_now(message, phone)

    def send_now(self, message: dict, phone: str):
        s = settings()
        callback = os.getenv("PUBLIC_URL", "").rstrip("/")
        extra = {"status_callback": callback + "/api/whatsapp/status"} if callback else {}
        template = os.getenv("TWILIO_CONTENT_SID", "").strip()
        if template:  # accounts that only allow templates: one template whose {{1}} is the whole message
            extra.update(content_sid=template, content_variables=json.dumps({"1": message["text"][:1000]}))
        else:
            extra["body"] = message["text"]
        try:
            sent = self.client().messages.create(from_=s["from"], to=f"whatsapp:{phone}", **extra)
            message.update(sid=sent.sid, status=getattr(sent, "status", None) or "sent")
            self.by_sid[sent.sid] = message
        except Exception as err:  # the message stays visible in the dashboard with the reason
            code = getattr(err, "code", None)
            reason = TWILIO_HINTS.get(code) or str(getattr(err, "msg", "") or err)[:160]
            message.update(status="failed", error=f"Twilio error {code}: {reason}" if code else f"{type(err).__name__}: {reason}")
            print(f"WhatsApp send failed: {message['error']}", flush=True)  # shows in the hosting logs

    def update_status(self, sid: str, status: str) -> bool:
        m = self.by_sid.get(sid)
        if m:
            m["status"] = status
        return m is not None

    def wait(self, timeout: float = 5.0):
        """Tests: wait until queued messages were handed to Twilio."""
        end = time.monotonic() + timeout
        while not self._queue.empty() and time.monotonic() < end:
            time.sleep(0.01)
        if self._worker:
            self._worker.join(0.05)


def signature_ok(url: str, params: dict, signature: Optional[str]) -> bool:
    """Twilio signs every webhook with the auth token; anything unsigned or wrongly signed is refused."""
    token = settings()["token"]
    if not token or not signature:
        return False
    from twilio.request_validator import RequestValidator
    return RequestValidator(token).validate(url, params, signature)
