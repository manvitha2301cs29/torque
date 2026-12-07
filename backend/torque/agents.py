"""
Specialist agents.

  Agent 1  Intake            Claude (tool use, structured output) + rule-based fallback
  Agent 3  Technician        live timelines, absences, personal speed learning
  Agent 4  Parts             cheapest source (stock, vendor, nearby branches), evening check
  Agent 5  No-show           logistic regression on booking features only, reminders, standby
  Agent 6  Walk-in triage    hard safety rules + Claude, live quote, elastic buffer
  Agent 8b Communicator      messages only to affected people (Claude-written when available)
  Agent 9  Feedback Router   end-of-day learning, validated on simulated days before going live

Agent 2 (Orchestrator), Agent 7 (Optimizer) and Agent 8a (Guardian) are in engine.py / optimizer.py.
"""
from __future__ import annotations

import copy
import random
import re
from collections import Counter, defaultdict
from typing import Optional

import numpy as np
from pydantic import BaseModel, Field, ValidationError, field_validator

from .models import DAY_END, Job, Operation, clock
from .scenario import make_ops

# ============================================================================ Agent 1 - Intake
EVENT_TYPES = ["part_delay", "no_show", "walk_in", "tech_away", "tech_back", "op_done", "extra_work", "unknown"]


class Event(BaseModel):
    type: str
    customer: Optional[str] = None
    car: Optional[str] = None
    tech: Optional[str] = None
    minutes: Optional[int] = Field(default=None, ge=1, le=480)
    part: Optional[str] = None
    description: Optional[str] = None
    urgent: Optional[bool] = None
    reason: Optional[str] = None
    cost: Optional[int] = Field(default=None, ge=0, le=500000)
    confidence: Optional[float] = None

    @field_validator("type")
    @classmethod
    def known_type(cls, v):
        if v not in EVENT_TYPES:
            raise ValueError("unknown event type")
        return v


INTAKE_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": EVENT_TYPES,
                 "description": "part_delay: a part is missing/late; no_show: customer didn't come; "
                                "walk_in: a new car arrived; tech_away: technician leaving for a while; "
                                "tech_back: technician returned; op_done: work finished; "
                                "extra_work: extra repair found that needs customer approval"},
        "customer": {"type": "string", "description": "customer name if mentioned"},
        "car": {"type": "string", "description": "car model if mentioned"},
        "tech": {"type": "string", "description": "technician name if mentioned"},
        "minutes": {"type": "integer", "description": "duration in minutes (convert hours; 'aadha ghanta' = 30)"},
        "part": {"type": "string", "description": "part name in English, e.g. water pump, gasket, brake pads"},
        "description": {"type": "string", "description": "short English description of the problem or work"},
        "urgent": {"type": "boolean", "description": "true only for safety issues: brakes, steering, smoke, airbag"},
        "reason": {"type": "string", "description": "why a technician is away, e.g. road test, parts run"},
        "cost": {"type": "integer", "description": "price in rupees for extra work if mentioned"},
        "confidence": {"type": "number", "description": "0 to 1"},
    },
    "required": ["type", "confidence"],
}

HOURS_WORDS = {"aadhe ghante": 30, "ek ghante": 60, "aadha ghanta": 30, "half an hour": 30, "half hour": 30, "ek ghanta": 60, "an hour": 60,
               "one hour": 60, "dedh ghanta": 90, "do ghante": 120}
PART_WORDS = {"pump": "water pump", "gasket": "gasket", "pad": "brake pads", "brake pad": "brake pads",
              "battery": "battery", "filter": "oil filter"}
SAFETY_WORDS = ["brake", "steering", "smoke", "fire", "airbag", "fuel leak", "overheat", "won't stop", "not stopping",
                "failed", "fail ho", "band ho", "dhuan", "aag lag"]
BREAKDOWN_WORDS = ["fail", "not stopping", "smoke", "fire", "dhuan", "aag lag"]  # never means "work finished"
BACK_WORDS = ["back", "aa gaya", "aa gayi", "wapas aaya", "wapas aayi", "returned", "wapas"]
AWAY_WORDS = ["away", "road test", "going", "gaya", "gayi", "chali gayi", "ja raha", "ja rahi", "leaving", "parts run",
              "break", "bahar", "doctor", "chutti", "lunch", "khana"]
ARRIVAL_WORDS =["walk-in", "walk in", "new car", "nayi gaadi", "nai gaadi", "new gaadi", "just arrived"]


