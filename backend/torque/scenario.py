"""
The demo workshop: "Patna Motors" service centre, one working day.

Every operation template below says what skill, equipment, tools and parts it needs.
"""
from __future__ import annotations

from .models import Bay, Branch, Job, Operation, Part, Technician, Tool

# ---------------------------------------------------------------- operation templates
# name: (skill, minutes, equipment, needs_bay, tools, parts)
TEMPLATES = {
    "diagnosis":        ("diagnosis", 20,  {"lift"}, True,  ["scanner"], []),
    "general_service":  ("general",   60,  {"lift"}, True,  [], ["oil_filter"]),
    "brake_pads":       ("brakes",    60,  {"lift"}, True,  ["torque_set"], ["brake_pads"]),
    "brake_repair":     ("brakes",    90,  {"lift"}, True,  ["torque_set"], ["brake_pads"]),
    "water_pump":       ("engine",   120,  {"lift"}, True,  ["torque_set"], ["water_pump"]),
    "gasket":           ("engine",   120,  {"lift"}, True,  ["torque_set"], ["gasket"]),
    "ac_repair":        ("ac",        90,  {"ac_machine"}, True, ["ac_recovery"], []),
    "alignment":        ("alignment", 45,  {"alignment"}, True, [], []),
    "tyres":            ("wheels",    40,  {"tyre_machine"}, True, [], []),
    "battery":          ("electrical", 30, set(), True, ["battery_tester"], ["battery"]),
    "ev_check":         ("ev",        60,  {"lift"}, True,  ["ev_kit", "scanner"], []),
    "road_test":        ("road_test", 25,  set(), False, [], []),
    "wash":             ("wash",      20,  {"wash"}, True, [], []),
    "used_car_prep":    ("general",  150,  {"lift"}, True,  [], []),
    "inspection":       ("general",   30,  {"lift"}, True,  [], []),
}

PRETTY = {
    "diagnosis": "Diagnosis", "general_service": "General service", "brake_pads": "Brake pads",
    "brake_repair": "Brake repair", "water_pump": "Water pump replacement", "gasket": "Head gasket",
    "ac_repair": "AC repair", "alignment": "Wheel alignment", "tyres": "Tyre replacement",
    "battery": "Battery replacement", "ev_check": "EV battery check", "road_test": "Road test",
    "wash": "Wash", "used_car_prep": "Used-car preparation", "inspection": "Inspection",
}


def make_ops(job_id: str, steps: list[str], ready: int, pausable: bool = False) -> list[Operation]:
    """Create a chain of operations: each step must come after the previous one."""
    ops: list[Operation] = []
    for i, step in enumerate(steps):
        skill, mins, equip, needs_bay, tools, parts = TEMPLATES[step]
        op = Operation(
            id=f"{job_id}-{i + 1}", job_id=job_id, name=PRETTY[step], skill=skill,
            base_duration=mins, equipment=set(equip), needs_bay=needs_bay,
            tools=list(tools), parts=list(parts), ready=ready, pausable=pausable,
        )
        if ops:
            op.preds = [ops[-1].id]
        ops.append(op)
    return ops


