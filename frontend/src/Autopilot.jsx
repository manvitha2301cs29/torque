import React, { useState } from "react";

// Caption for the current demo step, shown on every screen. `lang` is "en" or "hi".
export function CaptionBanner({ ap, lang = "en", label = "Demo" }) {
  if (!ap?.active || !ap.caption) return null;
  const c = ap.caption[lang] || ap.caption.en;
  return (
    <div role="status" aria-live="polite" className="bg-coal text-[#f2f1ee] border-b-[3px] border-hot px-4 py-2.5">
      <div className="text-[11px] font-semibold text-hot uppercase tracking-wide">{label} · {ap.step}/{ap.total}</div>
      <div className="font-display font-bold text-[18px] leading-tight">{c.title}</div>
      <div className="text-[13px] text-[#d6d5d0]">{ap.error || c.text}</div>
    </div>
  );
}

// Manager controls: start, pause / resume, next step, stop.
export function AutopilotControls({ ap, onAction, dark = true }) {
  const [busy, setBusy] = useState(false);
  const act = async (action) => { setBusy(true); try { await onAction(action); } finally { setBusy(false); } };
  const btn = `h-9 px-3 rounded-lg text-[12.5px] font-semibold border disabled:opacity-40 ${dark ? "border-white/30 text-white" : "border-slate-300 text-slate-700"}`;
  if (!ap?.active) {
    return <button disabled={busy} onClick={() => act("start")} className="h-9 px-3 rounded-lg text-[12.5px] font-semibold bg-hot text-white disabled:opacity-40">▶ Autopilot</button>;
  }
  return (
    <span className="flex gap-1.5">
      <button disabled={busy || ap.finished} onClick={() => act(ap.paused ? "resume" : "pause")} className={btn}>{ap.paused ? "Resume" : "Pause"}</button>
      <button disabled={busy || ap.finished} onClick={() => act("next")} className={btn}>Next step</button>
      <button disabled={busy} onClick={() => act("stop")} className={btn}>Stop</button>
    </span>
  );
}