class IntakeAgent:
    def __init__(self, engine):
        self.e = engine

    def context(self) -> str:
        cars = "; ".join(f"{j.customer} ({j.car})" for j in self.e.jobs.values())
        techs = ", ".join(t.name for t in self.e.techs.values())
        return f"Customers today: {cars}. Technicians: {techs}. Current time: {clock(self.e.now)}."

    def parse(self, text: str) -> dict:
        llm = self.e.llm
        ev, source, latency = None, "rules", None
        if llm and llm.enabled and not self.e.sim:
            out = llm.structured(
                system=("You are the intake agent of a car service workshop in India. Staff write or speak "
                        "short messages in English, Hindi (Devanagari) or Hinglish. Convert each message into one structured event. "
                        "Use names exactly as they appear in the context. " + self.context()),
                user=text, tool_name="workshop_event", schema=INTAKE_SCHEMA)
            if out:
                latency = out.pop("_latency_s", None)
                try:
                    cand = Event(**{k: v for k, v in out.items() if v not in ("", None)})
                    if cand.type != "unknown" and (cand.confidence or 0) >= 0.5:
                        ev, source = cand, "Claude"
                except ValidationError:
                    ev = None
        if ev is None:
            from .lang import normalize
            ev = self.rules(normalize(text))
        d = ev.model_dump(exclude_none=True)
        d["summary"] = self.describe(d)
        who = f"Claude, {latency:.1f} s" if source == "Claude" and latency else source
        self.e.say("A1", f"“{text}” → {d['summary']} ({who})", "intake", {"event": d, "source": source})
        return d

    @staticmethod
    def describe(d: dict) -> str:
        t = d["type"]
        bits = [t.replace("_", " ")]
        for k in ("customer", "car", "tech", "part", "reason"):
            if d.get(k):
                bits.append(f"{k}: {d[k]}")
        if d.get("minutes"):
            bits.append(f"{d['minutes']} min")
        if d.get("urgent"):
            bits.append("URGENT")
        return ", ".join(bits)

    def rules(self, text: str) -> Event:
        s = text.lower()
        minutes = None
        for w, v in HOURS_WORDS.items():
            if w in s:
                minutes = v
        m = re.search(r"(\d+)\s*(min|mins|minute|minutes|m\b)", s)
        if m:
            minutes = int(m.group(1))
        m = re.search(r"(\d+(?:\.\d+)?)\s*(hour|hours|hr|hrs|ghanta|ghante)", s)
        if m:
            minutes = int(float(m.group(1)) * 60)
        customer = next((j.customer for j in self.e.jobs.values()
                         if j.customer.split()[0].lower() in s or j.car.lower() in s), None)
        tech = next((t.name for t in self.e.techs.values() if t.name.split()[0].lower() in s), None)
        part = next((v for k, v in PART_WORDS.items() if k in s), None)
        urgent = any(w in s for w in SAFETY_WORDS)
        cost = None
        m = re.search(r"(?:₹|rs\.?|inr)\s*([\d,]+)", s)
        if m:
            cost = int(m.group(1).replace(",", ""))
        if any(w in s for w in ["no show", "no-show", "didn't come", "did not come", "not coming", "nahi aaya",
                                "nahi aayi", "cancel"]):
            return Event(type="no_show", customer=customer)
        if (part or re.search(r"\bparts?\b", s)) and any(w in s for w in ["missing", "late", "delay", "not available", "nahi hai", "out of stock",
                                          "faulty", "wrong"]):
            return Event(type="part_delay", customer=customer, part=part)
        if any(w in s for w in ["extra", "also need", "found", "additional", "bhi chahiye"]) and customer:
            return Event(type="extra_work", customer=customer, description=text[:60], minutes=minutes or 45, cost=cost)
        if not customer and any(w in s for w in ARRIVAL_WORDS):
            return Event(type="walk_in", description=text, urgent=urgent)
        # "back" first: "aa gayi" (came back) also contains "gayi" (went). But "back in 30 minutes" / "wapas
        # aaunga" says when someone will return, so it belongs to a message about leaving.
        returning_later = re.search(r"\bback (in|by|at|after|around)\b|wapas aa(unga|ungi|yega|yegi|ega|egi)", s)
        if tech and any(w in s for w in BACK_WORDS) and not (returning_later and any(w in s for w in AWAY_WORDS)):
            return Event(type="tech_back", tech=tech)
        if tech and any(w in s for w in AWAY_WORDS):
            reason = ("road test" if "road test" in s else "parts run" if "part" in s else
                      "lunch" if any(w in s for w in ("lunch", "khana")) else "away")
            return Event(type="tech_away", tech=tech, minutes=minutes or 30, reason=reason)
        if (any(w in s for w in ["done", "finished", "complete", "ho gaya", "khatam"])
                and not any(w in s for w in BREAKDOWN_WORDS)):
            return Event(type="op_done", customer=customer)
        if any(w in s for w in ["walk-in", "walk in", "just arrived", "new car", "aaya hai", "came in"]) or urgent:
            return Event(type="walk_in", description=text, urgent=urgent)
        return Event(type="unknown", description=text)


