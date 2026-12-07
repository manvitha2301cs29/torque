"""
Demo autopilot: plays the scripted demo day live on the real engine, with a caption for every step.

The story follows record_demo.py. Captions are built from what actually happened in this run, so they
never claim something the engine didn't do. Each caption comes in English and Hindi.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from .models import DAY_END, clock
from .roles import _chosen_source

PARTS_MESSAGE = "Ravi ki Swift ka water pump nahi hai, part missing"
AWAY_MESSAGE = "दीपा एक घंटा बाहर जा रही है"
WALK_IN = {"type": "walk_in", "description": "brakes failed, car not stopping properly",
           "customer": "Mr. Sharma", "car": "Tata Punch"}
DEFAULT_DELAY = 7.0


def caption(title: str, text: str, title_hi: str, text_hi: str) -> dict:
    return {"en": {"title": title, "text": text}, "hi": {"title": title_hi, "text": text_hi}}


# Every step gets (engine, notes) and returns a caption, or None when it doesn't apply to this run.
def morning(e, n):
    return caption("9:00 am — the morning plan",
                   f"{len(e.jobs)} cars and {len(e.ops)} operations planned together in {e.solve_times[0]:.2f} s.",
                   "सुबह 9:00 — दिन का प्लान",
                   f"{len(e.jobs)} गाड़ियाँ और {len(e.ops)} काम एक साथ {e.solve_times[0]:.2f} सेकंड में प्लान हुए।")


def work_starts(e, n):
    e.advance(40)
    running = sum(1 for o in e.ops.values() if o.status == "running")
    return caption(f"{clock(e.now)} — work is under way",
                   f"{running} jobs running. Each one passed the readiness gate before it started.",
                   f"{clock(e.now)} — काम शुरू", f"{running} काम चल रहे हैं। शुरू होने से पहले हर काम की जाँच हुई।")


def parts_delay(e, n):
    e.handle(e.intake.parse(PARTS_MESSAGE))
    source, eta = _chosen_source(e)
    return caption("A part is missing (Hinglish message)",
                   f"“{PARTS_MESSAGE}” → options compared; ordered from {source}, arriving {eta}.",
                   "पार्ट नहीं है (Hinglish संदेश)",
                   f"“{PARTS_MESSAGE}” → विकल्प परखे गए; {source} से मंगवाया, {eta} तक आएगा।")


def approve(e, n):
    if not e.pending:
        return None
    why = e.pending["why"]
    e.approve_pending()
    return caption("The manager approves", f"The Guardian asked first: {why}.",
                   "मैनेजर की मंज़ूरी", "बड़ा बदलाव लागू होने से पहले मैनेजर से पूछा गया।")


def no_show(e, n):
    e.advance(15)
    job = e.jobs["C6"]
    if job.status != "booked":
        return None
    risk = round(100 * job.no_show_risk)
    e.handle({"type": "no_show", "job": "C6"})
    return caption(f"{clock(e.now)} — a customer doesn't show up",
                   f"{job.customer}'s {job.car} ({risk}% predicted risk) is dropped and the day is re-planned.",
                   f"{clock(e.now)} — ग्राहक नहीं आया",
                   f"{job.customer} की {job.car} ({risk}% अनुमानित जोखिम) हटाई गई और दिन दोबारा प्लान हुआ।")


def walk_in_quote(e, n):
    e.advance(55)
    q = e.handle(dict(WALK_IN)).get("quote") or {}
    if q.get("start") is None:
        return None
    n["quote"] = q["id"]
    pause = f" It pauses work on the {q['buffer']['car']} to start now." if q["buffer"] else ""
    pause_hi = f" अभी शुरू करने के लिए {q['buffer']['car']} का काम रोका जाएगा।" if q["buffer"] else ""
    kind, kind_hi = ("Urgent", "ज़रूरी") if q["urgent"] else ("Routine", "सामान्य")
    late = len(q["ripple"]["newly_late"])
    return caption(f"{clock(e.now)} — {kind.lower()} walk-in: live quote",
                   f"“Brakes failed”: start {q['start_clock']}, ready {q['finish_clock']}; "
                   f"{late} customer(s) would become late.{pause}",
                   f"{clock(e.now)} — {kind_hi} वॉक-इन: तुरंत कोटेशन",
                   f"“ब्रेक फेल”: शुरू {q['start_clock']}, तैयार {q['finish_clock']}; "
                   f"{late} ग्राहक लेट होंगे।{pause_hi}")


def walk_in_accept(e, n):
    q = e.quotes.get(n.get("quote"))
    if not q or q["status"] != "open" or not e.triage.accept(q["id"]).get("ok"):
        return None
    return caption("The manager accepts", f"The {q['car']} is now part of today's plan.",
                   "मैनेजर ने स्वीकार किया", f"{q['car']} अब आज के प्लान में है।")


def mechanic_away(e, n):
    e.advance(20)
    event = e.intake.parse(AWAY_MESSAGE)
    result = e.handle(event)
    if result.get("ok") is False:
        return None
    return caption(f"{clock(e.now)} — a mechanic steps away (Hindi message)",
                   f"“{AWAY_MESSAGE}” → Deepa's time is blocked, with a safety buffer, and work is re-planned.",
                   f"{clock(e.now)} — मैकेनिक बाहर (हिंदी संदेश)",
                   f"“{AWAY_MESSAGE}” → दीपा का समय रोका गया और काम दोबारा प्लान हुआ।")


def extra_work(e, n):
    e.advance(30)
    jid = next((j for j in ("C1", "C5", "C2", "C7") if e.jobs[j].status not in ("done", "cancelled")), None)
    if not jid:
        return None
    job = e.jobs[jid]
    n["approval"] = e.request_extra_work(jid, "Rear wiper motor replacement", 40, 1800)["approval"]
    return caption("Extra repair found",
                   f"{job.customer} is asked to approve ₹1,800 and about 40 minutes for the {job.car}.",
                   "अतिरिक्त काम मिला",
                   f"{job.customer} से {job.car} के लिए ₹1,800 और लगभग 40 मिनट की मंज़ूरी माँगी गई।")


def customer_approves(e, n):
    ap = e.approvals.get(n.get("approval"))
    if not ap or ap["status"] != "waiting":
        return None
    job = e.jobs[ap["job"]]
    e.answer_approval(ap["id"], True)
    return caption("The customer says yes",
                   f"The step is added to the {job.car}; promised time is now {clock(job.promised)}.",
                   "ग्राहक ने हाँ कहा",
                   f"{job.car} में काम जोड़ा गया; नया वादा समय {clock(job.promised)}।")


def why_not(e, n):
    waiting = [o for o in e.ops.values() if o.status == "waiting" and o.id in e.plan]
    for op in sorted(waiting, key=lambda o: (o.skill != "general", e.plan[o.id]["start"])):
        others = [t for t in e.techs.values() if op.skill in t.skills and t.id != e.plan[op.id]["tech"]]
        if others:
            name = others[0].name
            result = e.why_not(op.id, others[0].id)
            extra = (result.get("ripple") or {}).get("cost_delta", 0)
            if not result.get("possible"):
                hindi = f"{name} आज यह काम नहीं कर सकते।"
            elif extra > 0:
                hindi = f"मौजूदा प्लान बेहतर है: बदलने पर ₹{extra:,} ज़्यादा लेट-जुर्माना।"
            elif extra < 0:
                hindi = f"दूसरा विकल्प ₹{-extra:,} सस्ता है।"
            else:
                hindi = "लेट-जुर्माने में कोई अंतर नहीं है।"
            return caption(f"“Why not {name}?”", result["text"], f"“{name} क्यों नहीं?”", hindi)
    return None


def finish_day(e, n):
    e.advance(DAY_END)
    done = [j for j in e.jobs.values() if j.status == "done" and j.customer_type != "internal"]
    on_time = 0
    for j in done:
        late = max(e.ops[o].actual_end or 0 for o in j.ops) > (j.promised or 10_000)
        on_time += not late
        if not j.rating:
            e.rate(j.id, "down" if late else "up")
    return caption("6:00 pm — the day ends",
                   f"{len(done)} customer cars finished, {on_time} of them on time (simulated day).",
                   "शाम 6:00 — दिन पूरा",
                   f"{len(done)} ग्राहक गाड़ियाँ पूरी हुईं, {on_time} समय पर (सिम्युलेटेड दिन)।")


def learning_starts(e, n):
    return caption("End of day — Agent 9 is learning",
                   "Proposed updates are tested on simulated days before they are allowed to go live.",
                   "दिन का अंत — Agent 9 सीख रहा है",
                   "बदलाव लागू होने से पहले सिम्युलेटेड दिनों पर परखे जाते हैं।")


def learning(e, n):
    from .settings import validate_days
    r = e.feedback_router.run(validate_days=n.get("validate_days", validate_days()))
    if not r["validated"]:
        en, hi = "No setting needed to change today.", "आज किसी सेटिंग को बदलने की ज़रूरत नहीं पड़ी।"
    elif r["accepted"]:
        en, hi = "The updates did no worse in simulation, so they went live.", "सिम्युलेशन में बदलाव बेहतर या बराबर रहे, इसलिए लागू हुए।"
    else:
        en, hi = "The updates did worse in simulation, so they were rejected.", "सिम्युलेशन में बदलाव कमज़ोर रहे, इसलिए लागू नहीं हुए।"
    return caption("Demo complete", en, "डेमो पूरा", hi)


STEPS: list[Callable] = [morning, work_starts, parts_delay, approve, no_show, approve, walk_in_quote, walk_in_accept,
                         mechanic_away, approve, extra_work, customer_approves, why_not, finish_day,
                         learning_starts, learning]


class Autopilot:
    """Runs STEPS on the server's engine. `lock` is the workshop lock; `publish` pushes new state to screens."""

    def __init__(self, lock: threading.Lock, reset: Callable, engine: Callable, publish: Callable):
        self.lock, self.reset, self.engine, self.publish = lock, reset, engine, publish
        self._step_lock = threading.Lock()
        self._wake = threading.Event()
        self._run = 0  # changing it cancels the running thread
        self._clear()

    def _clear(self):
        self.active = self.paused = self.finished = False
        self.index = 0
        self.delay = DEFAULT_DELAY
        self.caption: Optional[dict] = None
        self.error: Optional[str] = None
        self.notes: dict = {}
        self._skip_wait = False

    def view(self) -> dict:
        return {"active": self.active, "paused": self.paused, "finished": self.finished, "step": self.index,
                "total": len(STEPS), "caption": self.caption, "error": self.error}

    # ------------------------------------------------------------ controls (call without holding the lock)
    def start(self, delay: float = DEFAULT_DELAY, threaded: bool = True, **notes):
        self.stop()
        with self.lock:
            self.reset()
            self.active, self.delay, self.notes = True, delay, dict(notes)
            run = self._run
        if threaded:
            threading.Thread(target=self._loop, args=(run,), daemon=True).start()

    def stop(self):
        with self.lock:
            self._run += 1
            self._clear()
            self.publish()
        self._wake.set()

    def pause(self, paused: bool = True):
        with self.lock:
            if self.active and not self.finished:
                self.paused = paused
                self.publish()
        self._wake.set()

    def next(self):
        self._skip_wait = True
        self._wake.set()

    # ------------------------------------------------------------ playing
    def run_next(self, run: Optional[int] = None) -> bool:
        """Play the next step that applies. False when there is nothing left to play."""
        run = self._run if run is None else run
        with self._step_lock, self.lock:
            if run != self._run or not self.active or self.finished:
                return False
            try:
                shown = None
                while shown is None and self.index < len(STEPS):
                    shown = STEPS[self.index](self.engine(), self.notes)
                    self.index += 1
                if shown:
                    self.caption = shown
                self.finished = self.index >= len(STEPS)
            except Exception as err:  # never leave the screens stuck mid-demo
                self.error = f"Autopilot stopped at step {self.index + 1}: {type(err).__name__}"
                self.finished = True
                self.engine().say("SYS", f"{self.error}.", "warn")
            self.paused = self.paused and not self.finished
            self.publish()
            return not self.finished

    def _loop(self, run: int):
        while run == self._run and self.run_next(run):
            deadline = time.monotonic() + self.delay
            while run == self._run and not self._skip_wait and (self.paused or time.monotonic() < deadline):
                self._wake.wait(0.1)
                self._wake.clear()
            self._skip_wait = False
