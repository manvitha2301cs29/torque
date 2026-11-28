"""Torque: workshop appointment and dispatch orchestrator."""
from .speed import keep_full_speed

FULL_SPEED = keep_full_speed()  # before any planning, for the server, tests and command-line tools
