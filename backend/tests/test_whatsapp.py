"""WhatsApp via Twilio, with a fake Twilio client: who gets real messages, signatures, replies."""
import json

import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from torque import api, whatsapp
from torque.engine import Engine

client = TestClient(api.app)
TOKEN = "test-auth-token"
RAVI, MEENA = "+91 98765 43210", "+91 91234 56789"


class FakeTwilio:
    def __init__(self):
        self.sent, self.messages = [], self

    def create(self, **kw):
        self.sent.append(kw)
        return type("Msg", (), {"sid": f"SM{len(self.sent):032d}", "status": "queued"})()


@pytest.fixture
def live(monkeypatch):
    for k, v in {"TORQUE_WHATSAPP_LIVE": "1", "TWILIO_ACCOUNT_SID": "AC_test", "TWILIO_AUTH_TOKEN": TOKEN,
                 "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886", "TORQUE_WHATSAPP_ALLOWLIST": RAVI}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    fake = FakeTwilio()
    monkeypatch.setattr(api, "WHATSAPP", whatsapp.WhatsApp(api.phone_of, client=fake))
    api.auth.USERS.set_phone("ravi", RAVI)
    api.auth.USERS.set_phone("meena", MEENA)
    api.STATE["engine"] = api.new_engine(realistic=False)
    yield fake
    api.STATE["engine"] = None


def test_off_without_settings():
    assert whatsapp.missing_settings() and client.get("/api/health").json()["whatsapp"] == "simulated"


def test_only_allowed_numbers_get_real_messages(live):
    e = api.engine()
    e.request_extra_work("C1", "Wiper motor", 30, 1500)   # Ravi: on the allow-list
    e.request_extra_work("C2", "AC gas top-up", 20, 900)   # Meena: has a phone, not on the allow-list
    api.WHATSAPP.wait()
    assert [m["to"] for m in live.sent] == ["whatsapp:+919876543210"]  # spaces removed for Twilio
    ravi, meena = e.messages[-2], e.messages[-1]
    assert ravi["channel"] == "WhatsApp (Twilio)" and ravi["sid"].startswith("SM") and ravi["phone"] == "…3210"
    assert meena["channel"] == "WhatsApp (simulated)"


def test_simulated_days_never_send(live):
    sim = Engine(sim=True)
    sim.notifier = api.WHATSAPP
    sim.request_extra_work("C1", "Wiper motor", 30, 1500)
    api.WHATSAPP.wait()
    assert live.sent == []


def test_delay_updates_are_rate_limited(live):
    e = api.engine()
    for _ in range(3):
        e.communicator.send("customer", "Ravi", "Swift", "New time", job="C1", purpose="delay")
    api.WHATSAPP.wait()
    assert len(live.sent) == 1 and "one per 10 minutes" in e.messages[-1]["channel_note"]


def signed_post(path, params, token=TOKEN):
    sig = RequestValidator(token).compute_signature(f"http://testserver{path}", params)
    return client.post(path, data=params, headers={"X-Twilio-Signature": sig})


def test_webhook_rejects_unsigned_or_wrongly_signed(live):
    params = {"From": "whatsapp:" + RAVI, "Body": "YES"}
    assert client.post("/api/whatsapp/inbound", data=params).status_code == 403
    assert signed_post("/api/whatsapp/inbound", params, token="wrong").status_code == 403


def test_yes_reply_answers_the_approval(live):
    e = api.engine()
    rid = e.request_extra_work("C1", "Wiper motor", 30, 1500)["approval"]
    r = signed_post("/api/whatsapp/inbound", {"From": "whatsapp:+919876543210", "Body": "haan"})
    assert r.status_code == 200 and "<Message>" in r.text
    assert e.approvals[rid]["status"] == "approved"


def test_status_callback_updates_delivery(live):
    e = api.engine()
    e.request_extra_work("C1", "Wiper motor", 30, 1500)
    api.WHATSAPP.wait()
    sid = e.messages[-1]["sid"]
    assert signed_post("/api/whatsapp/status", {"MessageSid": sid, "MessageStatus": "delivered"}).json()["ok"]
    assert e.messages[-1]["status"] == "delivered"


def test_numbers_are_cleaned_for_twilio():
    assert whatsapp.e164("+91 98765 43210") == "+919876543210"
    assert whatsapp.e164("98765 43210") == "+919876543210"
    assert whatsapp.e164("+1 (415) 523-8886") == "+14155238886"


def test_twilio_errors_are_explained(live):
    class Refused(Exception):
        code, msg = 63015, "not in sandbox"

    def fail(**_):
        raise Refused()
    live.create = fail
    e = api.engine()
    e.request_extra_work("C1", "Wiper motor", 30, 1500)
    api.WHATSAPP.wait()
    m = e.messages[-1]
    assert m["status"] == "failed" and "63015" in m["error"] and "join code" in m["error"]


def test_template_mode_sends_the_message_as_a_variable(live, monkeypatch):
    monkeypatch.setenv("TWILIO_CONTENT_SID", "HX0123456789abcdef")
    api.engine().request_extra_work("C1", "Wiper motor", 30, 1500)
    api.WHATSAPP.wait()
    sent = live.sent[-1]
    assert sent["content_sid"] == "HX0123456789abcdef" and "body" not in sent
    assert "Wiper motor" in json.loads(sent["content_variables"])["1"]