# ============================================================================ Agent 3 - Technician
class TechnicianAgent:
    TYPICAL = {"road test": 25, "parts run": 45, "break": 15, "away": 30}

    def __init__(self, engine):
        self.e = engine

    def estimate(self, tid: str, skill: str) -> dict:
        """P50/P80 of actual ÷ standard time for this technician and skill (log-normal fit or network prior)."""
        from .stats import job_time_quantiles
        ratios = [d["actual"] / d["base"] for d in self.e.feedback["durations"]
                  if d["tech"] == tid and d["skill"] == skill and d["base"] > 0]
        return job_time_quantiles(ratios, self.e.techs[tid].factor(skill))

    def observe(self, tid: str, skill: str):
        """After a job finishes: plan the rest of today with the fitted P50 once there is enough data."""
        est = self.estimate(tid, skill)
        if est["source"] == "local":
            p50 = min(2.0, max(0.5, est["p50"]))
            t = self.e.techs[tid]
            if abs(p50 - t.plan_factor(skill)) >= 0.05 and not self.e.sim:
                self.e.say("A3", f"{t.name} {skill}: {est['n']} jobs timed today — planning at P50 ×{p50:.2f} "
                                 f"(P80 ×{est['p80']:.2f}).", "learn")
            t.planned[skill] = p50

    def spread(self, skill: str) -> float:
        """P80 − P50 (as a share of standard time), averaged over technicians with this skill."""
        vals = [e["p80"] - e["p50"] for e in (self.estimate(t.id, skill) for t in self.e.techs.values()
                                              if skill in t.skills)]
        return sum(vals) / len(vals) if vals else 0.0

    def estimates_view(self, tid: str) -> dict:
        return {s: {k: (round(v, 2) if isinstance(v, float) else v) for k, v in self.estimate(tid, s).items()}
                for s in sorted(self.e.techs[tid].skills)}

    def away(self, tid: Optional[str], minutes: int, reason: str) -> dict:
        if not tid:
            self.e.say("A3", "Which technician? I couldn't match the name.", "warn")
            return {"ok": False}
        t = self.e.techs[tid]
        typical = self.TYPICAL.get(reason, minutes)
        planned = max(minutes, typical)
        buffer = max(5, int(0.2 * planned))  # plan with a safe (P80-style) estimate
        until = min(DAY_END, self.e.now + planned + buffer)
        t.away.append((self.e.now, until, reason))
        self.e.say("A3", f"{t.name} away ({reason}). Said {minutes} min; planning until {clock(until)} "
                         f"(includes a {buffer}-min buffer).", "info")
        running = [o for o in self.e.ops.values() if o.status == "running" and o.actual_tech == tid]
        for o in running:
            rest = self.e.split_running(o.id, f"{t.name} away", ready=self.e.now, keep_tech=True)
            self.e.say("A3", f"{self.e.jobs[o.job_id].car}: '{o.name}' paused. Car moved to parking so the bay "
                             f"is free; remaining {rest.base_duration} min re-planned (prefers {t.name}).", "info")
        return self.e.replan(f"{t.name} away")

    def back(self, tid: Optional[str]) -> dict:
        if not tid:
            return {"ok": False}
        t = self.e.techs[tid]
        changed = False
        new = []
        for s, e, r in t.away:
            if s <= self.e.now < e:
                new.append((s, self.e.now, r))
                changed = True
            else:
                new.append((s, e, r))
        t.away = [(s, e, r) for s, e, r in new if e > s]
        self.e.say("A3", f"{t.name} is back at {clock(self.e.now)}.", "info")
        if changed:
            return self.e.replan(f"{t.name} back early")
        return {"ok": True}


# ============================================================================ Agent 4 - Parts
class PartsAgent:
    RUPEES_PER_KM = 12

    def __init__(self, engine):
        self.e = engine

    def options(self, part_id: str) -> list[dict]:
        p = self.e.parts[part_id]
        out = [{"source": "Vendor delivery", "kind": "vendor", "eta": p.vendor_eta, "cost": p.vendor_cost}]
        for b in self.e.branches.values():
            if b.stock.get(part_id, 0) > 0:
                out.append({"source": b.name, "kind": "branch", "branch": b.id, "eta": b.travel_min + 10,
                            "cost": int(round(b.distance_km * 2 * self.RUPEES_PER_KM))})
        return out

    def handle_missing(self, op_id: Optional[str], reason: str = "reported") -> dict:
        if not op_id:
            self.e.say("A4", "Couldn't find which job needs the part.", "warn")
            return {"ok": False}
        op = self.e.ops[op_id]
        job = self.e.jobs[op.job_id]
        part_id = next((p for p in op.parts if self.e.parts[p].stock <= 0), op.parts[0] if op.parts else None)
        if part_id is None:
            self.e.say("A4", f"'{op.name}' doesn't use parts.", "warn")
            return {"ok": False}
        part = self.e.parts[part_id]
        part.stock = 0 if reason == "reported" else part.stock
        target = op
        if op.status == "running":
            target = self.e.split_running(op.id, f"{part.name} missing", ready=self.e.now, keep_tech=True)
            self.e.say("A4", f"{job.car}: '{op.name}' paused — {part.name} missing. Car moved off the lift; "
                             f"bay freed for other work.", "warn")
        else:
            self.e.say("A4", f"{job.car}: '{op.name}' needs a {part.name} that isn't in stock.", "warn")
        opts = self.options(part_id)
        for o in opts:
            test = copy.deepcopy(target)
            test.ready = self.e.now + o["eta"]
            test.parts_reserved = True
            P = self.e.build_problem(override_ops={test.id: test}, time_limit=0.3)
            res = self.e.solve(P)
            rip = self.e.ripple(res["plan"], {test.id: test})
            o["delay_cost"] = rip["cost_after"]
            o["total"] = o["delay_cost"] + o["cost"]
        best = min(opts, key=lambda o: o["total"])
        table = "; ".join(f"{o['source']}: {o['eta']} min, ₹{o['cost']} transport, delay cost ₹{o['delay_cost']:,}"
                          for o in opts)
        self.e.say("A4", f"Options for {part.name} — {table}. Chosen: {best['source']} "
                         f"(arrives {clock(self.e.now + best['eta'])}).", "decision", {"options": opts})
        if best["kind"] == "branch":
            self.e.branches[best["branch"]].stock[part_id] -= 1
            self.e.communicator.send("branch", best["source"], "Parts desk",
                                     f"Please send 1 × {part.name} to Patna Motors main workshop for {job.car}. "
                                     f"Runner pickup now; needed by {clock(self.e.now + best['eta'])}.")
        else:
            self.e.communicator.send("vendor", "Vendor", "Parts desk",
                                     f"Urgent order: 1 × {part.name} for {job.car}, delivery by "
                                     f"{clock(self.e.now + best['eta'])}.")
        target.ready = self.e.now + best["eta"]
        target.parts_reserved = True
        self.e.feedback["parts_eta"].append({"part": part_id, "source": best["kind"], "promised": best["eta"]})
        return self.e.replan(f"Parts delay on {job.car}")

    def evening_check(self) -> list[dict]:
        need_today = Counter()
        for o in self.e.ops.values():
            if o.status == "waiting" and not o.parts_reserved and self.e.jobs[o.job_id].status != "cancelled":
                need_today.update(o.parts)
        need_tomorrow = Counter()
        for b in self.e.tomorrow:
            need_tomorrow.update(b["parts"])
        orders = []
        for pid, n in need_tomorrow.items():
            free = self.e.parts[pid].stock - need_today[pid]
            if free < n:
                qty = n - max(0, free)
                orders.append({"part": pid, "name": self.e.parts[pid].name, "qty": qty})
        if orders:
            txt = ", ".join(f"{o['qty']} × {o['name']}" for o in orders)
            self.e.say("A4", f"Evening readiness check: tomorrow's bookings need {txt} that we won't have. "
                             f"Ordered overnight so tomorrow starts clean.", "decision", {"orders": orders})
            self.e.communicator.send("vendor", "Vendor", "Parts desk", f"Overnight order for tomorrow: {txt}.")
        else:
            self.e.say("A4", "Evening readiness check: all parts for tomorrow's bookings are in stock.", "info")
        return orders


