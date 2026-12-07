"""/api/stack lists every technology from the pitch deck, without signing in."""
from fastapi.testclient import TestClient

from torque import api

DECK = ["Claude API", "Whisper", "OR-Tools CP-SAT", "XGBoost", "scikit-learn", "NumPy", "SciPy", "Optuna", "SimPy",
        "FastAPI", "Pydantic", "Database", "WebSockets", "WhatsApp via Twilio", "React", "Vite", "Tailwind",
        "vis-timeline", "pytest", "Docker"]


def test_every_deck_technology_is_listed():
    client = TestClient(api.app)
    client.get("/api/view")  # make sure a workshop day exists, so the live no-show model is reported
    api.engine()
    items = client.get("/api/stack").json()["items"]
    names = " | ".join(i["name"] for i in items)
    for tech in DECK:
        assert tech in names, f"{tech} missing from /api/stack"
    by = {i["name"]: i for i in items}
    assert by["XGBoost"]["active"] and by["SciPy"]["active"] and by["SimPy"]["active"]
    assert by["Database"]["detail"] in ("sqlite", "postgresql")
    assert all(i["used_for"] and i["detail"] for i in items)
