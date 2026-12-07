"""Map repair orders onto Torque's workshop, and the plan back onto repair-order lines."""
from __future__ import annotations

from ..models import Job, clock
from ..scenario import PRETTY, TEMPLATES, build_scenario, make_ops
from .models import RepairOrder, minutes_after_nine

# Dealer op codes -> Torque operation templates. Real op codes differ per brand and dealer group;
# this table is the one place to adapt them.
OP_CODES = {
    "DIAG": "diagnosis", "PMS": "general_service", "SRV": "general_service", "BRK-PAD": "brake_pads",
    "BRK": "brake_repair", "WPUMP": "water_pump", "HGASKET": "gasket", "AC": "ac_repair", "ALIGN": "alignment",
    "TYRE": "tyres", "BATT": "battery", "EV-CHK": "ev_check", "RT": "road_test", "WASH": "wash",
    "UCP": "used_car_prep", "INSP": "inspection",
}
DEFAULT_TEMPLATE = "inspection"  # unknown op codes are planned as a general inspection, with a warning
PART_HINTS = {"pump": "water_pump", "gasket": "gasket", "pad": "brake_pads", "batt": "battery", "filter": "oil_filter"}


def template_for(op_code: str) -> tuple[str, bool]:
    """(template, known). Codes like "PMS-10K" or "brk-pad-front" match on their known prefix."""
    code = op_code.strip().upper()
    for known in sorted(OP_CODES, key=len, reverse=True):
        if code == known or code.startswith(known + "-"):
            return OP_CODES[known], True
    return DEFAULT_TEMPLATE, False


def import_day(orders: list[RepairOrder]) -> tuple[tuple, dict, list[str]]:
    """Build a workshop day from repair orders.
    Returns (scenario for Engine, {op_id: (ro_number, line_no, op_code)}, warnings)."""
    bays, techs, tools, parts, branches, _, _, tomorrow = build_scenario()
    jobs, ops, lines, warnings = {}, {}, {}, []
    seen = set()
    for ro in orders:
        if ro.ro_number in seen:
            warnings.append(f"{ro.ro_number}: duplicate RO number, skipped")
            continue
        seen.add(ro.ro_number)
        arrival = minutes_after_nine(ro.arrival_time)
        promised = minutes_after_nine(ro.promised_time) if ro.promised_time else None
        steps, codes = [], []
        for line in sorted(ro.lines, key=lambda x: x.line_no):
            tpl, known = template_for(line.op_code)
            if not known:
                warnings.append(f"{ro.ro_number} line {line.line_no}: unknown op code {line.op_code!r}, "
                                f"planned as {PRETTY[tpl].lower()}")
            steps.append(tpl)
            codes.append(line)
        if ro.service_type == "internal":
            promised = None
        value = ro.estimate_amount or 2500 + 15 * sum(TEMPLATES[s][1] for s in steps)
        car = f"{ro.vehicle.make} {ro.vehicle.model}".strip()
        job = Job(ro.ro_number, ro.customer.name, car, ro.service_type, arrival, promised, value)
        job_ops = make_ops(ro.ro_number, steps, ready=arrival, pausable=False)
        for op, line in zip(job_ops, codes):
            op.pausable = ro.service_type == "internal" and op.name == PRETTY["used_car_prep"]
            if line.labor_hours:  # the dealer's flat-rate time replaces our standard time
                op.base_duration = max(5, round(line.labor_hours * 60))
            if line.description:
                op.name = f"{op.name} — {line.description}"[:60]
            for p in line.parts:
                if not p.in_stock:
                    pid = next((v for k, v in PART_HINTS.items() if k in (p.part_no + p.description).lower()), None)
                    if pid and pid in op.parts:
                        parts[pid].stock = 0  # the readiness gate then sends Agent 4 to find it
                    else:
                        warnings.append(f"{ro.ro_number} line {line.line_no}: part {p.part_no} not in stock "
                                        f"(not a part Torque tracks; plan unchanged)")
            ops[op.id] = op
            lines[op.id] = (ro.ro_number, line.line_no, line.op_code)
        job.ops = [o.id for o in job_ops]
        job.booking = {"lead_days": 3, "slot_hour": 9 + arrival // 60, "reminder_confirmed": True, "reschedules": 0}
        jobs[job.id] = job
    return (bays, techs, tools, parts, branches, jobs, ops, tomorrow), lines, warnings


def export_schedule(engine, lines: dict) -> list[dict]:
    """The dispatch plan per repair-order line: technician, bay, start, end, status."""
    out = []
    for oid, (ro, line_no, code) in lines.items():
        op = engine.ops.get(oid)
        if op is None:
            continue
        # a line paused mid-way continues as a new operation: report where the rest is planned
        rest = next((o for o in engine.ops.values() if o.id.startswith(oid + "r") and o.status != "done"), None)
        cur = rest or op
        if cur.status in ("running", "done"):
            start, end = cur.actual_start, cur.actual_end if cur.status == "done" else engine.run_end.get(cur.id)
            tech, bay = cur.actual_tech, cur.actual_bay
        else:
            a = engine.plan.get(cur.id, {})
            start, end, tech, bay = a.get("start"), a.get("end"), a.get("tech"), a.get("bay")
        status = {"waiting": "scheduled" if start is not None else "not today", "running": "in progress",
                  "done": "completed", "cancelled": "cancelled"}[cur.status]
        out.append({"ro_number": ro, "line_no": line_no, "op_code": code, "operation": op.name, "status": status,
                    "technician": engine.techs[tech].name if tech in engine.techs else None,
                    "bay": engine.bays[bay].name if bay in engine.bays else ("Road" if tech else None),
                    "start": clock(start) if start is not None else None,
                    "end": clock(end) if end is not None else None})
    return sorted(out, key=lambda r: (r["ro_number"], r["line_no"]))


def status_changes(before: list[dict], after: list[dict]) -> list[dict]:
    """Lines whose status, technician, bay or times changed: what the dealer system should be told."""
    old = {(r["ro_number"], r["line_no"]): r for r in before}
    keys = ("status", "technician", "bay", "start", "end")
    return [r for r in after if any(old.get((r["ro_number"], r["line_no"]), {}).get(k) != r[k] for k in keys)]
