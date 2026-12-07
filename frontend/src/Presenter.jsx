import React, { useEffect, useState } from "react";
import App from "./App.jsx";
import MechanicApp from "./MechanicApp.jsx";
import CustomerApp from "./CustomerApp.jsx";
import { api, login, openLive } from "./api";
import { AutopilotControls, CaptionBanner } from "./Autopilot.jsx";
import { JoinQR } from "./Join.jsx";

const DEMO_PASSWORD = "torque123";

export default function Presenter({ managerSession, onExit }) {
  const [mech, setMech] = useState(null);
  const [cust, setCust] = useState(null);
  const [snap, setSnap] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [lastSolve, setLastSolve] = useState(null);

  useEffect(() => {
    login("arun", DEMO_PASSWORD).then(setMech).catch((e) => setErr(e.message));
    login("ravi", DEMO_PASSWORD).then(setCust).catch((e) => setErr(e.message));
    api.state().then(setSnap).catch(() => {});
    return openLive(managerSession.token, setSnap);
  }, []);

  const fire = async (fn) => {
    setBusy(true); setErr(null);
    try { const s = await fn(); if (s?.metrics) { setSnap(s); setLastSolve(s.metrics.last_solve_s); } }
    catch (e) { setErr(e.message); }
    finally { setBusy(false); }
  };

  const m = snap?.metrics;
  const moved = snap?.log ? [...snap.log].reverse().find((l) => /Ripple: \d+ customer/.test(l.text || "")) : null;
  const Btn = ({ children, onClick, hot }) => (
    <button disabled={busy} onClick={onClick}
      className={`h-10 px-3.5 rounded-lg text-[14px] font-semibold disabled:opacity-50 ${hot ? "bg-hot text-white" : "border border-[#555] text-[#f2f1ee]"}`}>{children}</button>
  );

  return (
    <div className="h-screen min-h-[600px] overflow-hidden bg-coal text-[#f2f1ee] px-6 py-4 flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <span className="font-display font-bold text-[24px]">Presenter view</span>
        <span className="text-[14px] text-[#a8a7a2]">Same engine, three screens, updating live · {snap?.clock}</span>
        <div className="ml-auto flex flex-wrap gap-2 items-center">
          <JoinQR />
          <AutopilotControls ap={snap?.autopilot} onAction={(a) => fire(() => api.autopilot(a))} />
          <span className="text-[13px] text-[#a8a7a2]">Fire an event:</span>
          <Btn hot onClick={() => fire(() => api.event({ type: "part_delay", job: "C1" }))}>Swift part missing</Btn>
          <Btn onClick={() => fire(() => api.event({ type: "no_show", job: "C6" }))}>No-show</Btn>
          <Btn onClick={() => fire(() => api.event({ type: "walk_in", description: "brakes failed, car not stopping", customer: "Mr. Sharma", car: "Tata Punch" }))}>Urgent walk-in</Btn>
          <Btn onClick={() => fire(() => api.event({ type: "tech_away", tech: "Arun", minutes: 30, reason: "road test" }))}>Arun away</Btn>
          <Btn onClick={() => fire(() => api.advance(15))}>+15 min</Btn>
          <Btn onClick={() => fire(() => api.reset())}>Reset</Btn>
          <button onClick={onExit} className="text-[13px] underline ml-2">Exit</button>
        </div>
      </div>
      <CaptionBanner ap={snap?.autopilot} />
      {err && <div role="alert" className="text-[#ff8a6b] text-[13px]">{err}</div>}

      <div className="grid grid-cols-[minmax(320px,380px)_minmax(0,1fr)_minmax(320px,380px)] gap-5 text-[13px] text-[#c9c8c3]">
        <div><b className="text-hot">1</b> Mechanic (Arun) — types or speaks, any language</div>
        <div className="text-center"><b className="text-hot">2</b> Manager board — agents re-plan, Guardian checks the ripple</div>
        <div><b className="text-hot">3</b> Customer (Ravi) — sees the new time</div>
      </div>

      <div className="grid grid-cols-[minmax(320px,380px)_minmax(0,1fr)_minmax(320px,380px)] grid-rows-[minmax(0,1fr)] gap-5 flex-1 min-h-0 pb-1.5">
        <div className="rounded-[26px] overflow-auto ring-[6px] ring-[#2a2a29] min-h-0 bg-paper">
          {mech ? <MechanicApp user={mech.user} token={mech.token} embedded /> : <div className="p-6 text-mut">Signing in Arun…</div>}
        </div>
        <div className="flex flex-col gap-3 min-w-0 min-h-0">
          <div className="rounded-xl overflow-auto ring-[6px] ring-[#2a2a29] bg-paper text-ink flex-1 min-h-0">
            <div style={{ zoom: 0.62, width: 1440 }}>
              <App user={managerSession.user} token={managerSession.token} embedded />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-2.5">
            <div className="bg-[#1f1f1e] rounded-xl px-3.5 py-3"><div className="text-[12px] text-[#a8a7a2]">Last re-plan</div><div className="font-display font-bold text-[26px]">{(lastSolve ?? m?.last_solve_s) != null ? `${(lastSolve ?? m.last_solve_s).toFixed(2)} s` : "–"}</div></div>
            <div className="bg-[#1f1f1e] rounded-xl px-3.5 py-3"><div className="text-[12px] text-[#a8a7a2]">Waiting customers on time</div><div className="font-display font-bold text-[26px]">{m?.waiters_on_time ?? "–"}</div></div>
            <div className="bg-[#1f1f1e] rounded-xl px-3.5 py-3"><div className="text-[12px] text-[#a8a7a2]">Worst lateness</div><div className={`font-display font-bold text-[26px] ${m && m.worst_lateness === 0 ? "text-[#7fd49b]" : ""}`}>{m ? `${m.worst_lateness} min` : "–"}</div></div>
          </div>
          {moved && <div className="text-[12px] text-[#a8a7a2] truncate">Latest: {moved.text}</div>}
        </div>
        <div className="rounded-[26px] overflow-auto ring-[6px] ring-[#2a2a29] min-h-0 bg-white">
          {cust ? <CustomerApp user={cust.user} token={cust.token} embedded /> : <div className="p-6 text-mut">Signing in Ravi…</div>}
        </div>
      </div>
    </div>
  );
}
