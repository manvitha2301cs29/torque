import React, { useEffect, useMemo, useRef, useState } from "react";
import { openLive, roleApi, store } from "./api";
import { L } from "./i18n";
import OfflineBanner from "./OfflineBanner.jsx";
import { CaptionBanner } from "./Autopilot.jsx";

const Icon = ({ d, size = 20, color = "currentColor" }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
);
const MIC = "M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v3";

export function useSpeech(lang, onText) {
  const [listening, setListening] = useState(false);
  const start = () => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { alertless("Voice needs Chrome or Edge."); return; }
    const r = new SR();
    r.lang = lang === "hi" ? "hi-IN" : "en-IN";
    r.interimResults = false;
    r.onstart = () => setListening(true);
    r.onend = () => setListening(false);
    r.onerror = () => setListening(false);
    r.onresult = (e) => onText(e.results[0][0].transcript);
    r.start();
  };
  return [listening, start];
}
function alertless(msg) { console.warn(msg); }

export function Chat({ items }) {
  const end = useRef(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [items.length]);
  if (!items.length) return null;
  return (
    <div className="flex flex-col gap-2 max-h-[220px] overflow-auto pr-1" aria-live="polite">
      {items.map((m, i) => (
        <div key={i} className={`max-w-[85%] px-3 py-2 rounded-2xl text-[14px] leading-snug ${m.me ? "self-end bg-ink text-white rounded-br-sm" : "self-start bg-white border border-line rounded-bl-sm"}`}>{m.text}</div>
      ))}
      <div ref={end} />
    </div>
  );
}

