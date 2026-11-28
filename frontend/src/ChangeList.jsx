import React from "react";

// Every re-plan that moved something, newest first: car, job, old -> new, and why.
export default function ChangeList({ history }) {
  if (!history?.length) return <div className="text-mut text-[12px]">No plan changes yet today.</div>;
  return (
    <div className="max-h-[220px] overflow-auto pr-1 flex flex-col gap-2.5">
      {history.map((set) => (
        <section key={set.version}>
          <div className="text-[11.5px] font-semibold text-hotdark">{set.clock} · {set.reason} <span className="text-mut font-normal">· plan v{set.version}</span></div>
          {set.items.map((c) => (
            <div key={c.op} className="text-[12px] leading-snug border-t border-line py-1">
              <div><b>{c.car}</b> · {c.name}{c.kind === "paused" && <span className="text-hotdark font-semibold"> (paused)</span>}</div>
              <div className="text-[11.5px] text-mut">{c.old_text} → <span className="text-ink">{c.new_text}</span></div>
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}
