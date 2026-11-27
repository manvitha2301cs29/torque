# Torque — Autonomous Appointment & Dispatch Orchestrator

**Team Manvitha · Deepthi · Veda — Tekion Tek Qubit, Theme 1 (AI & Automation)**

Torque is a multi-agent system that re-plans technician assignments and bay allocation for a car workshop in real time when parts are delayed, customers don't show up, urgent walk-ins arrive, or technicians step away.
Claude reads messy messages (English or Hinglish). An OR-Tools CP-SAT optimizer makes every scheduling decision, so the LLM never decides who works on what.

---

## 1. Run it

You need **Python 3.10+** and **Node 18+**.

### Windows
```bat
cd torque
copy backend\.env.example backend\.env      REM then open backend\.env and paste your Claude API key
run_windows.bat
```

### macOS / Linux
```bash
cd torque
cp backend/.env.example backend/.env         # then paste your Claude API key into backend/.env
./run.sh
```

Open **http://localhost:8000** — you'll see the sign-in page.

### Accounts
Accounts are stored in the `users` table of `backend/torque_demo.db` (change the location with `TORQUE_DB`).

- **Customers** sign up on the sign-in page. A new account shows no car until one is booked (booking is not built yet).
- **Managers and mechanics cannot sign up.** Add them on the server, from the `backend` folder:
  ```bash
  python -m torque.users list
  python -m torque.users add --role mechanic --username vijay --name Vijay --skills general,brakes
  python -m torque.users passwd neha
  ```
- Managers `neha` and `farhan` and mechanics `amit`, `imran` and `sanjay` are pre-created without a password. Set one with `passwd`, or set `TORQUE_STAFF_PASSWORD` before starting the server.

### Sign-in (demo accounts, password `torque123`)
| Role | Username | Lands on |
|---|---|---|
| Manager | `priya` | Today's board (plan, metrics, approvals, walk-in quotes, agent log) |
| Mechanic | `arun`, `suresh`, `deepa`, `rahul`, `manoj` | Phone screen: my current job, Mark done, Need a part, Stepping away, Extra work, up next |
| Customer | `ravi`, `meena`, `kiran`, `anil`, `pooja`, `rohit` | Track my car: ready-by time, progress, approve extra work, ask a question, rate |