export default function MechanicApp({ user, token, onLogout, embedded = false }) {
  const rapi = useMemo(() => roleApi(token), [token]);
  const [lang, setLang] = useState(() => store.get(`lang_${user.username}`) || "en");
  const t = L[lang];
  const [v, setV] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState("");
  const [chat, setChat] = useState([]);
  const [sheet, setSheet] = useState(null); // "away" | "extra"
  const [awayMin, setAwayMin] = useState(30);
  const [awayReason, setAwayReason] = useState("road test");
  const [extra, setExtra] = useState({ description: "", cost: 1200, minutes: 25 });

  useEffect(() => { rapi.view().then(setV).catch((e) => setErr(e.message)); return openLive(token, setV); }, [token]);
  useEffect(() => { store.set(`lang_${user.username}`, lang); }, [lang]);

  const act = async (action, body = {}, said) => {
    setBusy(true); setErr(null);
    if (said) setChat((c) => [...c, { me: true, text: said }]);
    const apply = (r) => {
      setV(r.view);
      if (r.reply) setChat((c) => [...c, { me: false, text: r.reply }]);
    };
    try {
      const r = await rapi.mechanic(action, { lang, ...body });
      if (r.queued) {
        setChat((c) => [...c, { me: false, text: t.queued }]);
        r.sent.then(apply).catch((e) => setErr(e.message));
      } else apply(r);
    } catch (e) { setErr(e.message); }
    finally { setBusy(false); setSheet(null); }
  };
  const say = (s) => { const m = (s ?? text).trim(); if (!m) return; setText(""); act("say", { text: m }, m); };
  const [listening, speak] = useSpeech(lang, (s) => say(s));

  if (!v) return <div className="p-8 text-mut">{err ? `Can't load: ${err}` : "Loading…"}</div>;
  const cur = v.current;

  return (
    <div className={`${embedded ? "h-full" : "min-h-screen"} bg-paper text-ink flex justify-center`}>
      <div className="w-full max-w-[460px] flex flex-col">
        <header className="bg-coal text-[#f2f1ee] px-[18px] py-4 flex items-center gap-3">
          <div className="w-10 h-10 rounded-full bg-hot text-white flex items-center justify-center font-bold">{v.me.name[0]}</div>
          <div className="flex-1 min-w-0">
            <div className="font-semibold text-[17px]">{t.hi} {v.me.name}</div>
            <div className="text-[13px] text-[#b5b4af] truncate">{t.jobsLeft(v.next.length + (cur ? 1 : 0))} · {t.doneToday(v.me.done_today)} · {v.clock}</div>
          </div>
          <button onClick={() => setLang(lang === "en" ? "hi" : "en")} className="h-9 px-3 rounded-md border border-[#555] text-[13px] font-semibold">{t.lang}</button>
          {!embedded && <button onClick={onLogout} className="text-[13px] underline">{t.signOut}</button>}
        </header>

        {!embedded && <CaptionBanner ap={v.autopilot} lang={lang} label={t.demo} />}
        <OfflineBanner text={t.offline} queuedText={t.waiting} />
        <main className="p-4 flex flex-col gap-3.5">
          {err && <div role="alert" className="text-hotdark text-[13px] font-semibold">{err}</div>}
          {v.manager_reviewing && <div className="text-[13px] bg-white border border-line rounded-lg px-3 py-2">{t.managerReviewing}</div>}

          {v.me.away ? (
            <section className="bg-white rounded-2xl p-4 border-2 border-hot flex flex-col gap-3">
              <div className="font-display font-bold text-[22px]">{t.awayUntil(v.me.away.until)}</div>
              <button disabled={busy} onClick={() => act("back", {}, t.imBack)} className="h-[52px] rounded-[10px] bg-ink text-white font-semibold text-[17px]">{t.imBack}</button>
            </section>
          ) : cur ? (
            <section className={`bg-white rounded-2xl p-4 border-2 ${cur.emergency ? "border-hot" : "border-ink"} flex flex-col gap-2.5`} aria-label="Current job">
              <div className="flex justify-between items-center">
                <span className={`text-[12px] font-semibold text-white px-2 py-0.5 rounded ${cur.emergency ? "bg-hot" : "bg-ink"}`}>{t.now} · {cur.where}</span>
                <span className="text-[13px] text-mut">{t.finishBy} {cur.finish}</span>
              </div>
              <div className="font-display font-bold text-[22px] leading-tight">{cur.car} — {cur.name}</div>
              <div className="text-[13px] text-mut">{cur.customer}</div>
              {cur.tools.length > 0 && (
                <div className="flex gap-1.5 flex-wrap">{cur.tools.map((x) => <span key={x} className="text-[12px] px-2 py-1 rounded bg-paper">{x} · {t.lockedForYou}</span>)}</div>
              )}
              <div className="h-2 bg-paper rounded overflow-hidden"><div className="h-full bg-hot transition-all" style={{ width: `${cur.progress}%` }} /></div>
              <div className="text-[13px] text-mut">{t.minLeft(cur.left)}</div>
              <button disabled={busy} onClick={() => act("done", {}, t.markDone)} className="h-[52px] rounded-[10px] bg-ink text-white font-semibold text-[17px] disabled:opacity-50">{t.markDone}</button>
            </section>
          ) : (
            <section className="bg-white rounded-2xl p-4 border border-line">
              <div className="font-semibold text-[17px]">{t.noJob}</div>
              <div className="text-[13px] text-mut mt-1">{t.noJobHint}</div>
            </section>
          )}

          <section className="grid grid-cols-3 gap-2" aria-label="Report a problem">
            {[[t.needPart, "M21 8l-9-5-9 5 9 5 9-5zM3 8v8l9 5 9-5V8", () => act("part", {}, t.needPart)],
              [t.away, "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2", () => setSheet("away")],
              [t.extra, "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM21 21l-5-5M11 8v6M8 11h6", () => setSheet("extra")]].map(([label, d, fn]) => (
              <button key={label} disabled={busy || !!v.me.away} onClick={fn}
                className="min-h-[68px] border-[1.5px] border-ink rounded-xl bg-white font-semibold text-[13px] flex flex-col items-center justify-center gap-1.5 p-2 disabled:opacity-40">
                <Icon d={d} />{label}
              </button>
            ))}
          </section>

          {sheet === "away" && (
            <section className="bg-white rounded-2xl p-4 border border-ink flex flex-col gap-3">
              <div className="font-semibold">{t.howLong}</div>
              <div className="flex gap-2 flex-wrap">{[15, 30, 45, 60].map((m) => (
                <button key={m} onClick={() => setAwayMin(m)} className={`h-11 px-4 rounded-lg border-[1.5px] font-semibold ${awayMin === m ? "bg-ink text-white border-ink" : "border-[#cfcfca]"}`}>{m} min</button>))}</div>
              <div className="font-semibold">{t.reason}</div>
              <div className="flex gap-2 flex-wrap">{[["road test", t.roadTest], ["parts run", t.partsRun], ["break", t.breakR]].map(([k, l]) => (
                <button key={k} onClick={() => setAwayReason(k)} className={`h-11 px-4 rounded-lg border-[1.5px] font-semibold ${awayReason === k ? "bg-ink text-white border-ink" : "border-[#cfcfca]"}`}>{l}</button>))}</div>
              <div className="flex gap-2">
                <button disabled={busy} onClick={() => act("away", { minutes: awayMin, reason: awayReason }, `${t.away} · ${awayMin} min`)} className="flex-1 h-12 rounded-lg bg-ink text-white font-semibold">{t.confirm}</button>
                <button onClick={() => setSheet(null)} className="h-12 px-4 rounded-lg border-[1.5px] border-ink font-semibold">{t.cancel}</button>
              </div>
            </section>
          )}

          {sheet === "extra" && (
            <form className="bg-white rounded-2xl p-4 border border-ink flex flex-col gap-3"
              onSubmit={(e) => { e.preventDefault(); act("extra", { description: extra.description || t.extraPh, cost: +extra.cost, minutes: +extra.minutes }, `${t.extra}: ${extra.description || t.extraPh}`); }}>
              <label className="flex flex-col gap-1 text-[14px] font-semibold">{t.whatFound}
                <input value={extra.description} onChange={(e) => setExtra({ ...extra, description: e.target.value })} placeholder={t.extraPh} className="h-11 px-3 border-[1.5px] border-[#cfcfca] rounded-lg font-normal text-[16px]" /></label>
              <div className="grid grid-cols-2 gap-2">
                <label className="flex flex-col gap-1 text-[14px] font-semibold">{t.price}
                  <input type="number" value={extra.cost} onChange={(e) => setExtra({ ...extra, cost: e.target.value })} className="h-11 px-3 border-[1.5px] border-[#cfcfca] rounded-lg font-normal text-[16px]" /></label>
                <label className="flex flex-col gap-1 text-[14px] font-semibold">{t.minutes}
                  <input type="number" value={extra.minutes} onChange={(e) => setExtra({ ...extra, minutes: e.target.value })} className="h-11 px-3 border-[1.5px] border-[#cfcfca] rounded-lg font-normal text-[16px]" /></label>
              </div>
              <div className="flex gap-2">
                <button disabled={busy} className="flex-1 h-12 rounded-lg bg-ink text-white font-semibold">{t.ask}</button>
                <button type="button" onClick={() => setSheet(null)} className="h-12 px-4 rounded-lg border-[1.5px] border-ink font-semibold">{t.cancel}</button>
              </div>
            </form>
          )}

          <section className="flex flex-col gap-2" aria-label="Tell Torque">
            <Chat items={chat} />
            <label htmlFor={`say-${user.username}`} className="text-[13px] font-semibold">{t.sayIt}</label>
            <div className="flex gap-2">
              <input id={`say-${user.username}`} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && say()}
                placeholder={t.sayPh} className="flex-1 min-w-0 h-12 px-3 border-[1.5px] border-[#cfcfca] rounded-[10px] bg-white text-[16px]" />
              <button aria-label={t.speak} onClick={speak} className={`w-12 h-12 rounded-full ${listening ? "bg-hotdark animate-pulse" : "bg-hot"} flex items-center justify-center`}><Icon d={MIC} color="#fff" /></button>
              <button disabled={busy || !text.trim()} onClick={() => say()} className="h-12 px-3 rounded-[10px] bg-ink text-white font-semibold disabled:opacity-40">{t.send}</button>
            </div>
          </section>

          <section className="flex flex-col gap-2" aria-label="Up next">
            <h2 className="font-display font-bold text-[18px]">{t.upNext}</h2>
            {v.next.length === 0 && <div className="text-[14px] text-mut">{t.nothingNext}</div>}
            {v.next.map((n) => (
              <div key={n.op} className="bg-white rounded-xl px-3.5 py-3 flex gap-3 items-center">
                <div className="font-bold text-[15px] w-[68px] shrink-0">{n.start}</div>
                <div className="flex-1 min-w-0">
                  <div className="font-semibold text-[15px] truncate">{n.car} — {n.name}</div>
                  <div className="text-[13px] text-mut">{n.where} · {n.minutes} min{n.emergency ? " · URGENT" : ""}</div>
                </div>
              </div>
            ))}
            <div className="text-[12px] text-mut">{t.lunch}: {v.me.lunch[0]}–{v.me.lunch[1]}</div>
          </section>
        </main>
      </div>
    </div>
  );
}