# ============================================================================ Agent 5 - No-show
FEATURES = ["lead_days", "slot_hour", "reminder_confirmed", "reschedules"]


def synthetic_booking_history(n: int = 800, seed: int = 7):
    """Booking-level history only: no names, phone numbers, addresses or personal traits."""
    rng = np.random.default_rng(seed)
    lead = rng.integers(0, 22, n)
    slot = rng.integers(9, 17, n)
    conf = rng.random(n) < 0.7
    resch = rng.poisson(0.4, n)
    logit = -2.4 + 0.09 * lead + 0.05 * (slot - 9) - 1.5 * conf + 0.7 * resch
    y = rng.random(n) < 1 / (1 + np.exp(-logit))
    X = np.column_stack([lead, slot, conf.astype(int), resch])
    return X, y.astype(int)


class NoShowAgent:
    HISTORY_ROWS = 800

    def __init__(self, engine):
        from . import noshow_model as nm
        self.e = engine
        self.kind = nm.active_kind()
        self.X, self.y = synthetic_booking_history(self.HISTORY_ROWS, nm.SEED)
        self.model, self.scores = nm.initial(self.kind, self.HISTORY_ROWS, nm.SEED)
        self.trained_rows = len(self.y)
        if not engine.sim:
            if nm.wanted_kind() == "xgboost" and self.kind == "logreg":
                engine.say("A5", f"XGBoost isn't available ({nm.XGBOOST_ERROR}) — using logistic regression.", "warn")
            engine.say("A5", f"No-show model: {nm.describe(self.kind, self.scores)}.", "info")

    def report(self) -> dict:
        """For the dashboard: which model is live and how both models scored."""
        return {"model": self.kind, "trained_rows": self.trained_rows, "cross_validation": self.scores}

    @staticmethod
    def vec(b: dict) -> list:
        return [b.get("lead_days", 3), b.get("slot_hour", 9), int(bool(b.get("reminder_confirmed", True))),
                b.get("reschedules", 0)]

    def risk(self, job: Job) -> float:
        if not job.booking:
            return 0.0
        return float(self.model.predict_proba([self.vec(job.booking)])[0, 1])

    def score_bookings(self):
        risky = []
        for j in self.e.jobs.values():
            if j.customer_type == "internal" or not j.booking:
                continue
            j.no_show_risk = self.risk(j)
            if j.no_show_risk >= 0.3:
                risky.append(j)
        for j in risky:
            b = j.booking
            why = []
            if b.get("lead_days", 0) >= 10:
                why.append(f"booked {b['lead_days']} days ahead")
            if not b.get("reminder_confirmed", True):
                why.append("reminder not confirmed")
            if b.get("reschedules", 0):
                why.append(f"{b['reschedules']} reschedule(s)")
            self.e.say("A5", f"Booking for the {j.car} ({clock(j.arrival)}): {round(100 * j.no_show_risk)}% no-show "
                             f"risk from booking history ({', '.join(why) or 'booking pattern'}). Extra reminder "
                             f"sent; standby work ready (used-car preparation).", "decision")
            self.e.communicator.send("customer", j.customer, j.car,
                                     f"Reminder: your {j.car} service is booked for {clock(j.arrival)} today. "
                                     f"Reply YES to confirm or tap to reschedule.", job=j.id, purpose="reminder")

    def handle_no_show(self, jid: Optional[str]) -> dict:
        if not jid:
            self.e.say("A5", "Which booking didn't show up?", "warn")
            return {"ok": False}
        j = self.e.jobs[jid]
        started = any(self.e.ops[o].status in ("running", "done") for o in j.ops)
        if started:
            self.e.say("A5", f"{j.customer}'s car is already in the workshop — not a no-show.", "warn")
            return {"ok": False}
        j.status = "cancelled"
        for oid in j.ops:
            self.e.ops[oid].status = "cancelled"
        self.e.feedback["noshows"].append({"job": jid, "features": self.vec(j.booking), "showed": 0})
        self.e.say("A5", f"No-show: {j.customer} ({j.car}). Freeing the slot; standby work moves in.", "decision")
        before = dict(self.e.plan)
        r = self.e.replan(f"No-show ({j.car})")
        pulled = [oid for oid, a in self.e.plan.items() if oid in before and a["start"] < before[oid]["start"] - 10]
        if pulled:
            names = ", ".join(f"{self.e.jobs[self.e.ops[o].job_id].car} {self.e.ops[o].name}" for o in pulled[:4])
            self.e.say("A5", f"Standby: {len(pulled)} operation(s) pulled forward into the free time — {names}.", "info")
        return r

    def retrain(self, rows: list[dict]) -> dict:
        if not rows:
            return {"rows": 0}
        X = np.vstack([self.X] + [np.array([r["features"]]) for r in rows])
        y = np.concatenate([self.y, np.array([r["showed"] == 0 for r in rows], dtype=int)])
        from . import noshow_model as nm
        self.X, self.y = X, y
        self.model = nm.fit(self.kind, X, y)  # same model type as at the start of the day
        self.trained_rows = len(y)
        return {"rows": len(rows), "total": len(y), "model": self.kind}


