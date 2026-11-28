import React, { useEffect, useRef } from "react";
import { Timeline } from "vis-timeline/standalone";
import { DataSet } from "vis-data/standalone";
import { clock } from "./api";

const BASE = new Date(2026, 10, 25, 9, 0, 0).getTime();
const toDate = (m) => new Date(BASE + m * 60000);

// A moved block keeps its name and gets a tag with the shift, readable even on narrow blocks.
// The row already shows the bay (or technician), so the tag lists the other differences.
function movedContent(text, change, view) {
  const hidden = view === "bay" ? "bay" : "tech";
  const shown = Object.entries(change.diff).filter(([k]) => k !== hidden).map(([, v]) => v);
  const tag = [change.kind === "paused" ? "Paused" : null, ...(shown.length ? shown : Object.values(change.diff))]
    .filter(Boolean).join(" · ");
  const el = document.createElement("div");
  el.appendChild(Object.assign(document.createElement("div"), { className: "name", textContent: text }));
  el.appendChild(Object.assign(document.createElement("div"), { className: "shift-tag", textContent: tag }));
  return el;
}

export default function Gantt({ snap, view, selected, onSelect, changes }) {
  const el = useRef(null);
  const tl = useRef(null);
  const items = useRef(new DataSet());
  const groups = useRef(new DataSet());

  useEffect(() => {
    tl.current = new Timeline(el.current, items.current, groups.current, {
      start: toDate(0), end: toDate(540), min: toDate(0), max: toDate(540),
      zoomable: false, moveable: false, stack: false, selectable: true,
      showCurrentTime: false, showMajorLabels: false, orientation: "top", margin: { item: 4, axis: 10 },
      groupHeightMode: "fixed", height: "100%",
      format: { minorLabels: { hour: "h a", minute: "h:mm" } },
      tooltip: { followMouse: true, overflowMethod: "cap" },
    });
    tl.current.addCustomTime(toDate(0), "now");
    tl.current.on("select", (p) => onSelect && onSelect(p.items[0] || null));
    return () => tl.current && tl.current.destroy();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!snap || !tl.current) return;
    const g = [];
    if (view === "bay") {
      snap.bays.forEach((b) => g.push({ id: b.id, content: b.name, title: b.equipment.join(", ") }));
      g.push({ id: "road", content: "Road tests" });
    } else {
      snap.techs.forEach((t) => g.push({ id: t.id, content: t.name, title: t.skills.join(", ") }));
    }
    groups.current.clear();
    groups.current.add(g);

    const its = [];
    const changed = new Map((changes || []).map((c) => [c.op, c]));
    snap.blocks.forEach((b) => {
      const group = view === "bay" ? (b.bay || "road") : b.tech;
      if (!group) return;
      const t = b.emergency ? "emergency" : b.type;
      const c = changed.get(b.id);
      const cls = [`t-${t}`, `s-${b.status}`, b.pinned ? "pinned" : "", c ? "changed" : ""].join(" ");
      const label = `${b.car} · ${b.name}`;
      its.push({
        id: b.id, group, start: toDate(b.start), end: toDate(Math.max(b.end, b.start + 3)),
        content: c ? movedContent(label, c, view) : `${b.pinned ? "📌 " : ""}${label}`, className: cls,
        title: `<b>${b.customer} — ${b.car}</b><br/>${b.name} (${b.status})<br/>${clock(b.start)} – ${clock(b.end)}` +
          `<br/>Tech: ${b.tech || "–"} · Bay: ${b.bay || "road"}` +
          (b.tools?.length ? `<br/>Tools: ${b.tools.join(", ")}` : "") + (b.note ? `<br/><i>${b.note}</i>` : "") +
          (c ? `<br/><b>${c.label}</b><br/>Previous plan: ${c.old_text}` : ""),
      });
    });
    // where each moved job was in the previous plan: drawn in the row it used to be in
    changed.forEach((c) => {
      const group = view === "bay" ? (c.old.bay || "road") : c.old.tech;
      its.push({ id: `previous-${c.op}`, group, start: toDate(c.old.start),
        end: toDate(Math.max(c.old.end, c.old.start + 3)), content: "was", className: "previous", selectable: false });
    });
    if (view === "tech") {
      snap.techs.forEach((t) => {
        its.push({ id: `lunch-${t.id}`, group: t.id, start: toDate(t.lunch[0]), end: toDate(t.lunch[1]),
          content: "Lunch", className: "lunch", selectable: false });
        t.away.forEach((a, i) => its.push({ id: `away-${t.id}-${i}`, group: t.id, start: toDate(a.start),
          end: toDate(a.end), content: `Away: ${a.reason}`, className: "away", selectable: false }));
      });
    }
    items.current.clear();
    items.current.add(its);
    tl.current.setCustomTime(toDate(snap.now), "now");
    tl.current.setCustomTimeMarker(`Now ${snap.clock}`, "now");
    if (selected && items.current.get(selected)) tl.current.setSelection([selected]);
  }, [snap, view, selected, changes]);

  return <div ref={el} className="h-full w-full" />;
}
