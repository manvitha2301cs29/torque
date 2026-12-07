"""
Data model for Torque.

TIME: every time is "minutes after 9:00 am". 0 = 9:00, 60 = 10:00, 540 = 18:00 (closing).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

DAY_START = 0
DAY_END = 540  # 6:00 pm


def clock(m: int | float | None) -> str:
    """Minutes after 9:00 -> '10:15 am'."""
    if m is None:
        return "-"
    m = int(round(m))
    h, mm = divmod(9 * 60 + m, 60)
    suffix = "am" if h < 12 else "pm"
    h12 = h if h <= 12 else h - 12
    return f"{h12}:{mm:02d} {suffix}"


# ---------------------------------------------------------------- resources
@dataclass
class Bay:
    id: str
    name: str
    equipment: set[str]
    kind: str = "service"  # "service" or "wash"


@dataclass
class Technician:
    id: str
    name: str
    skills: set[str]
    shift: tuple[int, int] = (DAY_START, DAY_END)
    lunch: tuple[int, int] = (240, 270)
    away: list[tuple[int, int, str]] = field(default_factory=list)  # (start, end, reason)
    # personal speed factor per skill (1.0 = standard time). Learned from finished work.
    speed: dict[str, float] = field(default_factory=dict)

    # today's P50 (actual ÷ standard time) per skill, once enough jobs were timed today
    planned: dict[str, float] = field(default_factory=dict)

    def factor(self, skill: str) -> float:
        return self.speed.get(skill, 1.0)

    def plan_factor(self, skill: str) -> float:
        return self.planned.get(skill, self.factor(skill))


@dataclass
class Tool:
    id: str
    name: str
    count: int


# ---------------------------------------------------------------- work
@dataclass
class Operation:
    id: str
    job_id: str
    name: str
    skill: str
    base_duration: int
    equipment: set[str] = field(default_factory=set)
    needs_bay: bool = True
    tools: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)
    preds: list[str] = field(default_factory=list)
    ready: int = 0                 # earliest start (car arrived, parts available, approval received)
    status: str = "waiting"        # waiting | running | done | cancelled | postponed
    pausable: bool = False         # filler work that can be paused for emergencies
    fixed_bay: Optional[str] = None
    preferred_tech: Optional[str] = None
    pinned: Optional[dict] = None  # {"bay":..., "tech":..., "start":...}
    parts_reserved: bool = False
    paused_from: Optional[dict] = None  # where paused work was running, until it is re-planned
    # execution record
    actual_start: Optional[int] = None
    actual_end: Optional[int] = None
    actual_bay: Optional[str] = None
    actual_tech: Optional[str] = None
    note: str = ""


@dataclass
class Job:
    """One car = one work order (repair order)."""
    id: str
    customer: str
    car: str
    customer_type: str        # waiter | dropoff | fleet | internal
    arrival: int              # booked arrival time
    promised: Optional[int]   # promised ready time (None for internal filler work)
    value: int                # revenue in rupees
    ops: list[str] = field(default_factory=list)
    emergency: bool = False
    status: str = "booked"    # booked | arrived | cancelled | done
    no_show_risk: float = 0.0
    sla_penalty: int = 0
    booking: dict = field(default_factory=dict)  # booking features for the no-show model
    rating: Optional[str] = None                # one-tap "ready on time?" rating


@dataclass
class Assignment:
    bay: Optional[str]
    tech: str
    start: int
    end: int


@dataclass
class Part:
    id: str
    name: str
    stock: int
    vendor_eta: int     # minutes for vendor delivery
    vendor_cost: int    # extra delivery cost in rupees


@dataclass
class Branch:
    id: str
    name: str
    distance_km: float
    travel_min: int
    stock: dict[str, int]
    tools: dict[str, int]
    busy_tools: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
