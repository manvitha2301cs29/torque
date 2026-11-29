"""
Thin wrapper around the Claude API (Anthropic SDK).

Used only for language: understanding messy input (Agent 1), unclear walk-in
descriptions (Agent 6) and writing customer messages (Agent 8b).
Every caller has a rule-based fallback, so Torque keeps working without a key
or if the API is down.
"""
from __future__ import annotations

import json
import os
import time

try:
    import anthropic
except Exception:  # pragma: no cover
    anthropic = None

DEFAULT_MODELS = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-haiku-4-5", "claude-sonnet-4-5"]
# Calls run while the workshop is locked, so a slow or dead API must be given up on quickly.
TIMEOUT_SECONDS = 6.0
PAUSE_AFTER_FAILURE_SECONDS = 60


class LLM:
    def __init__(self, api_key: str | None = None, model: str | None = None):
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        env_model = model or os.getenv("TORQUE_MODEL")
        self.models = [env_model] + DEFAULT_MODELS if env_model else list(DEFAULT_MODELS)
        self.client = None
        self.last_error = None
        self.calls = 0
        self.switched_off = False      # fault injection
        self.paused_until = 0.0        # set after a failed call, so later requests don't wait again
        self.on_unavailable = None     # called once per failure, to log the fallback
        if self.api_key and anthropic is not None:
            try:
                self.client = anthropic.Anthropic(api_key=self.api_key, timeout=TIMEOUT_SECONDS, max_retries=0)
            except Exception as e:  # pragma: no cover
                self.last_error = str(e)

    @property
    def enabled(self) -> bool:
        return self.client is not None and not self.switched_off and time.monotonic() >= self.paused_until

    def _create(self, **kw):
        last = None
        for m in list(self.models):
            try:
                self.calls += 1
                r = self.client.messages.create(model=m, **kw)
                if m != self.models[0]:  # remember the model that works
                    self.models.remove(m)
                    self.models.insert(0, m)
                return r
            except Exception as e:
                last = e
                name = type(e).__name__
                if "NotFound" in name or "not_found" in str(e) or "model" in str(e).lower() and "invalid" in str(e).lower():
                    continue  # try the next model name
                break
        self.last_error = f"{type(last).__name__}: {last}" if last else None
        self.paused_until = time.monotonic() + PAUSE_AFTER_FAILURE_SECONDS
        if self.on_unavailable:
            self.on_unavailable()
        return None

    def structured(self, system: str, user: str, tool_name: str, schema: dict, max_tokens: int = 400):
        """Force a tool call so the answer always comes back in a fixed JSON shape."""
        if not self.enabled:
            return None
        t0 = time.time()
        r = self._create(
            max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": user}],
            tools=[{"name": tool_name, "description": "Return the structured result.", "input_schema": schema}],
            tool_choice={"type": "tool", "name": tool_name},
        )
        if r is None:
            return None
        for block in r.content:
            if getattr(block, "type", "") == "tool_use":
                out = dict(block.input)
                out["_latency_s"] = round(time.time() - t0, 2)
                return out
        return None

    def text(self, system: str, user: str, max_tokens: int = 250) -> str | None:
        if not self.enabled:
            return None
        r = self._create(max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": user}])
        if r is None:
            return None
        parts = [b.text for b in r.content if getattr(b, "type", "") == "text"]
        return "".join(parts).strip() or None


def parse_json_loose(s: str):
    try:
        a, b = s.index("{"), s.rindex("}")
        return json.loads(s[a:b + 1])
    except Exception:
        return None
