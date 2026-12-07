"""
Deployment settings read from the environment (backend/.env is loaded by api.py before this is used).

TORQUE_ENV=demo (default) keeps the public demo accounts. TORQUE_ENV=production removes them,
requires TORQUE_SECRET and limits which websites may call the API.
"""
from __future__ import annotations

import os

MAX_TEXT = 2_000              # characters in one typed message
MAX_AUDIO_BYTES = 10_000_000  # one voice recording


def validate_days() -> int:
    """Simulated days End of day uses to test proposed updates (fewer on very small servers)."""
    try:
        return max(1, int(os.getenv("TORQUE_VALIDATE_DAYS", "4")))
    except ValueError:
        return 4


def production() -> bool:
    return os.getenv("TORQUE_ENV", "demo").strip().lower() == "production"


def require_secret_in_production():
    """Sign-ins would break on every restart, or be forgeable, without a fixed secret."""
    if production() and not os.getenv("TORQUE_SECRET"):
        raise RuntimeError("TORQUE_ENV=production needs TORQUE_SECRET (any long random text) in the environment.")


def cors_origins() -> list[str]:
    """Demo: any website. Production: only the listed origins (none means same-site only)."""
    if not production():
        return ["*"]
    return [o.strip() for o in os.getenv("TORQUE_CORS_ORIGINS", "").split(",") if o.strip()]
