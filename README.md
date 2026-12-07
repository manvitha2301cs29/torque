# Torque — Autonomous Appointment & Dispatch Orchestrator

**Team Manvitha · Deepthi · Veda — Tekion Tek Qubit, Theme 1 (AI & Automation)**

Torque is a multi-agent system that re-plans technician assignments and bay allocation for a car workshop in real time when parts are delayed, customers don't show up, urgent walk-ins arrive, or technicians step away.
Claude reads messy messages (English or Hinglish). An OR-Tools CP-SAT optimizer makes every scheduling decision, so the LLM never decides who works on what.

**Live demo:** https://torque-7c74.onrender.com — click **Manager**, **Mechanic** or **Customer** to sign in (demo password `torque123`), or **Show QR** to join from a phone. It runs on Render's free plan: the first visit after a quiet spell takes about a minute to wake up, and each re-plan takes a few seconds there (under 0.4 s on a laptop). The source and the backup demo are in this repository.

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

### Put it online
See [DEPLOY.md](DEPLOY.md) for step-by-step hosting on Render, including measured speed limits of small plans.

### Development mode (hot reload)
```bash
cd backend && PYTHONPATH=. uvicorn torque.api:app --reload --port 8000
cd frontend && npm install && npm run dev        # http://localhost:5173 (proxies /api and /ws)
```

### Tests, benchmark, demo recording
```bash
cd backend
PYTHONPATH=. pytest -q                                   # 122 tests
TORQUE_REPEATABLE=1 PYTHONPATH=. python -m torque.simulate --days 90 --out benchmark_results.json
PYTHONPATH=. python -m torque.tune --trials 30 --days 20     # Optuna, writes tuned_weights.json
PYTHONPATH=. python -m torque.impact                         # rupees per day / year from the benchmark
PYTHONPATH=. python -m torque.stress --sizes 8 20 40 80      # bigger days: speed and quality
PYTHONPATH=. python -m torque.record_demo                # writes demo_recording.json for the replay page
```

---

## 2. Five-minute demo script (for judges)

**Autopilot.** Press **▶ Autopilot** on the manager or presenter screen to play this story live on the real engine, with a caption on every screen (English or Hindi). **Pause**, **Next step** and **Stop** control it. It takes about 2 minutes at the default 7 seconds per step, restarts the workshop day, and always uses repeatable planning. The end-of-day step takes several seconds, and screens don't update while it runs. API: `POST /api/demo/autopilot` with `{"action": "start" | "pause" | "resume" | "next" | "stop"}` (manager only).

**Backup video** for the stage (Windows, macOS or Linux):
```bash
pip install playwright
python -m playwright install chromium
cd frontend && npm install && npx vite build
cd ../backend
python -m torque.record_video            # saves backend/demo_video.webm (1600x900); open it in Chrome or Edge
```
The recorder starts its own temporary server. It uses your Claude key if `backend/.env` has one.

**Before the demo,** add `TORQUE_REPEATABLE=1` to `backend/.env` and restart the server, so the same clicks give the same plans. `/api/health` shows `"repeatable": true`.

1. **9:00 am, morning plan.** 8 cars and 30 operations are planned together in under 0.4 s. Point at the metric cards and the Gantt chart (switch between *By bay* and *By technician*).
2. **Parts delay (Hinglish).** Type `Ravi ki Swift ka water pump nahi hai, part missing`. Agent 4 compares the vendor against two nearby branches on delay cost plus transport, picks a branch, and messages it. For 8 seconds the board shows the **previous plan** as dashed blocks with a tag on each moved job; **Show changes** brings it back, and **What changed** lists every move with its reason.
3. **No-show.** Use *Quick actions → No-show* on Vikram (the dropdown shows his predicted risk, about 14% with the default XGBoost model). The slot is refilled. Meena's i20 has the highest risk (about 50%) and gets an extra reminder.
4. **Urgent walk-in.** Enter `brakes failed, car not stopping properly`. You get a live quote with a **ripple score**. The elastic buffer pauses used-car prep. Click *Accept*.
5. **Technician away.** Type `Deepa doctor ke paas gayi, ek ghanta`. If too many cars move, the **Guardian** asks the manager to approve.
6. **Extra work.** The customer approves a WhatsApp-style request. Her promised time moves by the agreed minutes.
7. **"Why not Rahul?"** Click an operation and pick another technician. Torque re-solves with that choice forced and explains the cost.
8. **Play to 6 pm, then press End of day.** Agent 9 routes ratings and actual job times to the right agents. Updates go live only if they win on simulated days.

**Reliability, live.** Open *Fault injection* on the manager screen and switch a fault on:

| Switch | What happens |
|---|---|
| Claude off | Intake, triage and replies use built-in rules and templates (English, Hindi, Hinglish) |
| Solver starved | The optimizer gets 5 ms, so the earliest-due-date fallback plans instead; the Guardian still asks before big changes |
| Network drop | Screens show *Offline — reconnecting…*, keep the last plan, queue actions and resync afterwards (the queue is lost if the page is reloaded) |

The same switches are available as `POST /api/faults` (manager only), and `/api/health` reports the current mode. A failed or slow Claude call (over 6 s) also falls back to rules for a minute.

**Judges join from their phones.** Press **Show QR** (manager header or presenter view). Each judge scans it, types a first name, and becomes the customer of one demo car: live ready time, extra-work approval, questions in English or Hindi. Six demo cars are available; guests and their sign-ins end when the day is reset. Joining is rate-limited and only open in demo mode. On a laptop, set `PUBLIC_URL` to an address phones can reach, or use the hosted link.

**From the dealer system.** Open *Dealer system (illustrative adapter)* on the manager screen and press **Import sample day**: eight repair orders (sample data) become today's plan, out-of-stock parts are sourced straight away, and **Show dispatch** lists technician, bay and times per repair-order line. See section 3b.

There is also a **hosted replay page** recorded from the real engine. Send it to judges who can't run the code.

---

## 3. How the code maps to the deck

| Deck | Code |
|---|---|
| 1 Intake (Claude structured output, Whisper) | `agents.py → IntakeAgent`, `llm.py` (forced tool use), `/api/voice` (optional faster-whisper) and browser mic |
| 2 Orchestrator | `engine.py → Engine.handle` routes each event to its agent |
| 3 Technician (absences, learned speeds, P50/P80) | `TechnicianAgent`: away time plus a buffer; log-normal P50/P80 job times (`estimate`); running work is split so the car leaves the lift |
| 4 Parts (vendor vs branches) | `PartsAgent`: each option is scored by a what-if re-solve; evening check for tomorrow's parts |
| 5 No-show (booking history only) | `NoShowAgent` + `noshow_model.py`: calibrated XGBoost (or logistic regression) on lead days, slot hour, reminder reply, reschedules |
| 6 Walk-in triage | `TriageAgent`: hard safety-word rule first, Claude for unclear cases, Gamma–Poisson walk-in forecast, live quotes, elastic buffer |
| 7 Optimizer | `optimizer.py`: CP-SAT flexible job shop with optional intervals, NoOverlap on bays/techs/cars, Cumulative on tools, precedence, pins, 15-min freeze, 4-level lexicographic objective, warm start |
| 8a Guardian | `Engine.guardian_check` / `ripple`: auto-apply small changes; ask the manager when a customer becomes late by more than 15 min or the plan churns too much |
| 8b Communicator | `CommunicatorAgent` + `whatsapp.py`: customer/tech/branch messages (Twilio when configured), one-tap "ready on time?" |
| 9 Feedback Router | `FeedbackRouterAgent.run`: speeds (EMA + blending), customer weights from 👎, stability from rejections, no-show retrain, walk-in rates; **validated on simulated days before going live** |
| Readiness gate, tool lock/unlock | `Engine.gate`, `_start`, `_finish` |
| Deadlock watchdog | `Engine.watchdog` (cycle detection in the wait-for graph) |
| Manager pins / approval | `/api/pin`, `/api/pending/approve` |
| Ghost plans | **Phase 2, not built** |

### Every technology in the deck, in the code

`GET /api/stack` (no sign-in) and **System status** on the manager screen show which of these are active right now.