# ============================================================================ Agent 6 - Walk-in triage
CATEGORIES = {
    "brakes": ["diagnosis", "brake_repair", "road_test"],
    "ac": ["diagnosis", "ac_repair", "road_test"],
    "battery": ["battery"],
    "tyres": ["tyres", "alignment"],
    "engine": ["diagnosis", "inspection", "road_test"],
    "general": ["diagnosis", "inspection"],
}
KEYWORDS = {
    "brakes": ["brake", "stopping", "pedal"], "ac": ["ac ", "a/c", "air con", "cooling", "ac not", "ac kaam"],
    "battery": ["battery", "won't start", "not starting", "start nahi", "dead"],
    "tyres": ["tyre", "tire", "puncture", "flat"], "engine": ["engine", "overheat", "smoke", "noise", "knock"],
}
# Walk-in arrivals per hour, learned from history (Poisson rate). Updated by Agent 9.
DEFAULT_WALKIN_RATE = {9: 0.3, 10: 0.9, 11: 0.8, 12: 0.5, 13: 0.4, 14: 0.6, 15: 0.6, 16: 0.4, 17: 0.2}


class TriageAgent:
    def __init__(self, engine):
        from .stats import WalkInForecast
        self.e = engine
        self.forecast = WalkInForecast(DEFAULT_WALKIN_RATE)
        self.rate = self.forecast.rates()  # posterior mean walk-ins per hour

    def learn_day(self, counts: dict[int, int]):
        """End of day: Gamma–Poisson update with today's walk-ins per hour (zero counts count too)."""
        self.forecast.observe_day(counts)
        self.rate = self.forecast.rates()

    def classify(self, desc: str) -> tuple[str, bool, str]:
        from .lang import normalize
        s = " " + normalize(desc).lower() + " "  # so the safety rule also reads Hindi
        urgent = any(w in s for w in SAFETY_WORDS)  # hard safety rule: never overridden by the LLM
        cat = next((c for c, ws in KEYWORDS.items() if any(w in s for w in ws)), None)
        source = "rules"
        if cat is None and self.e.llm and self.e.llm.enabled and not self.e.sim:
            out = self.e.llm.structured(
                system="Classify a car problem described by a walk-in customer at an Indian service workshop.",
                user=desc, tool_name="classify",
                schema={"type": "object", "properties": {
                    "category": {"type": "string", "enum": list(CATEGORIES)},
                    "safety_critical": {"type": "boolean"}}, "required": ["category", "safety_critical"]})
            if out and out.get("category") in CATEGORIES:
                cat, source = out["category"], "Claude"
                urgent = urgent or bool(out.get("safety_critical"))
        return cat or "general", urgent, source

    def forecast_buffer(self):
        hours = []
        for h in sorted(self.rate):
            p = self.forecast.chance(h)
            if p >= 0.45:
                hours.append(f"{h % 12 or 12}{'am' if h < 12 else 'pm'} ({round(100 * p)}%)")
        self.e.say("A6", f"Walk-in forecast (Poisson, from history): highest chance at {', '.join(hours)}. "
                         f"Elastic buffer: pausable used-car preparation will absorb emergencies.", "info")

    def buffer_window(self):
        """First block of consecutive hours with >= 50% walk-in chance, as minutes after 9:00."""
        hot = [h for h in sorted(self.rate) if self.forecast.chance(h) >= 0.5]
        if not hot:
            return None
        start = hot[0]
        end = start
        while end + 1 in hot:
            end += 1
        return ((start - 9) * 60, (end + 1 - 9) * 60)

    def buffer_view(self) -> list[dict]:
        out = []
        for h in sorted(self.rate):
            lo, hi = self.forecast.chance_interval(h)
            out.append({"hour": h, "label": f"{h % 12 or 12}{'am' if h < 12 else 'pm'}",
                        "p": round(self.forecast.chance(h), 2), "p_low": round(lo, 2), "p_high": round(hi, 2),
                        "rate": round(self.rate[h], 3)})
        return out

    def _pausable_running(self, needs_lift: bool):
        for o in self.e.ops.values():
            if o.status == "running" and o.pausable and (not needs_lift or (o.actual_bay and "lift" in self.e.bays[o.actual_bay].equipment)):
                return o
        return None

    def quote(self, desc: str, customer: str, car: str, ctype: str = "waiter") -> dict:
        cat, urgent, source = self.classify(desc)
        steps = CATEGORIES[cat]
        jid = self.e.new_id("W")
        ops = make_ops(jid, steps, ready=self.e.now)
        total = sum(o.base_duration for o in ops)
        job = Job(jid, customer, car, ctype, self.e.now, min(DAY_END, self.e.now + total + 60),
                  2500 + 15 * total, emergency=urgent)
        job.ops = [o.id for o in ops]
        extra_ops = {o.id: o for o in ops}
        override, pause, rest_ids = {}, None, {}
        if urgent:
            pause = self._pausable_running(needs_lift=True)
            if pause:
                rest = self._preview_rest(pause)
                rest_ids[pause.id] = rest.id
                extra_ops[rest.id] = rest
                # successors of the paused step wait for the remainder
                for o in self.e.ops.values():
                    if pause.id in o.preds:
                        oc = copy.deepcopy(o)
                        oc.preds = [rest.id if p == pause.id else p for p in oc.preds]
                        override[oc.id] = oc
        mods = {"extra_jobs": {jid: job}, "extra_ops": extra_ops, "override_ops": override}
        if pause:
            mods_problem = dict(mods)
            P = self.e.build_problem(**mods_problem)
            P.running = [r for r in P.running if r["id"] != pause.id]
            res = self.e.solve(P)
        else:
            P = self.e.build_problem(**mods)
            res = self.e.solve(P)
        if res["status"] in ("INFEASIBLE", "MODEL_INVALID", "UNKNOWN"):
            self.e.say("A6", "Couldn't fit this car today.", "warn")
            return {"ok": False}
        plan = res["plan"]
        my = [plan[o] for o in job.ops if o in plan]
        if len(my) < len(job.ops):
            start = finish = None
        else:
            start, finish = min(a["start"] for a in my), max(a["end"] for a in my)
        jobs_all = dict(self.e.jobs)
        jobs_all[jid] = job
        rip = self.e.ripple(plan, extra_ops, jobs_all)
        qid = self.e.new_id("Q")
        q = {"id": qid, "status": "open", "job": jid, "customer": customer, "car": car, "category": cat,
             "urgent": urgent, "classified_by": source, "steps": [o.name for o in ops],
             "start": start, "finish": finish, "start_clock": clock(start), "finish_clock": clock(finish),
             "ripple": rip, "seconds": res.get("seconds"),
             "buffer": ({"car": self.e.jobs[pause.job_id].car, "op": pause.name, "bay": pause.actual_bay}
                        if pause else None)}
        self.e.quotes[qid] = q
        self.e._quote_packages = getattr(self.e, "_quote_packages", {})
        self.e._quote_packages[qid] = {"mods": mods, "result": res, "ripple": rip, "pause": pause.id if pause else None,
                                       "rest_ids": rest_ids, "job": job}
        tag = "URGENT (safety rule)" if urgent else "routine"
        buf = (f" Elastic buffer: pause '{pause.name}' on the {self.e.jobs[pause.job_id].car} in "
               f"{self.e.bays[pause.actual_bay].name}." if pause else "")
        if start is None:
            self.e.say("A6", f"Walk-in ({tag}, {cat}): can't be finished today. Offer a booking tomorrow.", "warn")
        else:
            self.e.say("A6", f"Walk-in {car} ({tag}, {cat}, via {source}): live quote — start {clock(start)}, "
                             f"ready {clock(finish)}. Ripple: {len(rip['delayed'])} customer(s) delayed, cost "
                             f"₹{rip['cost_delta']:+,}.{buf}", "quote", {"quote": qid})
        return q

    def _preview_rest(self, op: Operation) -> Operation:
        remaining = max(5, self.e.run_end[op.id] - self.e.now)
        rest = copy.deepcopy(op)
        rest.id = f"{op.id}r{next(self.e._ids)}"
        rest.status, rest.name = "waiting", f"{op.name} (continue)"
        rest.base_duration = int(round(remaining / self.e.techs[op.actual_tech].plan_factor(op.skill)))
        rest.ready, rest.preds, rest.parts_reserved = self.e.now, [], True
        rest.actual_start = rest.actual_end = rest.actual_bay = rest.actual_tech = None
        rest.preferred_tech = None
        return rest

    def accept(self, qid: str) -> dict:
        q = self.e.quotes.get(qid)
        pkg = getattr(self.e, "_quote_packages", {}).get(qid)
        if not q or not pkg or q["status"] != "open":
            return {"ok": False}
        q["status"] = "accepted"
        job = pkg["job"]
        if q["finish"] is not None:
            job.promised = q["finish"] + (10 if q["urgent"] else 20)
        pause_id, rest_ids = pkg["pause"], pkg["rest_ids"]

        def on_commit():
            if pause_id and self.e.ops[pause_id].status == "running":
                self.e.split_running(pause_id, "paused for emergency", ready=self.e.now, keep_tech=False,
                                     rid=rest_ids[pause_id])
                self.e.say("A6", f"Elastic buffer used: '{self.e.ops[pause_id].name.replace(' (continue)', '')}' on the "
                                 f"{self.e.jobs[self.e.ops[pause_id].job_id].car} paused; bay handed to the emergency.",
                           "decision")
        mods = dict(pkg["mods"])
        mods["extra_ops"] = {k: v for k, v in mods["extra_ops"].items() if k not in rest_ids.values()}
        package = {"reason": f"Walk-in accepted ({q['car']})", "result": pkg["result"], "ripple": pkg["ripple"],
                   "mods": mods, "why": "accepted by manager after live quote", "on_commit": on_commit,
                   "created": self.e.now}
        self.e.feedback["walkins"].append({"t": self.e.now, "hour": 9 + self.e.now // 60, "urgent": q["urgent"]})
        self.e.say("A6", f"Manager accepted the walk-in {q['car']}.", "commit")
        self.e.commit(package)
        self.e.communicator.send("customer", q["customer"], q["car"], self.e.communicator.quote_text(q))
        return {"ok": True}

    def decline(self, qid: str) -> dict:
        q = self.e.quotes.get(qid)
        if not q:
            return {"ok": False}
        q["status"] = "declined"
        self.e.say("A6", f"Walk-in {q['car']} declined; offered a booking for tomorrow.", "info")
        return {"ok": True}


# ============================================================================ Agent 8b - Communicator
class CommunicatorAgent:
    def __init__(self, engine):
        self.e = engine

    def send(self, role: str, to: str, about: str, text: str, job: Optional[str] = None,
             tech: Optional[str] = None, purpose: Optional[str] = None):
        """Every message is shown in the dashboard; the WhatsApp notifier (live server only) may also send it."""
        message = {"t": self.e.now, "time": clock(self.e.now), "role": role, "to": to,
                   "about": about, "channel": "WhatsApp (simulated)", "text": text}
        self.e.messages.append(message)
        notifier = getattr(self.e, "notifier", None)
        if notifier and not self.e.sim:
            notifier.deliver(message, job=job, tech=tech, purpose=purpose)

    def polish(self, draft: str, purpose: str) -> str:
        llm = self.e.llm
        if not (llm and llm.enabled) or self.e.sim:
            return draft
        out = llm.text(system=("You write short, warm WhatsApp messages from an Indian car service centre "
                               "to customers. Keep every fact, time and price exactly. Max 2 sentences. "
                               "No emojis except one at most. Plain English."),
                       user=f"Purpose: {purpose}\nDraft: {draft}", max_tokens=120)
        return out or draft

    def notify_changes(self, old: dict, new: dict, reason: str, rip: dict):
        if not old:
            return
        now = self.e.now
        for tid, t in self.e.techs.items():
            def nxt(plan):
                cand = [(a["start"], oid) for oid, a in plan.items() if a["tech"] == tid and a["start"] >= now
                        and self.e.ops.get(oid) and self.e.ops[oid].status == "waiting"]
                return min(cand) if cand else None
            a, b = nxt(old), nxt(new)
            if b and (not a or a[1] != b[1] or abs(a[0] - b[0]) > 10):
                o = self.e.ops[b[1]]
                where = self.e.bays[new[b[1]]["bay"]].name if new[b[1]]["bay"] else "road"
                self.send("technician", t.name, self.e.jobs[o.job_id].car,
                          f"Next for you: {o.name} on the {self.e.jobs[o.job_id].car}, {where}, at {clock(b[0])}.",
                          tech=tid, purpose="next job")
        for d in rip["delayed"]:
            if d["type"] == "internal" or d["minutes"] < 10:
                continue
            j = self.e.jobs.get(d["job"])
            if not j:
                continue
            draft = f"Hi {j.customer.split()[0]}, a quick update: your {j.car} will now be ready by {d['new_finish']}. Sorry for the change."
            self.send("customer", j.customer, j.car, self.polish(draft, "delay update"), job=j.id, purpose="delay")

    def car_ready(self, job: Job, on_time: bool):
        if job.customer_type == "internal":
            return
        self.send("customer", job.customer, job.car,
                  f"Hi {job.customer.split()[0]}, your {job.car} is ready for pickup. Was it ready on time? 👍 / 👎",
                  job=job.id, purpose="ready")

    def approval_request(self, job: Job, desc: str, minutes: int, cost: int) -> str:
        draft = (f"Hi {job.customer.split()[0]}, while servicing your {job.car} our technician found: {desc}. "
                 f"Fixing it costs ₹{cost:,} and takes about {minutes} minutes. Reply YES to approve or NO to skip.")
        text = self.polish(draft, "ask approval for extra repair (photo attached)")
        self.send("customer", job.customer, job.car, text + " [photo]", job=job.id, purpose="approval")
        return text

    def quote_text(self, q: dict) -> str:
        if q["start"] is None:
            return f"Sorry, we can't finish your {q['car']} today. We can book you first thing tomorrow."
        draft = f"Your {q['car']} is booked in: work starts at {q['start_clock']} and it will be ready by {q['finish_clock']}."
        return self.polish(draft, "walk-in quote")


# ============================================================================ Agent 9 - Feedback Router
class FeedbackRouterAgent:
    """End of day: route each kind of feedback to the agent that owns it.
    Parameter updates go live only if they win (or tie) on simulated days."""

    ALPHA = 0.3      # exponential smoothing for speed learning
    PRIOR_K = 5      # local/global blending: weight on local data = n / (n + K)

    def __init__(self, engine):
        self.e = engine

    def run(self, validate_days: int = 4) -> dict:
        from .scenario import build_scenario
        from .simulate import run_day
        e = self.e
        # the simulated days must have the same team as the live workshop
        built_in = build_scenario()[1]
        added = [{"tech": t.id, "name": t.name, "skills": sorted(t.skills)} for t in e.techs.values()
                 if t.id not in built_in]
        report = []
        e.say("A9", "End of day: collecting feedback — job times, ratings, no-shows, parts, walk-ins, "
                    "manager overrides.", "learn")

        # ---- Agent 3: personal speeds from actual job times (local/global blending)
        obs = defaultdict(list)
        for d in e.feedback["durations"]:
            if d["tech"] in e.techs and d["base"] > 0:
                obs[(d["tech"], d["skill"])].append(d["actual"] / d["base"])
        speed_update = {}
        for (tid, skill), vals in obs.items():
            old = e.techs[tid].factor(skill)
            local = old
            for v in vals:
                local = (1 - self.ALPHA) * local + self.ALPHA * v
            n = len(vals)
            glob = e.network_priors.get(skill, 1.0)
            w = n / (n + self.PRIOR_K)
            blended = round(w * local + (1 - w) * (0.5 * old + 0.5 * glob), 3)
            if abs(blended - old) >= 0.01:
                speed_update[(tid, skill)] = blended
        # ---- Agent 7: weights from ratings + overrides
        weights = dict(e.weights)
        downs = Counter(r["type"] for r in e.feedback["ratings"] if r["rating"] == "down")
        for ctype in ("waiter", "dropoff", "fleet"):
            if downs.get(ctype):
                weights[ctype] = round(min(6.0, weights[ctype] + 0.5 * downs[ctype]), 2)
        rejections = sum(1 for o in e.feedback["overrides"] if o["kind"] == "rejected")
        stability = round(e.stability * (1.25 if rejections >= 1 else 1.0), 2)

        candidate = {"speed": speed_update, "weights": weights, "stability": stability, "efficiency": e.efficiency}
        current = {"speed": {}, "weights": dict(e.weights), "stability": e.stability, "efficiency": e.efficiency}
        has_param_change = bool(speed_update) or weights != e.weights or stability != e.stability
        accepted = False
        score_cur = score_new = None
        if has_param_change:
            e.say("A9", f"Testing proposed updates on {validate_days} simulated days before going live…", "learn")
            def cost(config):
                # repeatable planning: both settings face identical days, so only the settings differ
                return sum(run_day(seed=100 + i, policy="torque", config=config, time_limit=0.25,
                                   extra_techs=added, repeatable=True)["day_cost"] for i in range(validate_days))

            score_cur, score_new = cost(current), cost(candidate)
            accepted = score_new <= score_cur
            if accepted:
                for (tid, skill), f in speed_update.items():
                    e.techs[tid].speed[skill] = f
                e.weights, e.stability = weights, stability
        if speed_update:
            txt = ", ".join(f"{e.techs[t].name} {s}: {f:.2f}" for (t, s), f in list(speed_update.items())[:6])
            report.append({"agent": "3 · Technician", "signal": f"{sum(len(v) for v in obs.values())} actual job times",
                           "update": f"personal speeds → {txt}", "live": accepted})
        if weights != current["weights"]:
            report.append({"agent": "7 · Optimizer", "signal": f"{sum(downs.values())} 'not on time' rating(s)",
                           "update": f"customer weights → {weights}", "live": accepted})
        if stability != current["stability"]:
            report.append({"agent": "7 · Optimizer", "signal": f"{rejections} rejected change(s)",
                           "update": f"stability ×{stability}", "live": accepted})

        # ---- Agent 5: retrain on today's show / no-show outcomes (booking features only)
        rows = list(e.feedback["noshows"])
        for j in e.jobs.values():
            if j.booking and j.status != "cancelled":
                rows.append({"job": j.id, "features": NoShowAgent.vec(j.booking), "showed": 1})
        r = e.noshow.retrain(rows)
        report.append({"agent": "5 · No-show", "signal": f"{r['rows']} booking outcome(s)",
                       "update": f"{'XGBoost' if r.get('model') == 'xgboost' else 'logistic regression'} model retrained on "
                                 f"{r.get('total', '?')} bookings (booking features only)",
                       "live": True})
        # ---- Agent 6: walk-in rate per hour (Poisson, exponential smoothing)
        # a day without walk-ins is evidence too, so the forecast is updated every day
        e.triage.learn_day(Counter(w["hour"] for w in e.feedback["walkins"]))
        report.append({"agent": "6 · Walk-in triage", "signal": f"{len(e.feedback['walkins'])} walk-in(s)",
                       "update": "hourly forecast updated (Gamma–Poisson posterior)", "live": True})
        # ---- Agent 4: parts sources used
        if e.feedback["parts_eta"]:
            report.append({"agent": "4 · Parts", "signal": f"{len(e.feedback['parts_eta'])} parts delay(s)",
                           "update": "source arrival times logged for next estimates", "live": True})
        # ---- Agent 1: intake corrections
        if e.feedback["intake_fixes"]:
            report.append({"agent": "1 · Intake", "signal": f"{len(e.feedback['intake_fixes'])} corrected message(s)",
                           "update": "added as examples for tomorrow", "live": True})
        # ---- Agent 8b: ratings summary
        ups = sum(1 for x in e.feedback["ratings"] if x["rating"] == "up")
        report.append({"agent": "8b · Communicator", "signal": f"{len(e.feedback['ratings'])} rating(s), {ups} 👍",
                       "update": "delay-message timing kept" if ups >= len(e.feedback["ratings"]) / 2 else
                       "send delay updates earlier", "live": True})

        if has_param_change:
            verdict = "went live" if accepted else "rejected (did worse in simulation)"
            e.say("A9", f"Validation: current settings cost ₹{score_cur:,} vs proposed ₹{score_new:,} over "
                        f"{validate_days} simulated days → updates {verdict}.", "learn",
                  {"current": score_cur, "proposed": score_new})
        for item in report:
            e.say("A9", f"→ Agent {item['agent']}: {item['signal']} → {item['update']}"
                        f"{'' if item['live'] else ' (not applied)'}", "learn")
        e.parts_agent.evening_check()
        e.day_closed = True
        return {"report": report, "validated": has_param_change, "accepted": accepted,
                "score_current": score_cur, "score_proposed": score_new}