def build_scenario():
    bays = {
        "B1": Bay("B1", "Bay 1", {"lift"}),
        "B2": Bay("B2", "Bay 2", {"lift", "ac_machine"}),
        "B3": Bay("B3", "Bay 3", {"lift"}),
        "B4": Bay("B4", "Bay 4", {"alignment", "tyre_machine"}),
        "W1": Bay("W1", "Wash bay", {"wash"}, kind="wash"),
    }
    techs = {
        "arun":   Technician("arun", "Arun", {"engine", "general", "brakes", "road_test"}, lunch=(240, 270)),
        "suresh": Technician("suresh", "Suresh", {"ac", "electrical", "diagnosis", "ev", "road_test"}, lunch=(270, 300)),
        "deepa":  Technician("deepa", "Deepa", {"general", "electrical", "diagnosis", "road_test"}, lunch=(240, 270)),
        "rahul":  Technician("rahul", "Rahul", {"brakes", "wheels", "alignment", "general", "diagnosis", "road_test"}, lunch=(270, 300)),
        "manoj":  Technician("manoj", "Manoj (valet)", {"wash"}, lunch=(255, 285)),
    }
    # learned personal speeds (from past jobs): Arun is fast on engines, Rahul slower on brakes
    techs["arun"].speed = {"engine": 0.85, "brakes": 1.0}
    techs["rahul"].speed = {"brakes": 1.15, "general": 1.0}
    techs["deepa"].speed = {"general": 0.9}

    tools = {
        "scanner": Tool("scanner", "Diagnostic scanner", 2),
        "torque_set": Tool("torque_set", "Torque wrench set", 2),
        "ac_recovery": Tool("ac_recovery", "AC refrigerant recovery unit", 1),
        "ev_kit": Tool("ev_kit", "EV high-voltage safety kit", 1),
        "battery_tester": Tool("battery_tester", "Battery tester", 1),
    }
    parts = {
        "oil_filter": Part("oil_filter", "Oil filter", 12, 120, 0),
        "brake_pads": Part("brake_pads", "Brake pad set", 6, 180, 150),
        "water_pump": Part("water_pump", "Water pump", 1, 240, 300),
        "gasket": Part("gasket", "Head gasket", 2, 240, 300),
        "battery": Part("battery", "Battery 12V", 3, 120, 100),
    }
    branches = {
        "kankarbagh": Branch("kankarbagh", "Kankarbagh branch", 8, 25,
                             stock={"water_pump": 2, "brake_pads": 4, "gasket": 0},
                             tools={"ac_recovery": 1, "ev_kit": 0, "scanner": 1}),
        "danapur": Branch("danapur", "Danapur branch", 15, 40,
                          stock={"water_pump": 1, "brake_pads": 2, "gasket": 1},
                          tools={"ac_recovery": 1, "ev_kit": 1, "scanner": 1}),
    }

    jobs: dict[str, Job] = {}
    ops: dict[str, Operation] = {}

    def add(job: Job, steps: list[str], pausable_steps: tuple = ()):
        o = make_ops(job.id, steps, ready=job.arrival)
        for x, step in zip(o, steps):
            x.pausable = step in pausable_steps
        job.ops = [x.id for x in o]
        jobs[job.id] = job
        for x in o:
            ops[x.id] = x

    # An 8-car day with 30 operations (matches the deck: "8-car day, about 30 operations").
    # id, customer, car, type, arrival, promised, value
    add(Job("C1", "Ravi", "Swift", "dropoff", 0, 360, 9000), ["diagnosis", "water_pump", "road_test", "wash"])
    add(Job("C2", "Meena", "i20", "dropoff", 30, 330, 6000), ["diagnosis", "ac_repair", "road_test", "wash"])
    add(Job("C3", "Kiran", "Creta", "waiter", 0, 180, 4500), ["general_service", "battery", "road_test", "wash"])
    add(Job("C4", "Anil", "Nexon", "waiter", 0, 150, 4000), ["brake_pads", "road_test", "wash"])
    add(Job("C5", "Pooja", "Baleno", "dropoff", 0, 420, 5500), ["general_service", "tyres", "alignment", "wash"])
    add(Job("C6", "Vikram", "City", "dropoff", 60, 480, 7000), ["diagnosis", "ac_repair", "road_test", "wash"])
    add(Job("C7", "Rohit (fleet)", "Brezza", "fleet", 0, 450, 12000, sla_penalty=5000), ["diagnosis", "gasket", "road_test", "wash"])
    # internal used-car preparation: no customer waiting; the prep step is pausable (elastic buffer)
    add(Job("C8", "Used-car stock", "Dzire (resale)", "internal", 0, None, 1500), ["inspection", "used_car_prep", "wash"],
        pausable_steps=("used_car_prep",))

    # booking features used by the no-show model (booking history only, never who the customer is)
    booking = {
        "C1": dict(lead_days=2, slot_hour=9, reminder_confirmed=True, reschedules=0),
        "C2": dict(lead_days=14, slot_hour=9, reminder_confirmed=False, reschedules=2),
        "C3": dict(lead_days=1, slot_hour=9, reminder_confirmed=True, reschedules=0),
        "C4": dict(lead_days=3, slot_hour=9, reminder_confirmed=True, reschedules=0),
        "C5": dict(lead_days=5, slot_hour=9, reminder_confirmed=True, reschedules=1),
        "C6": dict(lead_days=10, slot_hour=10, reminder_confirmed=False, reschedules=1),
        "C7": dict(lead_days=7, slot_hour=9, reminder_confirmed=True, reschedules=0),
    }
    for jid, feats in booking.items():
        jobs[jid].booking = feats

    # tomorrow's bookings, used by the evening readiness check (parts needed)
    tomorrow = [
        {"customer_ref": "T1", "car": "Ertiga", "parts": ["brake_pads", "brake_pads"]},
        {"customer_ref": "T2", "car": "Seltos", "parts": ["water_pump"]},
        {"customer_ref": "T3", "car": "Polo", "parts": ["gasket", "oil_filter"]},
        {"customer_ref": "T4", "car": "Kwid", "parts": ["battery", "oil_filter"]},
    ]

    return bays, techs, tools, parts, branches, jobs, ops, tomorrow
