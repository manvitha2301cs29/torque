"""
The Torque engine: live workshop state, clock, execution, re-planning.

Agent 2 (Orchestrator) lives here: every event goes through `handle()`,
which routes it to the specialist agents, then the optimizer (Agent 7),
then the Guardian (Agent 8a) and the Communicator (Agent 8b).
"""
from __future__ import annotations

import copy
import itertools
import os
import random
import time
from typing import Optional

from . import optimizer as opt
from .baselines import greedy
from .changes import plan_changes
from .models import DAY_END, Job, Operation, Technician, clock
from .scenario import TEMPLATES, build_scenario, make_ops

CHANGE_HISTORY = 10  # re-plans kept for the "What changed" list
CARRY_OVER_COST = 6000  # reporting: a customer car not finished today (goodwill + parking + rework of tomorrow)

AGENT_NAMES = {
    "A1": "1 · Intake", "A2": "2 · Orchestrator", "A3": "3 · Technician", "A4": "4 · Parts",
    "A5": "5 · No-show", "A6": "6 · Walk-in triage", "A7": "7 · Optimizer", "A8a": "8a · Guardian",
    "A8b": "8b · Communicator", "A9": "9 · Feedback Router", "GATE": "Readiness gate", "WD": "Deadlock watchdog",
    "SYS": "System", "DMS": "Dealer system", "IDEAS": "Ideas (Claude → CP-SAT)",
}


def repeatable_setting() -> bool:
    return os.getenv("TORQUE_REPEATABLE", "").lower() in ("1", "true", "yes")


