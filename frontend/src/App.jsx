import React, { Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import ChangeList from "./ChangeList.jsx";

// vis-timeline is large: load it after the first screen so the main bundle stays small
const Gantt = lazy(() => import("./Gantt.jsx"));
import FaultPanel from "./FaultPanel.jsx";
import OfflineBanner from "./OfflineBanner.jsx";
import { AutopilotControls, CaptionBanner } from "./Autopilot.jsx";
import { useSpeech } from "./speech.js";
import { JoinQR } from "./Join.jsx";
import { api, clock, net, openLive } from "./api";
import { Logo } from "./Login.jsx";

const AGENT_COLORS = {
  A1: "bg-blue-100 text-blue-800", A2: "bg-slate-200 text-slate-700", A3: "bg-violet-100 text-violet-800",
  A4: "bg-violet-100 text-violet-800", A5: "bg-violet-100 text-violet-800", A6: "bg-blue-100 text-blue-800",
  A7: "bg-teal-100 text-teal-800", A8a: "bg-blue-100 text-blue-800", A8b: "bg-blue-100 text-blue-800",
  A9: "bg-pink-100 text-pink-800", GATE: "bg-teal-50 text-teal-700", WD: "bg-pink-100 text-pink-800",
  SYS: "bg-slate-100 text-slate-600",
};

const EXAMPLES = [
  "Ravi ki Swift ka water pump nahi hai, part missing",
  "Arun road test pe ja raha hai, aadha ghanta",
  "Vikram nahi aaya, no show",
  "Walk-in: brakes failed, car not stopping properly",
  "Pooja ki Baleno mein rear wiper motor bhi chahiye, ₹1800",
  "Arun wapas aa gaya",
  "दीपा आधा घंटा ब्रेक पे जा रही है",
];

function Card({ title, children, right, className = "" }) {
  return (
    <div className={`bg-white rounded-xl border border-slate-200 shadow-sm ${className}`}>
      {title && (
        <div className="flex items-center justify-between px-4 pt-3 pb-2">
          <h3 className="text-[13px] font-semibold text-slate-700">{title}</h3>
          {right}
        </div>
      )}
      <div className="px-4 pb-3">{children}</div>
    </div>
  );
}

function Metric({ label, value, sub, good }) {
  return (
    <div className="bg-white rounded-xl border border-slate-200 px-4 py-2.5 shadow-sm min-w-0">
      <div className="text-[11px] text-slate-500 truncate">{label}</div>
      <div className={`text-xl font-bold ${good === false ? "text-cred" : good ? "text-teal" : "text-navy"}`}>{value}</div>
      {sub && <div className="text-[10.5px] text-slate-400 truncate">{sub}</div>}
    </div>
  );
}

function Btn({ children, onClick, kind = "default", disabled, className = "" }) {
  const k = {
    default: "bg-white border-slate-300 text-slate-700 hover:bg-slate-50",
    primary: "bg-teal border-teal text-white hover:brightness-110",
    dark: "bg-navy border-navy text-white hover:brightness-125",
    danger: "bg-cred border-cred text-white hover:brightness-110",
    amber: "bg-amber border-amber text-white hover:brightness-105",
  }[kind];
  return (
    <button disabled={disabled} onClick={onClick}
      className={`px-3 py-1.5 rounded-lg border text-[12.5px] font-semibold transition disabled:opacity-40 ${k} ${className}`}>
      {children}
    </button>
  );
}

function Ripple({ r }) {
  if (!r) return null;
  const cust = (r.delayed || []).filter((d) => d.type !== "internal");
  return (
    <div className="text-[12px] text-slate-600 space-y-1">
      <div className="flex gap-3 flex-wrap">
        <span><b>{cust.length}</b> customer(s) finish later</span>
        <span><b>{r.newly_late?.length || 0}</b> become late</span>
        <span><b>{r.techs_reassigned}</b> reassigned</span>
        <span>cost change <b className={r.cost_delta > 0 ? "text-cred" : "text-teal"}>₹{r.cost_delta.toLocaleString("en-IN")}</b></span>
      </div>
      {cust.length > 0 && (
        <div className="text-[11.5px] text-slate-500">
          {cust.slice(0, 5).map((d) => `${d.customer} +${d.minutes} min (now ${d.new_finish})`).join(" · ")}
        </div>
      )}
      {r.postponed?.length > 0 && <div className="text-cred text-[11.5px]">Moved to tomorrow: {r.postponed.map((p) => p.customer).join(", ")}</div>}
    </div>
  );
}

export default function App({ user, token, onLogout, embedded = false }) {
  const [snap, setSnap] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [view, setView] = useState("bay");
  const [text, setText] = useState("");
  const [selected, setSelected] = useState(null);
  const [playing, setPlaying] = useState(false);
  const [tab, setTab] = useState("cars");
  const [bench, setBench] = useState(null);
  const [tuning, setTuning] = useState(null);
  const [eod, setEod] = useState(null);
  const [whyText, setWhyText] = useState(null);
  const busyRef = useRef(false);
  const [showChanges, setShowChanges] = useState(false);
  const [flash, setFlash] = useState(false);
  const seenVersion = useRef(null);

  const run = async (fn) => {
    if (busyRef.current) return;
    busyRef.current = true; setBusy(true); setErr(null);
    try {
      const s = await fn();
      if (s?.queued) { s.sent.then((x) => x?.blocks && setSnap(x)).catch((e) => setErr(e.message)); return; }
      if (s && s.blocks) setSnap(s);
      return s;
    } catch (e) { setErr(e.message); }
    finally { busyRef.current = false; setBusy(false); }
  };

  useEffect(() => { run(api.state); api.benchmark().then(setBench).catch(() => {}); api.tuning().then(setTuning).catch(() => {}); }, []);

  // live updates over WebSocket (signed with the manager's token)
  useEffect(() => openLive(token, (d) => { if (!busyRef.current && d.blocks) setSnap(d); }), [token]);

  // auto-play: 5 workshop minutes every 0.8 s
  useEffect(() => {
    if (!playing) return;
    const id = setInterval(() => {
      if (snap && snap.now >= 540) { setPlaying(false); return; }
      if (net.state().online && !busyRef.current && !snap?.pending && !Object.keys(snap?.quotes || {}).length) run(() => api.advance(5));
    }, 800);
    return () => clearInterval(id);
  }, [playing, snap]);

  // show the previous plan for 8 s whenever a new plan arrives (not for the one already there on load)
  const version = snap?.changes?.version;
  useEffect(() => {
    if (version === undefined) return;
    const first = seenVersion.current === null;
    seenVersion.current = version;
    const moved = !first && snap.changes.items.length > 0;
    setFlash(moved);
    if (!moved) return;
    const id = setTimeout(() => setFlash(false), 8000);
    return () => clearTimeout(id);
  }, [version]);

  const autopilotOn = !!snap?.autopilot?.active;
  useEffect(() => { if (autopilotOn) setPlaying(false); }, [autopilotOn]);

  const sendText = async (t) => {
    const msg = (t ?? text).trim();
    if (!msg) return;
    setText("");
    await run(() => api.intake(msg));
  };

  const [listening, mic] = useSpeech(/[\u0900-\u097F]/.test(text) ? "hi" : "en",
    (t) => { setText(t); sendText(t); }, {
      upload: (blob, lang) => run(() => api.voice(blob, lang)),  // browsers without speech recognition
      onError: (why) => setErr(why === "blocked" ? "Microphone blocked by the browser. You can type instead."
        : "Voice isn't available in this browser or on this server. You can type instead."),
    });

  const sel = useMemo(() => snap?.blocks.find((b) => b.id === selected), [snap, selected]);
  const notArrived = useMemo(() => (snap?.jobs || []).filter((j) => j.status === "booked" && j.type !== "internal"), [snap]);
  const withParts = useMemo(() => (snap?.jobs || []).filter((j) => j.ops.some((o) => o.parts?.length && ["waiting", "running"].includes(o.status))), [snap]);
  const inShop = useMemo(() => (snap?.jobs || []).filter((j) => j.status === "arrived" && j.type !== "internal"), [snap]);

  if (!snap) return <div className="p-10 text-slate-500">{err ? `Can't reach the backend: ${err}` : "Loading Torque…"}</div>;
  const m = snap.metrics;
  const quotes = Object.values(snap.quotes || {});

  return (
    <div className="min-h-screen flex flex-col">
      {/* header */}
      <header className="bg-navy text-white px-5 py-3 flex flex-wrap items-center gap-x-5 gap-y-2">
        <div className="flex items-center gap-2.5">
          <Logo size={28} />
          <div>
            <div className="font-display text-[22px] font-bold leading-none">Torque</div>
            <div className="text-[11px] text-[#a8a7a2]">Patna Motors · 9 agents · plan v{snap.plan_version}</div>
          </div>
        </div>
        {!embedded && (
          <nav className="flex gap-1 text-[13px]" aria-label="Manager">
            <span className="px-3 py-1.5 rounded-md bg-navy2 font-semibold">Today</span>
            <a href="#presenter" className="px-3 py-1.5 rounded-md text-[#c9c8c3] hover:text-white">Presenter view</a>
          </nav>
        )}
        <div className="ml-auto flex items-center gap-2">
          <span className={`text-[11px] px-2 py-1 rounded-md ${snap.llm ? "bg-teal/20 text-teal-200" : "bg-white/10 text-slate-300"}`}>
            Claude: {snap.llm ? "on" : "off (rule fallback)"}
          </span>
          <div className="text-right mr-2">
            <div className="text-[26px] font-bold leading-none tabular-nums">{snap.clock}</div>
            <div className="text-[10.5px] text-slate-400">workshop clock</div>
          </div>
          {!embedded && <JoinQR />}
          {!embedded && <AutopilotControls ap={snap.autopilot} onAction={(a) => run(() => api.autopilot(a))} />}
          <Btn kind={playing ? "amber" : "primary"} onClick={() => setPlaying(!playing)} disabled={snap.now >= 540 || autopilotOn}>
            {playing ? "❚❚ Pause" : "▶ Play"}
          </Btn>
          <Btn onClick={() => run(() => api.advance(15))} disabled={busy || snap.now >= 540}>+15 min</Btn>
          <Btn onClick={() => run(() => api.advance(60))} disabled={busy || snap.now >= 540}>+1 hr</Btn>
          <Btn kind="dark" className="border-white/30" onClick={() => { setPlaying(false); setEod(null); setWhyText(null); setSelected(null); run(api.reset); }}>Reset day</Btn>
          <Btn kind="amber" onClick={async () => { setPlaying(false); const r = await run(api.endOfDay); if (r) { setEod(r.result); setTab("learning"); } }} disabled={busy}>
            End of day · Agent 9
          </Btn>
          {!embedded && user && (
            <span className="flex items-center gap-2 ml-2 pl-3 border-l border-white/20 text-[13px]">
              <span className="text-[#c9c8c3]">{user.name} (manager)</span>
              <button onClick={onLogout} className="underline">Sign out</button>
            </span>
          )}
        </div>
      </header>

      {!embedded && <CaptionBanner ap={snap.autopilot} />}
      <OfflineBanner text="Offline — reconnecting… showing the last plan." queuedText={(n) => `${n} action${n === 1 ? "" : "s"} waiting to send`} />
      {err && <div className="bg-red-50 text-cred text-[12.5px] px-5 py-1.5 border-b border-red-200">{err}</div>}

      {/* metrics */}
      <div className="grid grid-cols-7 gap-3 px-5 pt-3">
        <Metric label="Technician productivity" value={`${m.tech_productivity}%`} sub="busy ÷ available time" />
        <Metric label="Bay utilization" value={`${m.bay_utilization}%`} sub="service bays, full day" />
        <Metric label="Waiting customers on time" value={m.waiters_on_time} good={m.waiters_on_time_pct >= 100} sub="projected" />
        <Metric label="All cars on time" value={`${m.on_time_pct}%`} good={m.on_time_pct >= 95} sub="projected" />
        <Metric label="Worst lateness" value={`${m.worst_lateness} min`} good={m.worst_lateness === 0} />
        <Metric label="Profit today" value={`₹${(m.profit / 1000).toFixed(1)}k`} sub={`penalties ₹${m.penalties.toLocaleString("en-IN")}`} />
        <Metric label="Last re-plan" value={m.last_solve_s != null ? `${m.last_solve_s.toFixed(2)} s` : "–"} good={m.last_solve_s != null && m.last_solve_s <= 2} sub={`avg ${m.avg_solve_s}s · CP-SAT`} />
      </div>

      <div className="flex-1 grid grid-cols-12 gap-3 p-5 pt-3 min-h-0">
        {/* left: gantt + bottom tabs */}
        <div className="col-span-8 flex flex-col gap-3 min-h-0">
          <Card title="Live plan" right={
            <div className="flex items-center gap-3">
              <div className="flex gap-2 text-[10.5px] text-slate-500">
                <span className="flex items-center gap-1"><i className="w-2.5 h-2.5 rounded-sm bg-amber inline-block" />waiting customer</span>
                <span className="flex items-center gap-1"><i className="w-2.5 h-2.5 rounded-sm bg-cblue inline-block" />drop-off</span>
                <span className="flex items-center gap-1"><i className="w-2.5 h-2.5 rounded-sm bg-cpurple inline-block" />fleet</span>
                <span className="flex items-center gap-1"><i className="w-2.5 h-2.5 rounded-sm bg-cred inline-block" />emergency</span>
                <span className="flex items-center gap-1"><i className="w-2.5 h-2.5 rounded-sm bg-slate-400 inline-block" />internal (pausable)</span>
                <span>faded = done · teal ring = running · striped = planned · dashed = previous plan</span>
              </div>
              <button aria-pressed={showChanges} onClick={() => setShowChanges(!showChanges)}
                className={`px-2.5 py-1 text-[11.5px] rounded-md border font-semibold whitespace-nowrap ${showChanges ? "bg-hot border-hot text-white" : "border-slate-300 text-slate-600"}`}>
                Show changes{snap.changes.items.length ? ` (${snap.changes.items.length})` : ""}
              </button>
              <div className="flex bg-slate-100 rounded-lg p-0.5">
                {["bay", "tech"].map((v) => (
                  <button key={v} onClick={() => setView(v)}
                    className={`px-2.5 py-1 text-[11.5px] rounded-md font-semibold ${view === v ? "bg-white shadow text-navy" : "text-slate-500"}`}>
                    {v === "bay" ? "By bay" : "By technician"}
                  </button>
                ))}
              </div>
            </div>
          }>
            <div className="h-[330px]"><Suspense fallback={<div className="h-full grid place-items-center text-slate-400 text-[12px]">Loading the plan…</div>}><Gantt snap={snap} view={view} selected={selected} changes={showChanges || flash ? snap.changes.items : null}
              onSelect={(id) => { setSelected(id); setWhyText(null); }} /></Suspense></div>
            {snap.unplanned?.length > 0 && <div className="text-[11.5px] text-cred mt-1">Not planned today: {snap.unplanned.join(", ")}</div>}
          </Card>

          <Card className="flex-1 min-h-0" title={
            <div className="flex gap-1">
              {[["cars", "Cars today"], ["messages", `Messages (${snap.messages.length})`], ["bench", "Benchmark"], ["learning", "End-of-day learning"]].map(([k, l]) => (
                <button key={k} onClick={() => setTab(k)} className={`px-3 py-1 rounded-md text-[12px] font-semibold ${tab === k ? "bg-navy text-white" : "text-slate-500 hover:bg-slate-100"}`}>{l}</button>
              ))}
            </div>
          }>
            <div className="max-h-[260px] overflow-auto">
              {tab === "cars" && (
                <table className="w-full text-[12px]">
                  <thead className="text-slate-500 text-left sticky top-0 bg-white">
                    <tr><th className="py-1">Car</th><th>Customer</th><th>Type</th><th>Status</th><th>Promised</th><th>Projected</th><th>Late</th><th>No-show risk</th><th>Ready on time?</th></tr>
                  </thead>
                  <tbody>
                    {snap.jobs.map((j) => (
                      <tr key={j.id} className="border-t border-slate-100">
                        <td className="py-1 font-semibold">{j.emergency && "🚨 "}{j.car}</td>
                        <td>{j.customer}</td>
                        <td className="capitalize">{j.type}</td>
                        <td className={j.status === "cancelled" ? "text-cred" : ""}>{j.status === "cancelled" ? "no-show" : j.status}</td>
                        <td>{j.promised_clock}</td>
                        <td>{j.finish_clock}</td>
                        <td className={j.late ? "text-cred font-semibold" : "text-teal"}>{j.late == null ? "–" : j.late ? `${j.late} min` : "on time"}</td>
                        <td>{j.type === "internal" ? "–" : `${Math.round(j.no_show_risk * 100)}%`}</td>
                        <td>
                          {j.status === "done" && j.type !== "internal" ? (
                            j.rating ? (j.rating === "up" ? "👍" : "👎") : (
                              <span className="flex gap-1">
                                <button className="px-1.5 rounded bg-slate-100" onClick={() => run(() => api.rate(j.id, "up"))}>👍</button>
                                <button className="px-1.5 rounded bg-slate-100" onClick={() => run(() => api.rate(j.id, "down"))}>👎</button>
                              </span>)
                          ) : "–"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {tab === "messages" && (
                <div className="space-y-1.5">
                  {[...snap.messages].reverse().map((x, i) => (
                    <div key={i} className="text-[12px] flex gap-2">
                      <span className="text-slate-400 w-16 shrink-0">{x.time}</span>
                      <span className="text-[10.5px] px-1.5 py-0.5 rounded bg-green-50 text-green-700 h-fit shrink-0">{x.role} · {x.to}</span>
                      <span className={`text-[10.5px] h-fit shrink-0 ${x.channel === "WhatsApp (Twilio)" ? "text-green-700 font-semibold" : "text-slate-400"}`}>{x.channel}{x.status ? ` · ${x.status}` : ""}{x.error ? ` · ${x.error}` : ""}</span>
                      <span className="text-slate-700">{x.text}</span>
                    </div>
                  ))}
                  {!snap.messages.length && <div className="text-slate-400 text-[12px]">No messages yet.</div>}
                </div>
              )}
              {tab === "bench" && <Benchmark bench={bench} />}
              {tab === "learning" && (
                eod ? (
                  <div className="text-[12.5px] space-y-2">
                    {eod.validated && (
                      <div className={`p-2 rounded-lg ${eod.accepted ? "bg-teal-50 text-teal-800" : "bg-amber-50 text-amber-800"}`}>
                        Tested on simulated days: current settings ₹{eod.score_current?.toLocaleString("en-IN")} vs proposed ₹{eod.score_proposed?.toLocaleString("en-IN")} →
                        <b> {eod.accepted ? "updates went live" : "updates rejected"}</b>
                      </div>
                    )}
                    <table className="w-full">
                      <thead className="text-slate-500 text-left"><tr><th>Routed to</th><th>Signal</th><th>Update</th><th>Live</th></tr></thead>
                      <tbody>{eod.report.map((r, i) => (
                        <tr key={i} className="border-t border-slate-100"><td className="py-1 font-semibold">Agent {r.agent}</td><td>{r.signal}</td><td>{r.update}</td><td>{r.live ? "✅" : "—"}</td></tr>
                      ))}</tbody>
                    </table>
                  </div>
                ) : <div className="text-slate-400 text-[12px]">Run “End of day · Agent 9” to see what the system learns from today.</div>
              )}
              {tab === "learning" && <TuningSummary t={tuning} />}
            </div>
          </Card>
        </div>

        {/* right column */}
        <div className="col-span-4 flex flex-col gap-3 min-h-0">
          <Card title="Tell Torque what happened" right={<span className="text-[10.5px] text-slate-400">Agent 1 · Intake</span>}>
            <div className="flex gap-2">
              <input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && sendText()}
                placeholder="Type or speak: English, Hindi or Hinglish…" className="flex-1 border border-slate-300 rounded-lg px-3 py-1.5 text-[13px] outline-none focus:border-teal" />
              <Btn onClick={mic} kind={listening ? "danger" : "default"} className={listening ? "pulse" : ""}>{listening ? "● Listening" : "🎤"}</Btn>
              <Btn kind="primary" onClick={() => sendText()} disabled={busy}>Send</Btn>
            </div>
            <div className="flex flex-wrap gap-1.5 mt-2">
              {EXAMPLES.map((x) => (
                <button key={x} onClick={() => sendText(x)} disabled={busy}
                  className="text-[11px] px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 hover:bg-slate-200">{x}</button>
              ))}
            </div>
          </Card>

          <IdeasCard run={run} busy={busy} />

          <QuickActions snap={snap} busy={busy} run={run} notArrived={notArrived} withParts={withParts} inShop={inShop} />

          {snap.pending && (
            <Card title="⚠ Guardian: approval needed" className="border-amber ring-2 ring-amber/40">
              <div className="text-[12.5px] mb-1"><b>{snap.pending.reason}</b> — {snap.pending.why}</div>
              <Ripple r={snap.pending.ripple} />
              <div className="flex gap-2 mt-2"><Btn kind="primary" onClick={() => run(api.approve)}>Approve</Btn><Btn onClick={() => run(api.reject)}>Keep current plan</Btn></div>
            </Card>
          )}

          {quotes.map((q) => (
            <Card key={q.id} title={`Walk-in live quote: ${q.car}`} className={q.urgent ? "ring-2 ring-cred/40" : ""}>
              <div className="text-[12.5px] space-y-1">
                <div>{q.urgent ? <b className="text-cred">URGENT (safety rule)</b> : "Routine"} · {q.category} · classified by {q.classified_by}</div>
                <div>Steps: {q.steps.join(" → ")}</div>
                <div className="text-[15px]">Start <b>{q.start_clock}</b> · Ready <b>{q.finish_clock}</b></div>
                {q.buffer && <div className="text-teal-700">Elastic buffer: pause “{q.buffer.op}” on the {q.buffer.car} to free the bay now.</div>}
                <Ripple r={q.ripple} />
              </div>
              <div className="flex gap-2 mt-2">
                <Btn kind="primary" disabled={q.start == null} onClick={() => run(() => api.acceptQuote(q.id))}>Accept</Btn>
                <Btn onClick={() => run(() => api.declineQuote(q.id))}>Decline</Btn>
              </div>
            </Card>
          ))}

          {snap.approvals.map((a) => (
            <Card key={a.id} title="Customer approval pending (Agent 8b)">
              <div className="text-[12.5px]">{a.description} · ₹{a.cost.toLocaleString("en-IN")} · ~{a.minutes} min</div>
              <div className="text-[11.5px] text-slate-500">Simulate the customer's WhatsApp reply. The bay isn't held while they decide.</div>
              <div className="flex gap-2 mt-2"><Btn kind="primary" onClick={() => run(() => api.answer(a.id, true))}>Customer: YES</Btn><Btn onClick={() => run(() => api.answer(a.id, false))}>Customer: NO</Btn></div>
            </Card>
          ))}

          {sel && <SelectedOp sel={sel} snap={snap} run={run} whyText={whyText} setWhyText={setWhyText} />}

          <FaultPanel faults={snap.faults} llm={snap.llm} run={run} />
          <SystemStatus />
          <DealerSystem run={run} />

          <Card title="What changed" right={<span className="text-[10.5px] text-slate-400">previous plan → new plan</span>}>
            <ChangeList history={snap.change_history} />
          </Card>

          <Card title="Agent activity" className="flex-1 min-h-0" right={<span className="text-[10.5px] text-slate-400">newest first</span>}>
            <div className="overflow-auto max-h-[420px] space-y-1.5 pr-1">
              {[...snap.log].reverse().map((l, i) => (
                <div key={i} className="text-[12px] leading-snug">
                  <span className="text-slate-400 mr-1.5">{l.time}</span>
                  <span className={`text-[10.5px] px-1.5 py-0.5 rounded font-semibold mr-1.5 ${AGENT_COLORS[l.agent] || "bg-slate-100"}`}>{l.agent_name}</span>
                  <span className={l.kind === "warn" ? "text-cred" : "text-slate-700"}>{l.text}</span>
                </div>
              ))}
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}

function QuickActions({ snap, busy, run, notArrived, withParts, inShop }) {
  const [partCar, setPartCar] = useState("");
  const [nsCar, setNsCar] = useState("");
  const [tech, setTech] = useState("arun");
  const [mins, setMins] = useState(30);
  const [walk, setWalk] = useState("brakes failed, car not stopping properly");
  const [xCar, setXCar] = useState("");
  const techs = snap.techs.filter((t) => t.id !== "manoj");
  const row = "flex gap-2 items-center";
  const selCls = "border border-slate-300 rounded-md px-2 py-1 text-[12px] flex-1 min-w-0";
  return (
    <Card title="Disruptions" right={<span className="text-[10.5px] text-slate-400">buttons → Agent 2 · Orchestrator</span>}>
      <div className="space-y-2">
        <div className={row}>
          <span className="w-24 text-[12px] font-semibold text-amber-700">Parts delay</span>
          <select className={selCls} value={partCar} onChange={(e) => setPartCar(e.target.value)}>
            <option value="">choose car…</option>
            {withParts.map((j) => <option key={j.id} value={j.id}>{j.car} ({j.customer})</option>)}
          </select>
          <Btn disabled={busy || !partCar} onClick={() => run(() => api.event({ type: "part_delay", job: partCar }))}>Report</Btn>
        </div>
        <div className={row}>
          <span className="w-24 text-[12px] font-semibold text-amber-700">No-show</span>
          <select className={selCls} value={nsCar} onChange={(e) => setNsCar(e.target.value)}>
            <option value="">booking not arrived…</option>
            {notArrived.map((j) => <option key={j.id} value={j.id}>{j.car} ({j.customer}, {Math.round(j.no_show_risk * 100)}% risk)</option>)}
          </select>
          <Btn disabled={busy || !nsCar} onClick={() => { run(() => api.event({ type: "no_show", job: nsCar })); setNsCar(""); }}>Report</Btn>
        </div>
        <div className={row}>
          <span className="w-24 text-[12px] font-semibold text-amber-700">Walk-in</span>
          <input className={selCls} value={walk} onChange={(e) => setWalk(e.target.value)} />
          <Btn disabled={busy || !walk} onClick={() => run(() => api.event({ type: "walk_in", description: walk, customer: "Walk-in customer", car: "Walk-in car" }))}>Quote</Btn>
        </div>
        <div className={row}>
          <span className="w-24 text-[12px] font-semibold text-violet-700">Tech away</span>
          <select className={selCls} value={tech} onChange={(e) => setTech(e.target.value)}>
            {techs.map((t) => <option key={t.id} value={t.id}>{t.name}{t.available ? "" : " (away)"}</option>)}
          </select>
          <select className="border border-slate-300 rounded-md px-2 py-1 text-[12px]" value={mins} onChange={(e) => setMins(+e.target.value)}>
            {[15, 30, 45, 60, 90].map((x) => <option key={x} value={x}>{x} min</option>)}
          </select>
          <Btn disabled={busy} onClick={() => run(() => api.event({ type: "tech_away", tech, minutes: mins, reason: "road test" }))}>Away</Btn>
          <Btn disabled={busy} onClick={() => run(() => api.event({ type: "tech_back", tech }))}>Back</Btn>
        </div>
        <div className={row}>
          <span className="w-24 text-[12px] font-semibold text-blue-700">Extra work</span>
          <select className={selCls} value={xCar} onChange={(e) => setXCar(e.target.value)}>
            <option value="">car in workshop…</option>
            {inShop.map((j) => <option key={j.id} value={j.id}>{j.car} ({j.customer})</option>)}
          </select>
          <Btn disabled={busy || !xCar} onClick={() => run(() => api.event({ type: "extra_work", job: xCar, description: "Worn brake discs found", minutes: 40, cost: 2200 }))}>Found</Btn>
        </div>
      </div>
    </Card>
  );
}

function SelectedOp({ sel, snap, run, whyText, setWhyText }) {
  const [tech, setTech] = useState("");
  const [bay, setBay] = useState("");
  const [start, setStart] = useState("");
  const canChange = sel.status === "waiting";
  const tname = (id) => snap.techs.find((t) => t.id === id)?.name || "–";
  const bname = (id) => snap.bays.find((b) => b.id === id)?.name || "road";
  return (
    <Card title={`Selected: ${sel.car} · ${sel.name}`}>
      <div className="text-[12px] text-slate-600">{sel.customer} · {clock(sel.start)}–{clock(sel.end)} · {tname(sel.tech)} · {bname(sel.bay)} · {sel.status}</div>
      {canChange ? (
        <>
          <div className="flex gap-2 mt-2">
            <select className="border border-slate-300 rounded-md px-2 py-1 text-[12px] flex-1" value={tech} onChange={(e) => setTech(e.target.value)}>
              <option value="">technician…</option>
              {snap.techs.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
            <select className="border border-slate-300 rounded-md px-2 py-1 text-[12px] flex-1" value={bay} onChange={(e) => setBay(e.target.value)}>
              <option value="">bay…</option>
              {snap.bays.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
            </select>
            <input className="border border-slate-300 rounded-md px-2 py-1 text-[12px] w-20" placeholder="hh:mm" value={start} onChange={(e) => setStart(e.target.value)} />
          </div>
          <div className="flex gap-2 mt-2">
            <Btn disabled={!tech && !bay} onClick={async () => { const s = await run(() => api.whyNot(sel.id, tech || null, bay || null)); if (s?.result) setWhyText(s.result.text); }}>
              Why not {tech ? tname(tech) : bay ? bname(bay) : "…"}?
            </Btn>
            <Btn kind="dark" disabled={!tech && !bay && !start} onClick={() => {
              let st = null;
              if (start) { const [h, mm] = start.split(":").map(Number); let hh = h < 8 ? h + 12 : h; st = (hh - 9) * 60 + (mm || 0); }
              run(() => api.pin(sel.id, bay || null, tech || null, st));
            }}>📌 Pin (manager override)</Btn>
          </div>
          {whyText && <div className="mt-2 text-[12px] bg-slate-50 rounded-lg p-2 text-slate-700">{whyText}</div>}
        </>
      ) : <div className="text-[11.5px] text-slate-400 mt-1">Started or finished work can't be moved.</div>}
    </Card>
  );
}

// Claude proposes, the optimizer checks: every idea is re-solved before it can be applied
function IdeasCard({ run, busy }) {
  const [res, setRes] = useState(null);
  const [asking, setAsking] = useState(false);
  const ask = async () => {
    setAsking(true);
    try { const r = await api.ideas(); if (r) setRes(r); } catch { /* shown by run's error banner */ }
    finally { setAsking(false); }
  };
  const apply = async (id) => { const s = await run(() => api.applyIdea(id)); if (s) setRes(null); };
  return (
    <Card title="Ideas to cut lateness" right={<span className="text-[10.5px] text-slate-400">Claude proposes · CP-SAT checks</span>}>
      <div className="flex items-center gap-2">
        <Btn kind="dark" disabled={asking || busy} onClick={ask}>{asking ? "Thinking…" : "Ask for ideas"}</Btn>
        {res && <span className="text-[11px] text-slate-500">Ideas from {res.source === "Claude" ? "Claude" : "rules (Claude off)"}; each re-solved by the optimizer</span>}
      </div>
      {res && res.ideas.length === 0 && <div className="text-[12px] text-slate-500 mt-2">Nothing to move right now.</div>}
      {res && res.ideas.map((i) => (
        <div key={i.id} className="border-t border-slate-100 mt-2 pt-2 text-[12px]">
          <div className="font-semibold">{i.text || i.op}</div>
          {i.why && <div className="text-slate-500">“{i.why}”</div>}
          <div className={i.better ? "text-teal-700 font-semibold" : "text-slate-600"}>{i.verdict}{i.delays?.length ? ` · later: ${i.delays.join(", ")}` : ""}</div>
          {i.better && <Btn kind="primary" className="mt-1" disabled={busy} onClick={() => apply(i.id)}>Apply</Btn>}
        </div>
      ))}
    </Card>
  );
}

// Illustrative dealer-system adapter: import a day of repair orders, see the dispatch per RO line
function DealerSystem({ run }) {
  const [info, setInfo] = useState(null);
  const [lines, setLines] = useState(null);
  const [busy, setBusy] = useState(false);
  const importSample = async () => {
    setBusy(true);
    try {
      const sample = await api.dmsSample();
      const r = await api.dmsImport(sample.repair_orders);
      setInfo(r); setLines(r.schedule);
      await run(api.state);
    } finally { setBusy(false); }
  };
  const refresh = () => api.dmsSchedule().then((r) => setLines(r.lines)).catch(() => setLines(null));
  return (
    <details className="bg-white rounded-xl border border-slate-200 shadow-sm px-4 py-2.5">
      <summary className="cursor-pointer text-[13px] font-semibold text-slate-700">Dealer system (illustrative adapter)</summary>
      <div className="pt-2 text-[12px] flex flex-col gap-2">
        <div className="text-slate-500">Repair orders in, dispatch out. Sample data, not Tekion's real API.</div>
        <div className="flex gap-2">
          <button disabled={busy} onClick={importSample} className="px-3 py-1.5 rounded-lg bg-navy text-white font-semibold disabled:opacity-40">{busy ? "Importing…" : "Import sample day"}</button>
          <button onClick={refresh} className="px-3 py-1.5 rounded-lg border border-slate-300 font-semibold">Show dispatch</button>
        </div>
        {info && <div>{info.imported} repair orders, {info.lines} lines planned.{info.warnings.length > 0 && <span className="text-cred"> {info.warnings.length} warning(s): {info.warnings.join(" · ")}</span>}</div>}
        {lines && (
          <div className="max-h-[220px] overflow-auto">
            <table className="w-full text-[11.5px]">
              <thead className="text-slate-500 text-left sticky top-0 bg-white"><tr><th>RO · line</th><th>Op</th><th>Status</th><th>Tech</th><th>Bay</th><th>Start</th></tr></thead>
              <tbody>{lines.map((l) => (
                <tr key={l.ro_number + l.line_no} className="border-t border-slate-100">
                  <td className="py-0.5 whitespace-nowrap">{l.ro_number} · {l.line_no}</td><td>{l.op_code}</td><td>{l.status}</td>
                  <td>{l.technician || "–"}</td><td>{l.bay || "–"}</td><td className="whitespace-nowrap">{l.start || "–"}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </div>
    </details>
  );
}

// What is really running now, from /api/stack (collapsed until opened)
function SystemStatus() {
  const [stack, setStack] = useState(null);
  const load = () => api.stack().then(setStack).catch(() => {});
  return (
    <details className="bg-white rounded-xl border border-slate-200 shadow-sm px-4 py-2.5" onToggle={(e) => e.target.open && load()}>
      <summary className="cursor-pointer text-[13px] font-semibold text-slate-700">
        System status{stack && <span className="ml-2 text-[11px] text-slate-500">{stack.items.filter((i) => i.active).length}/{stack.items.length} active</span>}
      </summary>
      {!stack ? <div className="text-[12px] text-slate-400 py-2">Loading…</div> : (
        <ul className="pt-2 pb-1 flex flex-col gap-1.5">
          {stack.items.map((i) => (
            <li key={i.name} className="text-[12px] leading-snug flex gap-2">
              <span aria-hidden="true" className={`mt-1 w-2 h-2 rounded-full shrink-0 ${i.active ? "bg-good" : "bg-slate-300"}`} />
              <span><b>{i.name}</b> <span className="text-slate-500">— {i.used_for}</span><br /><span className={i.active ? "text-teal-700" : "text-slate-400"}>{i.active ? "Active" : "Inactive"}: {i.detail}</span></span>
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

// Global learning: weights tuned with Optuna on simulated days, checked on held-out days
function TuningSummary({ t }) {
  if (!t) return null;
  const rs = (v) => `₹${Math.round(v).toLocaleString("en-IN")}`;
  return (
    <div className="text-[12px] mt-3 pt-2 border-t border-slate-100">
      <div className="font-semibold text-slate-700">Network-wide weights (Optuna)</div>
      <div className={t.loaded ? "text-teal-700" : "text-slate-500"}>{t.message}</div>
      {t.available && (
        <table className="mt-1">
          <thead className="text-slate-500 text-left"><tr><th className="pr-4">Simulated days</th><th className="pr-4">Tuned</th><th>Defaults</th></tr></thead>
          <tbody>
            <tr><td className="pr-4">Training ({t.train_days} days)</td><td className="pr-4">{rs(t.train.tuned)}</td><td>{rs(t.train.default)}</td></tr>
            <tr><td className="pr-4">Held out ({t.held_out_days} days)</td><td className="pr-4 font-semibold">{rs(t.held_out.tuned)}</td><td>{rs(t.held_out.default)}</td></tr>
          </tbody>
        </table>
      )}
      {t.available && <div className="text-slate-400 mt-1">Mean day cost · {t.trials} trials ({t.pruned} stopped early) · {t.sampler} · simulated, not measured</div>}
    </div>
  );
}

function Benchmark({ bench }) {
  if (!bench) return <div className="text-slate-400 text-[12px]">No benchmark yet. Run: python -m torque.simulate --days 30</div>;
  const s = bench.summary;
  const names = { torque: "Torque", flat: "Old flat scoring", fcfs: "Manual: first come first served", edd: "Manual: earliest due date" };
  const rows = [
    ["Daily cost (lateness + SLA + unfinished)", "day_cost", (v) => `₹${Math.round(v).toLocaleString("en-IN")}`, "low"],
    ["Waiting customers on time", "waiters_on_time_pct", (v) => `${v}%`, "high"],
    ["All cars on time", "on_time_pct", (v) => `${v}%`, "high"],
    ["Late cars per day", "late_cars", (v) => v, "low"],
    ["Worst lateness (min)", "worst_lateness", (v) => v, "low"],
    ["Technician productivity", "tech_productivity", (v) => `${v}%`, "high"],
    ["Cars finished per day", "cars_done", (v) => v, "high"],
    ["Slowest re-plan (s)", "max_solve_s", (v) => v, "low"],
  ];
  const max = Math.max(...Object.values(s).map((x) => x.day_cost));
  return (
    <div className="text-[12px]">
      <div className="text-slate-500 mb-2">{bench.days} simulated days (seeded: every method faces the same disruptions). Torque beat manual EDD on {bench.torque_vs.edd.better} days, FCFS on {bench.torque_vs.fcfs.better}, old flat scoring on {bench.torque_vs.flat.better} (ties: {bench.torque_vs.flat.tie}).</div>
      <div className="space-y-1 mb-3">
        {Object.entries(s).map(([k, v]) => (
          <div key={k} className="flex items-center gap-2">
            <span className="w-52 shrink-0">{names[k]}</span>
            <div className="flex-1 bg-slate-100 rounded h-4"><div className={`h-4 rounded ${k === "torque" ? "bg-teal" : "bg-slate-400"}`} style={{ width: `${(100 * v.day_cost) / max}%` }} /></div>
            <span className="w-20 text-right font-semibold">₹{Math.round(v.day_cost).toLocaleString("en-IN")}</span>
          </div>
        ))}
        <div className="text-[10.5px] text-slate-400">Average daily cost — lower is better</div>
      </div>
      <table className="w-full">
        <thead className="text-slate-500 text-left"><tr><th>Metric</th>{Object.keys(s).map((k) => <th key={k}>{names[k].replace("Manual: ", "")}</th>)}</tr></thead>
        <tbody>{rows.map(([label, key, f, dir]) => {
          const vals = Object.values(s).map((x) => x[key]);
          const best = dir === "low" ? Math.min(...vals) : Math.max(...vals);
          return <tr key={key} className="border-t border-slate-100"><td className="py-1">{label}</td>{Object.entries(s).map(([k, v]) => <td key={k} className={v[key] === best ? "font-bold text-teal" : ""}>{f(v[key])}</td>)}</tr>;
        })}</tbody>
      </table>
      {bench.impact && <Impact impact={bench.impact} />}
      {bench.stress && <Scale stress={bench.stress} />}
    </div>
  );
}

// Benchmark differences in rupees, per day and per year (python -m torque.impact)
function Impact({ impact }) {
  const rs = (x) => `${x < 0 ? "−" : ""}₹${Math.abs(Math.round(x)).toLocaleString("en-IN")}`;
  const big = (x) => Math.abs(x) >= 1e7 ? `₹${(x / 1e7).toFixed(2)} cr` : `₹${(x / 1e5).toFixed(1)} lakh`;
  const ws = impact.assumptions.workshops;
  return (
    <div className="mt-4 pt-3 border-t border-slate-200">
      <div className="font-semibold text-slate-700">Impact in rupees</div>
      <div className="text-[11px] text-cred font-semibold mb-1">{impact.label} · {impact.assumptions.working_days_per_year} working days a year</div>
      <table className="w-full">
        <thead className="text-slate-500 text-left"><tr><th>Torque vs</th><th>Extra profit / day (95% CI)</th><th>Penalty saved / day</th>{ws.map((w) => <th key={w}>Per year, {w} shop{w > 1 ? "s" : ""}</th>)}</tr></thead>
        <tbody>{Object.values(impact.vs).map((v) => (
          <tr key={v.name} className="border-t border-slate-100">
            <td className="py-1">{v.name}</td>
            <td><b>{rs(v.profit.per_day)}</b> <span className="text-slate-400">({rs(v.profit.ci95[0])} to {rs(v.profit.ci95[1])})</span></td>
            <td>{rs(v.day_cost.per_day)} <span className="text-slate-400">({rs(v.day_cost.ci95[0])} to {rs(v.day_cost.ci95[1])})</span></td>
            {ws.map((w) => <td key={w}>{big(v.per_year[w].profit)}</td>)}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

// Re-plan time against the number of cars, with the 0.4 s line (python -m torque.stress)
function Scale({ stress }) {
  const modes = ["standard", "adaptive"].filter((m) => stress[m]);
  const sizes = Object.keys(stress[modes[0]]).map(Number).sort((a, b) => a - b);
  const W = 420, H = 150, pad = 30;
  const top = Math.max(0.5, ...modes.flatMap((m) => sizes.map((n) => stress[m][n].replan_s_p95 || 0)));
  const x = (i) => pad + (i * (W - pad - 30)) / Math.max(1, sizes.length - 1);
  const y = (v) => H - 20 - (v / top) * (H - 30);
  const color = { standard: "#6b6b66", adaptive: "#ff4a1c" };
  return (
    <div className="mt-4 pt-3 border-t border-slate-200">
      <div className="font-semibold text-slate-700">Scale: time to re-plan after a disruption</div>
      <div className="text-[11px] text-slate-500 mb-1">{stress.note} Line = median, dot = 95th percentile.</div>
      <div className="flex gap-4 items-start flex-wrap">
        <svg width={W} height={H} role="img" aria-label="Re-plan time by number of cars">
          <line x1={pad} x2={W - 10} y1={y(0.4)} y2={y(0.4)} stroke="#c4320d" strokeDasharray="4 3" />
          <text x={W - 12} y={y(0.4) - 3} fontSize="10" textAnchor="end" fill="#c4320d">0.4 s</text>
          {sizes.map((n, i) => <text key={n} x={x(i)} y={H - 5} fontSize="10" textAnchor="middle" fill="#5d5d58">{n} cars</text>)}
          <text x={4} y={12} fontSize="10" fill="#5d5d58">{top.toFixed(1)} s</text>
          {modes.map((m) => (
            <g key={m}>
              <polyline fill="none" stroke={color[m]} strokeWidth="2" points={sizes.map((n, i) => `${x(i)},${y(stress[m][n].replan_s_median)}`).join(" ")} />
              {sizes.map((n, i) => <circle key={n} cx={x(i)} cy={y(stress[m][n].replan_s_p95)} r="3" fill={color[m]} />)}
            </g>
          ))}
        </svg>
        <table className="text-[11.5px]">
          <thead className="text-slate-500 text-left"><tr><th className="pr-3">Cars</th>{modes.map((m) => <th key={m} className="pr-3">{m === "adaptive" ? "Adaptive" : "Standard"}: cost vs EDD rule</th>)}</tr></thead>
          <tbody>{sizes.map((n) => (
            <tr key={n} className="border-t border-slate-100"><td className="pr-3">{n} ({stress[modes[0]][n].ops} jobs)</td>
              {modes.map((m) => { const s = stress[m][n]; return <td key={m} className={`pr-3 ${s.lateness_cost > s.edd_lateness_cost ? "text-cred" : ""}`}>₹{s.lateness_cost.toLocaleString("en-IN")} vs ₹{s.edd_lateness_cost.toLocaleString("en-IN")}</td>; })}
            </tr>
          ))}</tbody>
        </table>
      </div>
      <div className="text-[10.5px] text-slate-400 mt-1"><span style={{ color: color.standard }}>■</span> standard (0.35 s for every plan) · <span style={{ color: color.adaptive }}>■</span> adaptive (2 s for the morning plan)</div>
    </div>
  );
}