The three **Demo** buttons sign in with one click. **Presenter view** (manager only, or `#presenter`) shows mechanic, manager and customer side by side, all updating live from the same engine.
Passwords are stored as salted PBKDF2 hashes and every API call checks the role on the server (a mechanic can't open the manager board; a customer only sees their own car). Set `TORQUE_SECRET` in `.env` to keep sign-ins valid across restarts.

### Multilingual
The AI replies in the language the person used: **English → English, Hindi (Devanagari) → Hindi, Hinglish → Hinglish**. Mechanic and customer screens also have an English / हिंदी toggle for the buttons, and the microphone listens in Hindi (`hi-IN`) when Hindi is selected. With a Claude key the replies are phrased naturally by Claude (facts kept exactly); without one, fixed templates in all three languages are used. Try: `पार्ट नहीं है` (mechanic) or `meri gaadi kab ready hogi?` (customer).

**No API key?** Everything still runs. Intake and triage fall back to rules (the Hinglish rules cover common phrases like *"aadha ghanta"* and *"part nahi hai"*). The log shows `(rules)` or `(Claude)` next to each parsed message.

### Docker
```bash
docker build -t torque .
docker run -p 8000:8000 --env-file backend/.env torque
```

### Development mode (hot reload)
```bash
cd backend && PYTHONPATH=. uvicorn torque.api:app --reload --port 8000
cd frontend && npm install && npm run dev        # http://localhost:5173 (proxies /api and /ws)
```

### Tests, benchmark, demo recording
```bash
cd backend
PYTHONPATH=. pytest -q                                   # 25 tests
PYTHONPATH=. python -m torque.simulate --days 30 --out benchmark_results.json
PYTHONPATH=. python -m torque.record_demo                # writes demo_recording.json for the replay page
```

---

## 2. Five-minute demo script (for judges)

1. **9:00 am, morning plan.** 8 cars and 30 operations are planned together in about 0.36 s. Point at the metric cards and the Gantt chart (switch between *By bay* and *By technician*).
2. **Parts delay (Hinglish).** Type `Ravi ki Swift ka water pump nahi hai, part missing`. Agent 4 compares the vendor against two nearby branches on delay cost plus transport, picks a branch, and messages it.
3. **No-show.** Use *Quick actions → No-show* on Vikram (31% predicted risk). The slot is refilled.
4. **Urgent walk-in.** Enter `brakes failed, car not stopping properly`. You get a live quote with a **ripple score**. The elastic buffer pauses used-car prep. Click *Accept*.
5. **Technician away.** Type `Deepa doctor ke paas gayi, ek ghanta`. If too many cars move, the **Guardian** asks the manager to approve.
6. **Extra work.** The customer approves a WhatsApp-style request. Her promised time moves by the agreed minutes.
7. **"Why not Rahul?"** Click an operation and pick another technician. Torque re-solves with that choice forced and explains the cost.
8. **Play to 6 pm, then press End of day.** Agent 9 routes ratings and actual job times to the right agents. Updates go live only if they win on simulated days.

There is also a **hosted replay page** recorded from the real engine. Send it to judges who can't run the code.

---

## 3. How the code maps to the deck

| Deck | Code |
|---|---|
| 1 Intake (Claude structured output, Whisper) | `agents.py → IntakeAgent`, `llm.py` (forced tool use), `/api/voice` (optional faster-whisper) and browser mic |
| 2 Orchestrator | `engine.py → Engine.handle` routes each event to its agent |
| 3 Technician (absences, learned speeds) | `TechnicianAgent`: away time plus a buffer; running work is split so the car leaves the lift |
| 4 Parts (vendor vs branches) | `PartsAgent`: each option is scored by a what-if re-solve; evening check for tomorrow's parts |
| 5 No-show (booking history only) | `NoShowAgent`: scikit-learn logistic regression on lead days, slot hour, reminder reply, reschedules |
| 6 Walk-in triage | `TriageAgent`: hard safety-word rule first, Claude for unclear cases, Poisson walk-in forecast, live quotes, elastic buffer |
| 7 Optimizer | `optimizer.py`: CP-SAT flexible job shop with optional intervals, NoOverlap on bays/techs/cars, Cumulative on tools, precedence, pins, 15-min freeze, 4-level lexicographic objective, warm start |
| 8a Guardian | `Engine.guardian_check` / `ripple`: auto-apply small changes; ask the manager when a customer becomes late by more than 15 min or the plan churns too much |
| 8b Communicator | `CommunicatorAgent`: customer/tech/branch messages, one-tap "ready on time?" |
| 9 Feedback Router | `FeedbackRouterAgent.run`: speeds (EMA + blending), customer weights from 👎, stability from rejections, no-show retrain, walk-in rates; **validated on simulated days before going live** |
| Readiness gate, tool lock/unlock | `Engine.gate`, `_start`, `_finish` |
| Deadlock watchdog | `Engine.watchdog` (cycle detection in the wait-for graph) |
| Manager pins / approval | `/api/pin`, `/api/pending/approve` |
| Ghost plans | **Phase 2, not built** |

**Stack used:** Claude API (tool use, structured output), OR-Tools CP-SAT, scikit-learn, FastAPI, Pydantic, SQLite, WebSockets, React + Vite + Tailwind, vis-timeline, pytest, Docker. Whisper is optional (browser speech input works without it).
**Note:** the simulator is a small custom discrete-event loop inside the engine, not SimPy. Either update the deck or say this if asked.

---

## 4. Honest results (30 simulated days, same random events for every policy)

| Policy | Day cost (penalties) ↓ | Profit/day ↑ | Waiting customers on time | Tech productivity | Bay utilization | Worst lateness |
|---|---:|---:|---:|---:|---:|---:|
| **Torque** | **₹14,436** | **₹36,251** | 81% | **64.8%** | **51.6%** | **59 min** |
| Flat scoring (old reward) | ₹15,769 | ₹36,231 | 67% | 60.2% | 47.3% | 69 min |
| Earliest due date (rule) | ₹18,793 | ₹23,614 | 82% | 61.2% | 49.2% | 77 min |
| First come first served | ₹20,947 | ₹26,008 | 57% | 62.8% | 50.6% | 74 min |

- Torque has **31% lower penalty cost than first-come-first-served** and **23% lower than earliest-due-date**, with about 40–50% more profit per day. It beat EDD on 19 of 30 days.
- Compared with the older flat scoring, profit is about the same. Waiting customers are on time far more often (81% vs 67%), and productivity and utilization are higher.
- The EDD rule matches Torque on waiters' on-time rate. It gets there by postponing more customers and finishing fewer cars (7.5 vs 8.2 per day).
- **Re-plan speed:** the full 8-car, 30-operation morning plan takes about 0.36 s (time budget 0.35 s). Re-plans during the day take 0.01–0.15 s. Slowest solve in the benchmark: 0.32 s.
- CP-SAT runs 8 parallel workers under a time limit, so results can differ slightly from run to run.

---

## 5. Project layout
```
backend/torque/   models, scenario, optimizer, baselines, engine, agents, llm, simulate, store, api, record_demo,
                  auth (sign-in), roles (mechanic/customer views), lang (language detection + replies)
backend/tests/    pytest suite
frontend/src/     Login, App (manager), MechanicApp, CustomerApp, Presenter, Gantt, i18n
demo_page/        hosted replay page (index.html + demo.json)
```
The API key stays in `backend/.env`, which is git-ignored. Never commit it.
