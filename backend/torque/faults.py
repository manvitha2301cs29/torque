"""
Fault injection for live demos: Claude off, optimizer starved, network drop.

The switches belong to the server, not to one workshop day, so they survive "Reset day".
"""
from __future__ import annotations

import time

MAX_DROP_SECONDS = 120


class Faults:
    def __init__(self):
        self.claude_off = False
        self.solver_starved = False
        self._drop_until = 0.0
        self._restore_unlogged = False

    def seconds_left(self) -> int:
        return max(0, int(self._drop_until - time.monotonic() + 0.999))

    def network_down(self) -> bool:
        return time.monotonic() < self._drop_until

    def drop_network(self, seconds: int):
        seconds = max(0, min(MAX_DROP_SECONDS, seconds))
        self._drop_until = time.monotonic() + seconds
        self._restore_unlogged = True

    def just_restored(self) -> bool:
        """True once after a network drop ends, so it can be logged."""
        if self._restore_unlogged and not self.network_down():
            self._restore_unlogged = False
            return True
        return False

    def restore_pending(self) -> bool:
        return self._restore_unlogged and not self.network_down()

    def view(self) -> dict:
        return {"claude_off": self.claude_off, "solver_starved": self.solver_starved,
                "network_drop_seconds": self.seconds_left()}
