import React, { useState } from "react";
import { api } from "./api";

// Demo switches that break things on purpose. Collapsed until opened.
export default function FaultPanel({ faults, llm, run }) {
  const [seconds, setSeconds] = useState(15);
  if (!faults) return null;
  const active = [faults.claude_off && "Claude off", faults.solver_starved && "solver starved",
    faults.network_drop_seconds > 0 && "network drop"].filter(Boolean);
  const set = (change) => run(() => api.faults(change));
  const Toggle = ({ on, label, hint, onClick }) => (
    <div className="flex items-center gap-3">
      <button role="switch" aria-checked={on} aria-label={label} onClick={onClick}
        className={`w-10 h-6 rounded-full p-0.5 shrink-0 ${on ? "bg-hot" : "bg-slate-300"}`}>
        <span className={`block w-5 h-5 rounded-full bg-white transition ${on ? "translate-x-4" : ""}`} />
      </button>
      <div className="min-w-0"><div className="text-[12.5px] font-semibold">{label}</div><div className="text-[11px] text-mut">{hint}</div></div>
    </div>
  );
  return (
    <details className="bg-white rounded-xl border border-slate-200 shadow-sm px-4 py-2.5">
      <summary className="cursor-pointer text-[13px] font-semibold text-slate-700">
        Fault injection (demo){active.length > 0 && <span className="ml-2 text-[11px] text-hotdark">ON: {active.join(", ")}</span>}
      </summary>
      <div className="flex flex-col gap-2.5 pt-3 pb-1">
        <Toggle on={faults.claude_off} label="Claude off" onClick={() => set({ claude_off: !faults.claude_off })}
          hint={llm || faults.claude_off ? "Rules and templates take over" : "Claude isn't connected, so rules are already in use"} />
        <Toggle on={faults.solver_starved} label="Solver starved" hint="5 ms: the fallback rule plans instead"
          onClick={() => set({ solver_starved: !faults.solver_starved })} />
        <div className="flex items-center gap-2">
          <span className="text-[12.5px] font-semibold flex-1">Network drop</span>
          <select aria-label="Network drop length" className="border border-slate-300 rounded-md px-2 py-1 text-[12px]" value={seconds} onChange={(e) => setSeconds(+e.target.value)}>
            {[10, 15, 30, 60].map((s) => <option key={s} value={s}>{s} s</option>)}
          </select>
          <button className="px-3 py-1.5 rounded-lg bg-hot text-white text-[12.5px] font-semibold" onClick={() => set({ network_drop_seconds: seconds })}>Drop</button>
          <button className="px-3 py-1.5 rounded-lg border border-slate-300 text-[12.5px] font-semibold" onClick={() => set({ network_drop_seconds: 0 })}>Restore</button>
        </div>
      </div>
    </details>
  );
}