| Deck technology | Where | What it does |
|---|---|---|
| Claude API (tool use, structured output) | `llm.py`, `agents.py → IntakeAgent.parse`, `TriageAgent.classify`, `CommunicatorAgent.polish`, `lang.reply`, `ideas.py` | Reads messy English/Hindi/Hinglish messages into events; writes replies; suggests ideas that CP-SAT then checks. Never makes scheduling decisions |
| Whisper | `voice.py`, `POST /api/voice`, `POST /api/voice/mechanic`, `frontend/src/speech.js` | Server-side speech-to-text for browsers without speech recognition (`requirements-voice.txt`) |
| Google OR-Tools CP-SAT | `optimizer.py` | Every scheduling decision: 4-level lexicographic model |
| XGBoost | `noshow_model.py`, `NoShowAgent` | No-show risk from booking history, calibrated; cross-validated against logistic regression |
| scikit-learn | `noshow_model.py` | Probability calibration, 5-fold AUC/Brier, logistic-regression fallback |
| NumPy | `agents.synthetic_booking_history`, `simulate.py`, `stats.py` | Booking history, random streams, statistics |
| SciPy | `stats.py` | Gamma–Poisson walk-in forecast with credible intervals, log-normal P50/P80 job times, Wilcoxon + bootstrap for the benchmark |
| Optuna | `tune.py`, `GET /api/tuning` | Network-wide weights tuned on simulated days (TPE, median pruning), used only if they win on held-out days |
| Python · FastAPI · Pydantic | `api.py` | REST API, request validation, background work off the event loop |
| SQLite (demo) / PostgreSQL | `db.py`, `users.py`, `store.py`, `migrate_sqlite_to_pg.py` | SQLAlchemy Core; `DATABASE_URL` picks the database |
| WebSockets | `api.py → /ws`, `frontend/src/api.js → openLive` | Live push to every screen |
| React · Vite · Tailwind · vis-timeline | `frontend/src/` (`Gantt.jsx` lazy-loaded) | Manager board, mechanic and customer phones, Gantt |
| SimPy | `simulate.py → run_day` | Simulated days for the benchmark, tuning and end-of-day validation |
| pytest | `backend/tests/` | `cd backend && PYTHONPATH=. pytest -q` |
| WhatsApp via Twilio | `whatsapp.py`, `CommunicatorAgent.send`, `/api/whatsapp/inbound`, `/api/whatsapp/status` | Real messages to allow-listed numbers; simulated otherwise |
| Docker | `Dockerfile`, `docker-compose.yml`, `render.yaml` | One-container app; Compose with PostgreSQL; Render blueprint |

### 3b. Plugs into the dealer system (illustrative)

*Torque plugs into the dealer system's service module: repair orders in, dispatch plan out. The service advisor keeps working in the DMS; Torque reads the day's repair orders (op codes, flat-rate hours, parts in stock), plans technicians and bays with CP-SAT, and sends each repair-order line's technician, bay, times and status back as the day changes.*

| | |
|---|---|
| In | `POST /api/dms/import` with repair orders: RO number, customer, vehicle, waiter/drop-off/fleet/internal, arrival and promised time, lines with op code, labour hours and parts (in stock or not) |
| Out | `GET /api/dms/schedule`: per RO line, technician, bay, start, end, status (scheduled, in progress, completed, not today) |
| Updates | After every change, lines whose status, technician, bay or times changed are POSTed to `TORQUE_DMS_WEBHOOK_URL` |
| Mapping | `dms/adapter.py → OP_CODES`: op codes to Torque operations; unknown codes are planned as an inspection, with a warning |
| Sample | `backend/samples/repair_orders_day.json` (made-up data) |

This is **not Tekion's real API**, which we don't have. It shows the shape of the integration with typical DMS fields.

### 3c. Claude proposes, CP-SAT checks

**Ask for ideas** on the manager screen: Claude reads the cars closest to their promise and suggests up to 3 reassignments in plain language. It never changes the plan. Each idea is re-solved by CP-SAT with that choice forced and scored with the optimizer's own lateness cost, and the manager can **Apply** it only if that check proves it lowers the cost (a fresh check runs again on apply). In our test run Claude suggested three plausible moves: one would have cost ₹2,860 more, one gave AC work to a technician without the AC skill (rejected), and one brought no gain. Without Claude, the same check runs on rule-based ideas. `POST /api/ideas`, `POST /api/ideas/{id}/apply` (`ideas.py`).

### 3d. Optimizer guarantees

