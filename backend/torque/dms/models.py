"""Repair orders as a dealer system would send them (illustrative fields)."""
from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

CLOCK = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def minutes_after_nine(value: str) -> int:
    """"10:30" -> 90. Torque's clock is minutes after 9:00 am."""
    h, m = map(int, CLOCK.match(value).groups())
    return (h - 9) * 60 + m


class Customer(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    phone: Optional[str] = Field(default=None, max_length=20)


class Vehicle(BaseModel):
    make: str = Field(max_length=30)
    model: str = Field(max_length=30)
    reg_no: Optional[str] = Field(default=None, max_length=20)
    vin: Optional[str] = Field(default=None, max_length=17)


class PartLine(BaseModel):
    part_no: str = Field(max_length=40)
    description: str = Field(default="", max_length=80)
    qty: int = Field(default=1, ge=1, le=50)
    in_stock: bool = True


class ROLine(BaseModel):
    line_no: int = Field(ge=1)
    op_code: str = Field(max_length=20)
    description: str = Field(default="", max_length=120)
    labor_hours: Optional[float] = Field(default=None, gt=0, le=12)  # flat-rate hours; overrides our standard time
    parts: list[PartLine] = Field(default_factory=list)


class RepairOrder(BaseModel):
    ro_number: str = Field(pattern=r"^[A-Za-z0-9\-]{1,20}$")
    customer: Customer
    vehicle: Vehicle
    service_type: Literal["waiter", "dropoff", "fleet", "internal"] = "dropoff"
    arrival_time: str = "09:00"
    promised_time: Optional[str] = None
    estimate_amount: int = Field(default=0, ge=0, le=10_000_000)  # rupees
    lines: list[ROLine] = Field(min_length=1, max_length=20)

    @field_validator("arrival_time", "promised_time")
    @classmethod
    def clock_time(cls, v):
        if v is not None:
            if not CLOCK.match(v):
                raise ValueError("use HH:MM, 24-hour")
            if not 0 <= minutes_after_nine(v) <= 540:
                raise ValueError("must be between 09:00 and 18:00")
        return v