class Engine:
    def __init__(self, policy: str = "torque", llm=None, sim: bool = False, seed: int = 0,
                 time_limit: float = 0.35, store=None, network_priors: Optional[dict] = None,
                 config: Optional[dict] = None, true_speed: Optional[dict] = None, noise: bool = False,
                 extra_techs: Optional[list] = None, repeatable: Optional[bool] = None, starved: bool = False,
                 scenario: Optional[tuple] = None):
        (self.bays, self.techs, self.tools, self.parts, self.branches,
         self.jobs, self.ops, self.tomorrow) = scenario or build_scenario()  # scenario: bigger test days
        for t in extra_techs or []:
            if t["tech"] not in self.techs:
                self.add_technician(t["tech"], t["name"], t["skills"])
        self.policy = policy          # torque | flat | fcfs | edd
        self.sim = sim                # simulation mode: random actual durations, auto-approve
        self.noise = noise            # demo mode with realistic (varying) job times
        self.seed = seed
        self.starved = starved  # fault injection: the optimizer gets no time
        # same inputs -> same plan (tests, stage demo); off by default, the original parallel search
        self.repeatable = repeatable_setting() if repeatable is None else repeatable
        self.time_limit = time_limit
        self.llm = llm
        self.store = store            # SQLite store (optional)
        self.now = 0
        self.plan: dict[str, dict] = {}
        self.plan_version = 0
        # previous plan vs current plan: the latest comparison, and recent ones that moved something
        self.changes: dict = {"version": 0, "t": 0, "clock": clock(0), "reason": "", "items": []}
        self.change_history: list[dict] = []
        self.run_end: dict[str, int] = {}
        self.tool_locks: dict[str, list[str]] = {}
        self.log: list[dict] = []
        self.messages: list[dict] = []
        self.pending: Optional[dict] = None
        self.quotes: dict[str, dict] = {}
        self.approvals: dict[str, dict] = {}
        self.solve_times: list[float] = []
        self.weights = dict(opt.TYPE_WEIGHT)
        self.stability = 1.0
        self.efficiency = dict(opt.EFFICIENCY)
        self.true_speed: dict[tuple, float] = {}  # simulation only: real speeds the agents must learn
        self.feedback = {k: [] for k in ("durations", "ratings", "overrides", "noshows", "parts_eta",
                                         "walkins", "intake_fixes")}
        self.network_priors = network_priors or {}
        self._ids = itertools.count(1)
        self.day_closed = False
        self._quote_packages: dict = {}
        self.last_unplanned: set = set()
        self.ideas: dict[str, dict] = {}  # last checked "Ask for ideas" suggestions, by id
        if true_speed:
            self.true_speed = dict(true_speed)
        if config:
            for (tid, skill), f in (config.get("speed") or {}).items():
                self.techs[tid].speed[skill] = f
            if config.get("weights"):
                self.weights = dict(config["weights"])
            if config.get("stability"):
                self.stability = config["stability"]
            if config.get("efficiency"):
                self.efficiency = dict(config["efficiency"])

        from .agents import (CommunicatorAgent, FeedbackRouterAgent, IntakeAgent, NoShowAgent,
                             PartsAgent, TechnicianAgent, TriageAgent)
        self.intake = IntakeAgent(self)
        self.technician = TechnicianAgent(self)
        self.parts_agent = PartsAgent(self)
        self.noshow = NoShowAgent(self)
        self.triage = TriageAgent(self)
        self.communicator = CommunicatorAgent(self)
        self.feedback_router = FeedbackRouterAgent(self)

        self.say("SYS", f"Workshop loaded: {len(self.jobs)} cars, {len(self.ops)} operations, "
                        f"{len([b for b in self.bays.values()])} bays, {len(self.techs)} technicians.")
        self.noshow.score_bookings()
        self.triage.forecast_buffer()
        self.replan("Morning plan", force=True)

    def add_technician(self, tid: str, name: str, skills: list):
        lunch = (240, 270) if len(self.techs) % 2 else (270, 300)
        self.techs[tid] = Technician(tid, name, set(skills), lunch=lunch)

    # ------------------------------------------------------------------ logging
    def say(self, agent: str, text: str, kind: str = "info", data: Optional[dict] = None):
        entry = {"t": self.now, "time": clock(self.now), "agent": agent, "agent_name": AGENT_NAMES.get(agent, agent),
                 "text": text, "kind": kind}
        if data:
            entry["data"] = data
        self.log.append(entry)
        if self.store:
            self.store.log_event(entry)

    def new_id(self, prefix: str) -> str:
        return f"{prefix}{next(self._ids)}"

    # ------------------------------------------------------------------ helpers
    def op_duration(self, op: Operation, tech_id: str) -> int:
        return max(5, int(round(op.base_duration * self.techs[tech_id].plan_factor(op.skill))))

    def job_ops(self, jid: str) -> list[Operation]:
        return [self.ops[o] for o in self.jobs[jid].ops if o in self.ops]

    def active_jobs(self) -> list[Job]:
        return [j for j in self.jobs.values() if j.status != "cancelled"]

    def tech_blocks(self, tid: str) -> list[tuple[int, int]]:
        t = self.techs[tid]
        run_end = max([self.run_end.get(o.id, 0) for o in self.ops.values()
                       if o.status == "running" and o.actual_tech == tid] + [t.shift[1]])
        blocks = [tuple(t.lunch), (0, t.shift[0]), (run_end, 10_000)]
        blocks += [(s, e) for s, e, _ in t.away]
        return [b for b in blocks if b[1] > b[0]]

    def _shift_lunches(self, running: list):
        """If work overruns into a technician's lunch, lunch moves to right after that work."""
        for r in running:
            t = self.techs[r["tech"]]
            ls, le = t.lunch
            if ls < r["end"] and r["start"] < le and ls >= self.now - 1:
                dur = le - ls
                new = (r["end"], min(DAY_END, r["end"] + dur))
                if new != t.lunch:
                    t.lunch = new
                    if not self.sim:
                        self.say("A3", f"{t.name}'s lunch moved to {clock(new[0])} (finishing current work first).", "info")

    def tech_available_now(self, tid: str) -> bool:
        return not any(s <= self.now < e for s, e in self.tech_blocks(tid))

    # ------------------------------------------------------------------ build the optimization problem
    def build_problem(self, extra_jobs: Optional[dict] = None, extra_ops: Optional[dict] = None,
                      override_ops: Optional[dict] = None, drop_jobs: Optional[set] = None,
                      time_limit: Optional[float] = None) -> opt.Problem:
        ops = dict(self.ops)
        jobs = dict(self.jobs)
        if extra_jobs:
            jobs.update(extra_jobs)
        if extra_ops:
            ops.update(extra_ops)
        if override_ops:
            ops.update(override_ops)
        drop_jobs = drop_jobs or set()

        waiting = [o for o in ops.values() if o.status == "waiting" and jobs[o.job_id].status != "cancelled"
                   and o.job_id not in drop_jobs]
        wait_ids = {o.id for o in waiting}
        pops = []
        for o in waiting:
            earliest = max(self.now, o.ready)
            preds = []
            for p in o.preds:
                po = ops.get(p)
                if po is None:
                    continue
                if po.id in wait_ids:
                    preds.append(p)
                elif po.status == "running":
                    earliest = max(earliest, self.run_end.get(po.id, self.now))
                elif po.status in ("cancelled",):
                    continue
            old = self.plan.get(o.id)
            freeze = old if (old and self.now <= old["start"] < self.now + 15 and self.policy != "fcfs") else None
            pops.append(opt.ProblemOp(
                id=o.id, job=o.job_id, skill=o.skill, base=o.base_duration, equipment=o.equipment,
                needs_bay=o.needs_bay, tools=o.tools, preds=preds, earliest=earliest,
                fixed_bay=o.fixed_bay, preferred_tech=o.preferred_tech, pin=o.pinned, freeze=freeze,
                pausable=o.pausable))
        running = []
        for o in ops.values():
            if o.status == "running":
                running.append({"id": o.id, "job": o.job_id, "bay": o.actual_bay, "tech": o.actual_tech,
                                "start": o.actual_start, "end": max(self.run_end.get(o.id, self.now), self.now + 1),
                                "tools": o.tools})
        jinfo = {}
        for j in jobs.values():
            if j.status == "cancelled" or j.id in drop_jobs:
                continue
            known = 0
            for oid in j.ops:
                o = ops.get(oid)
                if not o:
                    continue
                if o.status == "done" and o.actual_end is not None:
                    known = max(known, o.actual_end)
                elif o.status == "running":
                    known = max(known, self.run_end.get(o.id, self.now))
            # P80 − P50 of the work still to do: the safety margin the optimizer keeps for risky customers
            margin = sum(self.technician.spread(o.skill) * o.base_duration for o in waiting if o.job_id == j.id)
            jinfo[j.id] = {"promised": j.promised, "type": j.customer_type, "sla": j.sla_penalty,
                           "emergency": j.emergency, "arrival": j.arrival, "value": j.value, "known_end": known,
                           "margin": int(round(margin))}
        self._shift_lunches(running)
        worked = {}  # minutes each technician has already done today (finished or running work)
        for o in self.ops.values():
            if o.status in ("done", "running") and o.actual_tech and o.actual_start is not None:
                end = o.actual_end if o.status == "done" else self.run_end.get(o.id, self.now)
                worked[o.actual_tech] = worked.get(o.actual_tech, 0) + max(0, (end or 0) - o.actual_start)
        techs = [{"id": t.id, "skills": t.skills, "blocks": self.tech_blocks(t.id), "factor": {**t.speed, **t.planned},
                  "worked": worked.get(t.id, 0)}
                 for t in self.techs.values()]
        bays = [{"id": b.id, "equipment": b.equipment, "kind": b.kind} for b in self.bays.values()]
        tools = {k: v.count for k, v in self.tools.items()}
        return opt.Problem(now=self.now, horizon=DAY_END, bays=bays, techs=techs, tools=tools, ops=pops,
                           running=running, jobs=jinfo,
                           old_plan={k: v for k, v in self.plan.items() if k in wait_ids},
                           time_limit=time_limit or self.time_limit,
                           mode="flat" if self.policy == "flat" else "lexi",
                           weights=self.weights, stability=self.stability, repeatable=self.repeatable,
                           efficiency=self.efficiency,
                           starved=self.starved,
                           buffer_window=self.triage.buffer_window() if hasattr(self, "triage") else None)

    def solve(self, P: opt.Problem) -> dict:
        if self.policy in ("fcfs", "edd"):
            return greedy(P, self.policy)
        res = opt.solve(P)
        if res["status"] in ("INFEASIBLE", "MODEL_INVALID", "UNKNOWN"):
            # safety net: never leave the workshop without a plan
            fb = greedy(P, "edd")
            fb["status"] = "FALLBACK-EDD"
            fb["fallback"] = True
            fb["seconds"] = res.get("seconds", 0)
            why = "optimizer timed out" if res["status"] == "UNKNOWN" else "optimizer found no plan meeting every rule"
            text = f"Fallback plan used — {why} (earliest-due-date rule)."
            if not self.sim and not (self.log and self.log[-1]["text"] == text):
                self.say("A7", text, "warn")
            return fb
        return res

    # ------------------------------------------------------------------ projections + ripple (Agent 8a)
    def projected_finish(self, plan: dict, extra_ops: Optional[dict] = None,
                         jobs: Optional[dict] = None, known_unplanned: Optional[set] = None) -> dict[str, Optional[int]]:
        """known_unplanned: for an OLD plan, only these waiting ops count as 'unfinished';
        ops created after that plan (walk-ins, remainders of paused work) are simply ignored."""
        ops = dict(self.ops)
        if extra_ops:
            ops.update(extra_ops)
        jobs = jobs or self.jobs
        out = {}
        for j in jobs.values():
            if j.status == "cancelled":
                continue
            end, missing = 0, False
            for oid in j.ops:
                o = ops.get(oid)
                if not o or o.status == "cancelled":
                    continue
                if o.status == "done":
                    end = max(end, o.actual_end or 0)
                elif o.status == "running":
                    end = max(end, self.run_end.get(o.id, self.now))
                elif oid in plan:
                    end = max(end, plan[oid]["end"])
                elif known_unplanned is None or oid in known_unplanned:
                    missing = True
            out[j.id] = None if missing else (end or None)
        return out

    def ripple(self, new_plan: dict, extra_ops: Optional[dict] = None, jobs: Optional[dict] = None) -> dict:
        jobs = jobs or self.jobs
        old_f = self.projected_finish(self.plan, extra_ops, jobs, known_unplanned=self.last_unplanned)
        new_f = self.projected_finish(new_plan, extra_ops, jobs)
        delayed, newly_late, postponed = [], [], []
        cost_old = cost_new = 0
        for jid, nf in new_f.items():
            j = jobs[jid]
            of = old_f.get(jid)
            if jid not in old_f or (of is None and not any(o in self.last_unplanned for o in j.ops)):
                # brand-new car (e.g. walk-in being quoted): compare only cars that existed before
                if nf is not None and j.promised is not None and j.customer_type != "internal":
                    cost_new += opt.lateness_cost(nf - j.promised, j.customer_type, 0)
                    cost_old += opt.lateness_cost(nf - j.promised, j.customer_type, 0)
                continue
            if j.promised is not None and j.customer_type != "internal":
                # count both plans the same way (unfinished = carry-over cost) so the delta is honest
                cost_old += (opt.lateness_cost(of - j.promised, j.customer_type, 0) if of is not None
                             else CARRY_OVER_COST)
                cost_new += (opt.lateness_cost(nf - j.promised, j.customer_type, 0) if nf is not None
                             else CARRY_OVER_COST)
            if nf is None and of is not None and j.customer_type != "internal":
                postponed.append({"job": jid, "customer": j.customer})
            elif nf is not None and of is not None and nf > of + 5:
                d = {"job": jid, "customer": j.customer, "car": j.car, "minutes": nf - of,
                     "new_finish": clock(nf), "type": j.customer_type}
                delayed.append(d)
                if j.promised is not None and of <= j.promised < nf:
                    newly_late.append(d)
        moved = reassigned = 0
        for oid, a in new_plan.items():
            b = self.plan.get(oid)
            if not b:
                continue
            if abs(a["start"] - b["start"]) > 15:
                moved += 1
            if a["tech"] != b["tech"]:
                reassigned += 1
        return {"delayed": delayed, "newly_late": newly_late, "postponed": postponed,
                "ops_moved": moved, "techs_reassigned": reassigned,
                "cost_before": int(cost_old), "cost_after": int(cost_new), "cost_delta": int(cost_new - cost_old)}

    def guardian_check(self, rip: dict) -> tuple[bool, str]:
        """Agent 8a: big changes need the manager's approval."""
        if self.sim:
            return False, "auto (simulation)"
        if rip["postponed"]:
            return True, f"{len(rip['postponed'])} customer job(s) would move to tomorrow"
        big_late = [d for d in rip["newly_late"] if d["minutes"] > 15]
        if big_late:
            return True, f"{len(big_late)} customer(s) would become late by more than 15 min"
        if rip["ops_moved"] >= 5:
            return True, f"{rip['ops_moved']} operations would move by more than 15 min"
        return False, "routine change"

    # ------------------------------------------------------------------ re-plan + commit
    def replan(self, reason: str, force: bool = False, auto: bool = False, **mods) -> dict:
        """force: commit without any check (morning plan). auto: routine operational re-plan,
        committed without manager approval but still logged with its ripple score."""
        P = self.build_problem(**mods)
        res = self.solve(P)
        self.solve_times.append(res.get("seconds", 0.0))
        n_ops = len(P.ops)
        if res["status"] in ("INFEASIBLE", "MODEL_INVALID", "UNKNOWN"):
            self.say("A7", f"No valid plan found ({res['status']}). Keeping the current plan.", "warn")
            return {"committed": False, "result": res}
        if res.get("kept_rule_plan"):
            self.say("A7", "Optimizer ran out of time before beating the earliest-due-date plan, so that plan is "
                           "kept (never worse than the rule).", "info")
        self.say("A7", f"{reason}: re-planned {n_ops} waiting operations across "
                       f"{len(set(o.job for o in P.ops))} cars in {res.get('seconds', 0):.2f} s "
                       f"({res['status'].lower()}).", "plan",
                 {"seconds": res.get("seconds"), "levels": res.get("levels"), "ops": n_ops})
        rip = self.ripple(res["plan"], mods.get("extra_ops"), self._jobs_with(mods.get("extra_jobs")))
        if force:
            needs, why = False, "morning plan"
        elif auto and not res.get("fallback"):  # a fallback plan is always checked by the Guardian
            needs, why = False, "routine operational change"
        else:
            needs, why = self.guardian_check(rip)
        package = {"reason": reason, "result": res, "ripple": rip, "mods": mods, "why": why,
                   "created": self.now, "version": self.plan_version}
        if needs:
            self.pending = package
            self.say("A8a", f"Approval needed: {why}. Ripple: {len(rip['delayed'])} customer(s) delayed, "
                            f"cost change ₹{rip['cost_delta']:+,}.", "approval", {"ripple": rip})
            return {"committed": False, "pending": True, "ripple": rip, "result": res}
        self.commit(package)
        return {"committed": True, "ripple": rip, "result": res}

    def _jobs_with(self, extra_jobs):
        if not extra_jobs:
            return self.jobs
        j = dict(self.jobs)
        j.update(extra_jobs)
        return j

    def commit(self, package: dict):
        res, rip = package["result"], package["ripple"]
        if self.pending is not None and self.pending is not package:
            self.pending = None  # a newer plan replaces any change still waiting for approval
        old_plan = self.plan
        mods = package.get("mods") or {}
        for j in (mods.get("extra_jobs") or {}).values():
            self.jobs[j.id] = j
        for o in (mods.get("extra_ops") or {}).values():
            self.ops[o.id] = o
        for o in (mods.get("override_ops") or {}).values():
            self.ops[o.id] = o
        if package.get("on_commit"):
            package["on_commit"]()
        self.plan = res["plan"]
        self.plan_version += 1
        self._record_changes(old_plan, package["reason"])
        self.last_unplanned = {o.id for o in self.ops.values() if o.status == "waiting" and o.id not in self.plan}
        if rip["postponed"]:
            for p in rip["postponed"]:
                self.say("A8a", f"{p['customer']}'s car can't be finished today; moved to tomorrow.", "warn")
        if self.plan_version > 1:
            summary = (f"Plan v{self.plan_version} live. Ripple: {len(rip['delayed'])} customer(s) delayed, "
                       f"{rip['techs_reassigned']} reassignment(s), cost change ₹{rip['cost_delta']:+,}.")
            self.say("A8a", summary, "commit", {"ripple": rip})
        self.communicator.notify_changes(old_plan, self.plan, package["reason"], rip)
        if self.store:
            self.store.save_plan(self.plan_version, self.now, self.plan)

    def _record_changes(self, previous_plan: dict, reason: str):
        self.changes = {"version": self.plan_version, "t": self.now, "clock": clock(self.now), "reason": reason,
                        "items": plan_changes(self, previous_plan)}
        for oid in self.plan:
            self.ops[oid].paused_from = None  # now it has a planned position to compare with
        if self.changes["items"]:
            self.change_history = [self.changes] + self.change_history[:CHANGE_HISTORY - 1]

    def approve_pending(self) -> bool:
        if not self.pending:
            return False
        pkg, self.pending = self.pending, None
        self.say("A8a", "Manager approved the change.", "commit")
        self.feedback["overrides"].append({"t": self.now, "kind": "approved", "reason": pkg["reason"]})
        self.commit(pkg)
        return True

    def reject_pending(self) -> bool:
        if not self.pending:
            return False
        pkg, self.pending = self.pending, None
        self.feedback["overrides"].append({"t": self.now, "kind": "rejected", "reason": pkg["reason"],
                                           "ops_moved": pkg["ripple"]["ops_moved"]})
        self.say("A8a", "Manager rejected the change. Keeping the current plan.", "warn")
        return True

    # ------------------------------------------------------------------ readiness gate + execution
    def gate(self, op: Operation, a: dict) -> list[str]:
        missing = []
        for p in op.preds:
            po = self.ops.get(p)
            if po and po.status not in ("done", "cancelled"):
                missing.append(f"previous step '{po.name}' not done")
        if a.get("bay"):
            busy = [o for o in self.ops.values() if o.status == "running" and o.actual_bay == a["bay"]]
            if busy:
                missing.append(f"{self.bays[a['bay']].name} still occupied")
        if not self.tech_available_now(a["tech"]):
            missing.append(f"{self.techs[a['tech']].name} not available")
        if any(o.status == "running" and o.actual_tech == a["tech"] for o in self.ops.values()):
            missing.append(f"{self.techs[a['tech']].name} busy on another job")
        for tl in op.tools:
            in_use = sum(1 for o in self.ops.values() if o.status == "running" and tl in o.tools)
            if in_use >= self.tools[tl].count:
                missing.append(f"{self.tools[tl].name} not free")
        if not op.parts_reserved:
            for pt in op.parts:
                if self.parts[pt].stock <= 0:
                    missing.append(f"part missing: {self.parts[pt].name}")
        job = self.jobs[op.job_id]
        if job.status == "booked" and self.now < job.arrival:
            missing.append("car not arrived")
        return missing

    def _start(self, op: Operation, a: dict):
        op.status = "running"
        op.actual_start = self.now
        op.actual_bay = a.get("bay")
        op.actual_tech = a["tech"]
        dur = a["end"] - a["start"]
        if self.sim or self.noise:
            true = self.true_speed.get((a["tech"], op.skill), self.techs[a["tech"]].factor(op.skill))
            # tied to the car and step, not to start order, so every method faces the same job times
            noise = random.Random(f"{self.seed}|{self.jobs[op.job_id].customer}|{op.name}").uniform(0.9, 1.15)
            dur = max(5, int(round(op.base_duration * true * noise)))  # reality doesn't depend on the plan
        self.run_end[op.id] = self.now + dur
        if not op.parts_reserved:
            for pt in op.parts:
                self.parts[pt].stock -= 1
        self.tool_locks[op.id] = list(op.tools)
        j = self.jobs[op.job_id]
        if j.status == "booked":
            j.status = "arrived"
        where = self.bays[a["bay"]].name if a.get("bay") else "road"
        tools = f" Tools locked: {', '.join(self.tools[t].name for t in op.tools)}." if op.tools else ""
        self.say("GATE", f"✓ {j.car}: '{op.name}' starts — {self.techs[a['tech']].name}, {where}.{tools}", "exec")

    def _finish(self, op: Operation):
        op.status = "done"
        op.actual_end = self.now
        held = self.tool_locks.pop(op.id, [])
        j = self.jobs[op.job_id]
        txt = f"{j.car}: '{op.name}' done by {self.techs[op.actual_tech].name}."
        if held:
            txt += f" Tools unlocked: {', '.join(self.tools[t].name for t in held)}."
        self.say("GATE", txt, "exec")
        self.feedback["durations"].append({"tech": op.actual_tech, "skill": op.skill, "base": op.base_duration,
                                           "actual": op.actual_end - op.actual_start})
        if op.actual_end > op.actual_start:
            self.technician.observe(op.actual_tech, op.skill)
        planned = self.plan.get(op.id)
        if all(self.ops[o].status in ("done", "cancelled") for o in j.ops):
            j.status = "done"
            on_time = j.promised is None or self.now <= j.promised
            self.say("SYS", f"{j.customer}'s {j.car} is ready ({clock(self.now)})"
                            + ("" if j.promised is None else (" — on time." if on_time else
                                                              f" — {self.now - j.promised} min late.")), "done")
            self.communicator.car_ready(j, on_time)
            if self.sim and j.customer_type != "internal":
                self.feedback["ratings"].append({"job": j.id, "type": j.customer_type, "on_time": on_time,
                                                 "rating": "up" if on_time else "down"})
        if planned and abs((planned["end"]) - self.now) > 8:
            self.replan(f"{op.name} on {j.car} finished {'early' if self.now < planned['end'] else 'late'}", auto=True)

    def _next_event(self, target: int):
        best = None
        for oid, end in self.run_end.items():
            o = self.ops[oid]
            if o.status == "running" and end <= target:
                if best is None or (end, 0) < best[:2]:
                    best = (end, 0, o)
        for oid, a in self.plan.items():
            o = self.ops.get(oid)
            if not o or o.status != "waiting":
                continue
            s = max(a["start"], self.now)
            if s <= target and (best is None or (s, 1) < best[:2]):
                best = (s, 1, o)
        return best

    def advance(self, minutes: int):
        target = min(DAY_END, self.now + int(minutes))
        guard = 0
        tried = set()
        while guard < 400:
            guard += 1
            nxt = self._next_event(target)
            if nxt is None:
                break
            t, kind, op = nxt
            self.now = t
            if kind == 0:
                self._finish(op)
                continue
            a = self.plan[op.id]
            missing = self.gate(op, a)
            if not missing:
                self._start(op, a)
                continue
            key = (op.id, self.now)
            if key in tried:
                # cannot start right now and re-planning didn't help: wait a little
                self.plan[op.id] = dict(a, start=self.now + 5, end=self.now + 5 + (a["end"] - a["start"]))
                continue
            tried.add(key)
            self.say("GATE", f"✗ {self.jobs[op.job_id].car}: '{op.name}' cannot start — {'; '.join(missing)}. "
                             f"Not started, bay not blocked.", "warn")
            part_missing = [m for m in missing if m.startswith("part missing")]
            if part_missing:
                self.parts_agent.handle_missing(op.id, reason="readiness gate")
            else:
                self.replan("Readiness gate: fix the gap first", auto=True)
        self.now = target
        self.watchdog()
        if self.now >= DAY_END and not self.day_closed:
            self.say("SYS", "6:00 pm — workshop closed for the day.", "info")

    # ------------------------------------------------------------------ deadlock watchdog
    def watchdog(self, extra_holds: Optional[dict] = None, extra_waits: Optional[dict] = None) -> list:
        """Wait-for graph: op -> op that holds what it is waiting for. Returns cycles."""
        holds = {oid: set(tools) for oid, tools in self.tool_locks.items()}
        waits: dict[str, set] = {}
        if extra_holds:
            for k, v in extra_holds.items():
                holds.setdefault(k, set()).update(v)
        if extra_waits:
            for k, v in extra_waits.items():
                waits.setdefault(k, set()).update(v)
        graph = {}
        for w, needs in waits.items():
            graph[w] = {h for h, held in holds.items() if h != w and held & needs}
        cycles, seen = [], set()

        def dfs(n, path):
            for nb in graph.get(n, ()):
                if nb in path:
                    cyc = path[path.index(nb):]
                    key = frozenset(cyc)
                    if key not in seen:
                        seen.add(key)
                        cycles.append(cyc + [nb])
                elif nb in graph:
                    dfs(nb, path + [nb])
        for n in graph:
            dfs(n, [n])
        if cycles:
            self.say("WD", f"Wait loop detected: {' → '.join(cycles[0])}. Moving the lowest-priority car aside.", "warn")
        return cycles

    # ------------------------------------------------------------------ events (Agent 2 - Orchestrator)
    def handle(self, ev: dict) -> dict:
        t = ev.get("type")
        self.say("A2", f"Event received: {t.replace('_', ' ')}"
                       + (f" — {ev.get('summary')}" if ev.get("summary") else ""), "event")
        if t == "part_delay":
            return self.parts_agent.handle_missing(self.resolve_op_for_part(ev), reason="reported")
        if t == "no_show":
            return self.noshow.handle_no_show(self.resolve_job(ev))
        if t == "walk_in":
            q = self.triage.quote(ev.get("description", ""), ev.get("customer") or "Walk-in customer",
                                  ev.get("car") or "Car", ev.get("customer_type") or "waiter")
            return {"quote": q}
        if t == "tech_away":
            return self.technician.away(self.resolve_tech(ev), int(ev.get("minutes") or 30), ev.get("reason") or "away")
        if t == "tech_back":
            return self.technician.back(self.resolve_tech(ev))
        if t == "op_done":
            return self.mark_done(self.resolve_running_op(ev))
        if t == "extra_work":
            return self.request_extra_work(self.resolve_job(ev), ev.get("description") or "Extra work",
                                           int(ev.get("minutes") or 45), int(ev.get("cost") or 2500))
        self.say("A2", "I couldn't match that to an action. Try the buttons, or rephrase.", "warn")
        return {"ok": False}

    def resolve_job(self, ev) -> Optional[str]:
        key = (ev.get("job") or ev.get("customer") or ev.get("car") or "").lower()
        for j in self.jobs.values():
            if key and (key == j.id.lower() or key in j.customer.lower() or key in j.car.lower()):
                return j.id
        return None

    def resolve_tech(self, ev) -> Optional[str]:
        key = (ev.get("tech") or "").lower()
        for t in self.techs.values():
            if key and (key == t.id or key in t.name.lower()):
                return t.id
        return None

    def resolve_running_op(self, ev) -> Optional[str]:
        jid = self.resolve_job(ev)
        for o in self.ops.values():
            if o.status == "running" and (jid is None or o.job_id == jid):
                return o.id
        return None

    def resolve_op_for_part(self, ev) -> Optional[str]:
        if ev.get("op") in self.ops:
            return ev["op"]
        jid = self.resolve_job(ev)
        part = (ev.get("part") or "").lower()
        cands = [o for o in self.ops.values() if o.parts and o.status in ("waiting", "running")
                 and (jid is None or o.job_id == jid)]
        if part:
            cands = [o for o in cands if any(part in self.parts[p].name.lower() or part in p for p in o.parts)] or cands
        cands.sort(key=lambda o: (o.status != "running", self.plan.get(o.id, {}).get("start", 9999)))
        return cands[0].id if cands else None

    # ------------------------------------------------------------------ manual actions
    def mark_done(self, op_id: Optional[str]) -> dict:
        if not op_id or self.ops[op_id].status != "running":
            self.say("A2", "No running operation found to mark as done.", "warn")
            return {"ok": False}
        self.run_end[op_id] = self.now
        self._finish(self.ops[op_id])
        return {"ok": True}

    def pin(self, op_id: str, bay: Optional[str], tech: Optional[str], start: Optional[int]) -> dict:
        op = self.ops[op_id]
        op.pinned = {"bay": bay, "tech": tech, "start": start}
        self.feedback["overrides"].append({"t": self.now, "kind": "pin", "op": op_id})
        self.say("A2", f"Manager pinned '{op.name}' on {self.jobs[op.job_id].car}"
                       + (f" to {self.bays[bay].name}" if bay else "")
                       + (f" with {self.techs[tech].name}" if tech else "")
                       + (f" at {clock(start)}" if start is not None else "") + ".", "event")
        return self.replan("Manager pin", auto=True)

    def split_running(self, op_id: str, reason: str, ready: Optional[int] = None, keep_tech: bool = True,
                      rid: Optional[str] = None) -> Operation:
        """Stop a running operation now; the remaining work becomes a new waiting operation.
        The car leaves the bay (moved to parking), so the bay and tools are freed."""
        op = self.ops[op_id]
        done_min = self.now - op.actual_start
        was_running = {"bay": op.actual_bay, "tech": op.actual_tech, "start": self.now, "end": self.run_end[op_id]}
        total = self.run_end[op_id] - op.actual_start
        remaining = max(5, total - done_min)
        op.status = "done"
        op.actual_end = self.now
        op.note = f"paused: {reason}"
        self.tool_locks.pop(op_id, None)
        self.run_end.pop(op_id, None)
        rid = rid or f"{op_id}r{next(self._ids)}"
        rest = copy.deepcopy(op)
        rest.id, rest.status = rid, "waiting"
        rest.name = f"{op.name} (continue)"
        rest.base_duration = int(round(remaining / self.techs[op.actual_tech].plan_factor(op.skill)))
        rest.ready = ready if ready is not None else self.now
        rest.preds, rest.actual_start = [], None
        rest.actual_end = rest.actual_bay = rest.actual_tech = None
        rest.parts_reserved = True   # parts were already taken for this job
        rest.preferred_tech = op.actual_tech if keep_tech else None
        rest.note = ""
        rest.paused_from = was_running
        self.ops[rid] = rest
        job = self.jobs[op.job_id]
        idx = job.ops.index(op_id)
        job.ops.insert(idx + 1, rid)
        for o in self.ops.values():
            if op_id in o.preds and o.id != rid:
                o.preds = [rid if p == op_id else p for p in o.preds]
        return rest

    def why_not(self, op_id: str, tech: Optional[str] = None, bay: Optional[str] = None) -> dict:
        """'Why not Rahul?': re-solve with that choice forced and compare the cost (ripple score)."""
        op = self.ops.get(op_id)
        if not op or op.status != "waiting" or op_id not in self.plan:
            return {"ok": False, "text": "Only planned, not-yet-started operations can be compared."}
        cur = self.plan[op_id]
        test = copy.deepcopy(op)
        test.pinned = {"tech": tech, "bay": bay, "start": None}
        P = self.build_problem(override_ops={op_id: test})
        res = self.solve(P)
        j = self.jobs[op.job_id]
        who = self.techs[tech].name if tech else self.bays[bay].name
        if res["status"] in ("INFEASIBLE", "MODEL_INVALID", "UNKNOWN") or op_id not in res["plan"]:
            reason = ""
            if tech and op.skill not in self.techs[tech].skills:
                reason = f" — {who} doesn't have the '{op.skill}' skill"
            elif bay and not set(op.equipment) <= self.bays[bay].equipment:
                reason = f" — {who} lacks the equipment"
            text = f"{who} can't do '{op.name}' on the {j.car} today{reason}."
            self.say("A8a", f"Why not {who}? {text}", "decision")
            return {"ok": True, "possible": False, "text": text}
        rip = self.ripple(res["plan"])
        alt = res["plan"][op_id]
        cust = [d for d in rip["delayed"] if d["type"] != "internal"]
        delayed = ", ".join(f"{d['customer']} +{d['minutes']} min" for d in cust[:4]) or "nobody"
        extra_wait = sum(d["minutes"] for d in cust)
        if rip["cost_delta"] > 0:
            verdict = f"current plan is better (₹{rip['cost_delta']:,} more in lateness penalties)"
        elif rip["cost_delta"] < 0:
            verdict = f"the alternative is cheaper by ₹{-rip['cost_delta']:,}"
        elif extra_wait > 0:
            verdict = (f"current plan is better: promises are kept either way, but customers would wait "
                       f"{extra_wait} min longer in total")
        else:
            verdict = "both options are equally good"
        text = (f"Current plan: {self.techs[cur['tech']].name} at {clock(cur['start'])}. With {who}: starts "
                f"{clock(alt['start'])}; finishing later: {delayed} — {verdict}.")
        self.say("A8a", f"Why not {who} for '{op.name}' on the {j.car}? {text}", "decision", {"ripple": rip})
        return {"ok": True, "possible": True, "text": text, "ripple": rip}

    def request_extra_work(self, jid: Optional[str], description: str, minutes: int, cost: int) -> dict:
        if not jid:
            self.say("A2", "Which car is the extra work for?", "warn")
            return {"ok": False}
        j = self.jobs[jid]
        rid = self.new_id("AP")
        self.approvals[rid] = {"id": rid, "job": jid, "description": description, "minutes": minutes,
                               "cost": cost, "status": "waiting", "asked": self.now}
        msg = self.communicator.approval_request(j, description, minutes, cost)
        self.say("A8b", f"Asked {j.customer} to approve extra work on the {j.car}: {description} "
                        f"(₹{cost:,}, ~{minutes} min). The bay is not held while they decide.", "approval",
                 {"approval": rid, "message": msg})
        return {"ok": True, "approval": rid}

    def answer_approval(self, rid: str, approved: bool) -> dict:
        ap = self.approvals.get(rid)
        if not ap or ap["status"] != "waiting":
            return {"ok": False}
        ap["status"] = "approved" if approved else "declined"
        j = self.jobs[ap["job"]]
        if approved and j.status == "done":
            ap["status"] = "future"
            self.say("A8b", f"{j.customer} approved, but the {j.car} was already delivered — extra work booked "
                            f"as a future visit.", "info")
            return {"ok": True, "future": True}
        if not approved:
            self.say("A8b", f"{j.customer} declined the extra work. Plan unchanged.", "info")
            return {"ok": True}
        # insert the extra operation after the last finished/running step, before the remaining steps
        oid = f"{j.id}-x{next(self._ids)}"
        new = Operation(id=oid, job_id=j.id, name=ap["description"][:40], skill="general",
                        base_duration=ap["minutes"], equipment={"lift"}, needs_bay=True, tools=[], parts=[],
                        ready=self.now)
        jops = self.job_ops(j.id)
        started = [o for o in jops if o.status in ("done", "running")]
        waiting = [o for o in jops if o.status == "waiting"]
        if started:
            new.preds = [started[-1].id]
        if waiting:
            first = waiting[0]
            first.preds = [oid]
            pos = j.ops.index(first.id)
        else:
            pos = len(j.ops)
        j.ops.insert(pos, oid)
        self.ops[oid] = new
        j.value += ap["cost"]
        if j.promised is not None:
            j.promised = min(DAY_END, j.promised + ap["minutes"])  # the customer agreed to the extra time
        self.say("A8b", f"{j.customer} approved: '{new.name}' added (+₹{ap['cost']:,}).", "event")
        return self.replan("Customer approved extra work", auto=True)

    def rate(self, jid: str, rating: str) -> dict:
        j = self.jobs[jid]
        j.rating = rating
        on_time = None
        f = self.projected_finish(self.plan).get(jid)
        if j.promised is not None and f is not None:
            on_time = f <= j.promised
        self.feedback["ratings"].append({"job": jid, "type": j.customer_type, "on_time": on_time, "rating": rating})
        self.say("A8b", f"{j.customer} rated 'ready on time?': {'👍' if rating == 'up' else '👎'}", "info")
        return {"ok": True}

    # ------------------------------------------------------------------ metrics + snapshot
    def metrics(self) -> dict:
        proj = self.projected_finish(self.plan)
        work_min = {t: 0 for t, x in self.techs.items() if x.skills != {"wash"}}  # valets aren't technicians
        bay_min = {b: 0 for b in self.bays if self.bays[b].kind == "service"}
        for o in self.ops.values():
            if o.status == "cancelled":
                continue
            if o.status in ("done", "running"):
                s = o.actual_start
                e = o.actual_end if o.status == "done" else self.run_end.get(o.id, self.now)
                tech, bay = o.actual_tech, o.actual_bay
            elif o.id in self.plan:
                a = self.plan[o.id]
                s, e, tech, bay = a["start"], a["end"], a["tech"], a["bay"]
            else:
                continue
            if tech in work_min:
                work_min[tech] += e - s
            if bay in bay_min:
                bay_min[bay] += e - s
        avail = {t: (self.techs[t].shift[1] - self.techs[t].shift[0]) - (self.techs[t].lunch[1] - self.techs[t].lunch[0])
                 - sum(e - s for s, e, _ in self.techs[t].away) for t in work_min}
        prod = sum(work_min.values()) / max(1, sum(avail.values()))
        util = sum(bay_min.values()) / max(1, DAY_END * len(bay_min))
        waiters = [j for j in self.active_jobs() if j.customer_type == "waiter"]
        w_on = sum(1 for j in waiters if proj.get(j.id) is not None and proj[j.id] <= j.promised)
        lates, profit, penalties = [], 0, 0
        for j in self.active_jobs():
            f = proj.get(j.id)
            if j.customer_type == "internal" or j.promised is None:
                if f is not None:
                    profit += j.value
                continue
            if f is None:
                penalties += CARRY_OVER_COST  # same business cost for every method
                continue
            late = max(0, f - j.promised)
            lates.append(late)
            profit += j.value
            if late > 0:
                penalties += opt.lateness_cost(late, j.customer_type, j.sla_penalty)
        on_time_all = sum(1 for x in lates if x == 0)
        return {
            "tech_productivity": round(100 * prod, 1), "bay_utilization": round(100 * util, 1),
            "waiters_on_time": f"{w_on}/{len(waiters)}", "waiters_on_time_pct": round(100 * w_on / max(1, len(waiters)), 1),
            "on_time_pct": round(100 * on_time_all / max(1, len(lates)), 1),
            "worst_lateness": max(lates) if lates else 0, "revenue": profit, "penalties": int(penalties),
            "profit": int(profit - penalties),
            "last_solve_s": self.solve_times[-1] if self.solve_times else None,
            "avg_solve_s": round(sum(self.solve_times) / max(1, len(self.solve_times)), 3),
            "postponed": sum(1 for v in proj.values() if v is None),
            "day_cost": int(penalties),
            "noshow_model": self.noshow.report(),
        }

    def snapshot(self) -> dict:
        blocks = []
        for o in self.ops.values():
            j = self.jobs[o.job_id]
            if o.status == "cancelled" or j.status == "cancelled":
                continue
            if o.status in ("done", "running"):
                s = o.actual_start
                e = o.actual_end if o.status == "done" else self.run_end.get(o.id, self.now)
                bay, tech = o.actual_bay, o.actual_tech
            elif o.id in self.plan:
                a = self.plan[o.id]
                s, e, bay, tech = a["start"], a["end"], a["bay"], a["tech"]
            else:
                continue
            blocks.append({"id": o.id, "job": j.id, "customer": j.customer, "car": j.car, "name": o.name,
                           "type": j.customer_type, "status": o.status, "start": s, "end": e,
                           "bay": bay, "tech": tech, "tools": o.tools, "emergency": j.emergency,
                           "pinned": bool(o.pinned), "pausable": o.pausable, "note": o.note})
        proj = self.projected_finish(self.plan)
        jobs = []
        for j in self.jobs.values():
            jobs.append({"id": j.id, "customer": j.customer, "car": j.car, "type": j.customer_type,
                         "status": j.status, "promised": j.promised, "promised_clock": clock(j.promised),
                         "finish": proj.get(j.id), "finish_clock": clock(proj.get(j.id)),
                         "late": (None if (j.promised is None or proj.get(j.id) is None)
                                  else max(0, proj[j.id] - j.promised)),
                         "no_show_risk": round(j.no_show_risk, 2), "emergency": j.emergency,
                         "value": j.value, "rating": j.rating,
                         "ops": [{"id": oid, "name": self.ops[oid].name, "status": self.ops[oid].status,
                                  "parts": self.ops[oid].parts}
                                 for oid in j.ops if oid in self.ops]})
        unplanned = [o.id for o in self.ops.values() if o.status == "waiting" and o.id not in self.plan
                     and self.jobs[o.job_id].status != "cancelled"]
        return {
            "now": self.now, "clock": clock(self.now), "day_end": DAY_END, "plan_version": self.plan_version,
            "policy": self.policy,
            "bays": [{"id": b.id, "name": b.name, "equipment": sorted(b.equipment)} for b in self.bays.values()],
            "techs": [{"id": t.id, "name": t.name, "skills": sorted(t.skills), "lunch": t.lunch,
                       "away": [{"start": s, "end": e, "reason": r} for s, e, r in t.away],
                       "available": self.tech_available_now(t.id),
                       "speed": {k: round(v, 2) for k, v in t.speed.items()},
                       "estimates": self.technician.estimates_view(t.id)} for t in self.techs.values()],
            "tools": [{"id": k, "name": v.name, "count": v.count,
                       "in_use": sum(1 for o in self.ops.values() if o.status == "running" and k in o.tools)}
                      for k, v in self.tools.items()],
            "parts": [{"id": k, "name": v.name, "stock": v.stock} for k, v in self.parts.items()],
            "blocks": blocks, "jobs": jobs, "unplanned": unplanned,
            "changes": self.changes, "change_history": self.change_history,
            "log": self.log[-120:], "messages": self.messages[-60:],
            "pending": self._pending_view(), "quotes": {k: v for k, v in self.quotes.items() if v["status"] == "open"},
            "approvals": [a for a in self.approvals.values() if a["status"] == "waiting"],
            "metrics": self.metrics(), "buffer": self.triage.buffer_view(),
            "weights": self.weights, "llm": bool(self.llm and self.llm.enabled),
            "day_closed": self.day_closed,
        }

    def _pending_view(self):
        if not self.pending:
            return None
        p = self.pending
        return {"reason": p["reason"], "why": p["why"], "ripple": p["ripple"]}