- **Never worse than the rule.** Every solve also builds the earliest-due-date plan (it is CP-SAT's warm start). If CP-SAT runs out of time before beating it on emergencies and promises (scored exactly as the model scores them), the rule plan is used, and the log says so.
- **Jobs about to start don't move** (15-minute freeze), also when the rule plan is used.
- **Fair over the whole day:** workload balance counts work already done, not only what is left.
- **Hard rules are never traded off:** skills, bay equipment, tools, lunch, absences, operation order and manager pins are constraints, not penalties.

---

## 4. Honest results (simulated)

90 simulated days (seeds 1–90), produced by `TORQUE_REPEATABLE=1 python -m torque.simulate --days 90` (SimPy driver), so every run gives exactly these numbers. Every method faces the same disruptions and the same real job times. These are **simulations, not measurements from a real workshop**.

| Method | Day cost (penalties) ↓ | Profit/day ↑ | Waiting customers on time | All cars on time | Cars finished/day | Tech productivity | Worst lateness |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Torque** | **₹13,658** | **₹35,818** | 82% | 77.5% | 8.0 | **63%** | **49 min** |
| Earliest due date (rule) | ₹14,437 | ₹30,459 | **83%** | **80%** | 7.6 | 61% | 57 min |
| First come first served | ₹18,845 | ₹27,043 | 61% | 74% | 7.5 | 62% | 56 min |
| Flat scoring (old reward) | ₹16,342 | ₹35,664 | 61% | 70% | **8.4** | 60% | 81 min |

Paired comparison per day (Torque minus the other method): Wilcoxon signed-rank test, and a bootstrap 95% confidence interval of the mean difference (`significance` in `benchmark_results.json`).

| Torque vs | Day cost difference | p | Profit difference | p |
|---|---|---:|---|---:|
| Earliest due date | −₹779 (95% CI −₹2,729 to +₹1,147) | 0.32 | **+₹5,360** (CI +₹2,639 to +₹8,064) | 0.0007 |
| First come first served | **−₹5,187** (CI −₹8,030 to −₹2,143) | 0.0001 | **+₹8,775** (CI +₹4,898 to +₹12,365) | <0.001 |
| Flat scoring | −₹2,683 (CI −₹5,950 to +₹459) | 0.24 | +₹154 (CI −₹3,211 to +₹3,753) | 0.89 |

What this supports:

- **Against first come first served:** 28% lower penalty cost and 32% more profit per simulated day. Both are statistically clear.
- **Against earliest due date:** **18% more profit** (clear), because Torque finishes more cars (8.0 vs 7.6). The 5% lower penalty cost is **not** statistically significant, and EDD delivers slightly more cars on time overall (80% vs 77.5%).
- **Against the old flat scoring:** far more waiting customers on time (82% vs 61%) and a shorter worst delay (49 vs 81 min); cost and profit differences are not significant.
- **Speed** (13th-gen i7 laptop, repeatable mode): morning plan about 0.19 s; slowest Torque solve in the benchmark 0.38 s.
- **Impact in rupees** (`python -m torque.impact`, simulated, 300 working days): against earliest due date about **₹5,360 more profit per day** (95% CI ₹2,639–₹8,064), roughly **₹16 lakh a year per workshop** or ₹1.6 crore across 10 workshops. Against first come first served about ₹8,775 more per day (₹26 lakh a year). These multiply simulated days by assumptions; they are not measurements. The dashboard's Benchmark tab shows the table.
- **Scale** (`python -m torque.stress --sizes 8 20 40 80 --runs 5`, bigger generated days, laptop). Re-plan after a disruption, median / 95th percentile: 8 cars 0.18 / 0.37 s, 20 cars 1.1 / 3.2 s, 40 cars 3.9 / 5.5 s, 80 cars 4.5 / 7.0 s. **The "under 0.4 s" claim holds only for the 8-car day.** Plan quality with a 2 s budget for the morning plan ("adaptive"): better than the earliest-due-date rule at 20 cars (₹0 vs ₹892 lateness cost) and 40 cars (₹5,214 vs ₹9,458, and no car left unfinished vs 0.4); **equal at 80 cars**, where the "never worse than the rule" guarantee keeps the rule plan because the solver can't beat it in time. Bigger workshops would need a longer solve budget or splitting the day by bay groups.
- **Optuna tuning did not help yet.** Two studies, both checked on unseen days: 40 trials on 8 training days (training cost ₹24,323 → ₹10,988, but held-out ₹30,641 vs ₹28,405 with the defaults), then 30 trials on 20 training days (training ₹20,944 → ₹14,308, held-out ₹19,916 vs ₹18,324). Both overfit, so the app keeps the built-in weights. The held-out check is what stops a lucky fit from going live (`backend/tuned_weights.json`, shown under *End-of-day learning* and in System status).
- **No-show model:** on our synthetic booking history, logistic regression cross-validates slightly better than XGBoost (AUC 0.75 vs 0.72), as expected since that history is generated from a logistic formula. XGBoost is the default as planned; switch with `TORQUE_NOSHOW_MODEL=logreg`.

---

## 5. Project layout
```
backend/torque/   models, scenario, optimizer, baselines, engine, agents, llm, simulate, store, api, record_demo,
                  auth (sign-in), roles (mechanic/customer views), lang (language detection + replies),
                  users (accounts), db (SQLAlchemy tables), speed (Windows throttling opt-out),
                  noshow_model (XGBoost), stats (SciPy), tune (Optuna), impact, stress, dms/ (dealer adapter), ideas, voice (Whisper), whatsapp (Twilio), settings, changes (previous plan vs new), faults (demo switches), autopilot (scripted demo), record_video
backend/tests/    pytest suite
frontend/src/     Login, App (manager), MechanicApp, CustomerApp, Presenter, Gantt, ChangeList, FaultPanel, OfflineBanner, Autopilot, Join (QR), speech, i18n
demo_page/        hosted replay page (index.html + demo.json)
```
The API key stays in `backend/.env`, which is git-ignored. Never commit it.
