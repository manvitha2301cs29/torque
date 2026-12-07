import React, { useEffect, useMemo, useState } from "react";
import { openLive, roleApi, store } from "./api";
import { L } from "./i18n";
import OfflineBanner from "./OfflineBanner.jsx";
import { CaptionBanner } from "./Autopilot.jsx";
import { Logo } from "./Login.jsx";
import { Chat, useSpeech } from "./MechanicApp.jsx";

export default function CustomerApp({ user, token, onLogout, embedded = false }) {
  const rapi = useMemo(() => roleApi(token), [token]);
  const [lang, setLang] = useState(() => store.get(`lang_${user.username}`) || "en");
  const t = L[lang];
  const [v, setV] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState("");
  const [chat, setChat] = useState([]);

  // a QR guest's sign-in ends when the day is reset: go back to the start instead of showing an error
  useEffect(() => { rapi.view().then(setV).catch((e) => (e.status === 401 && onLogout ? onLogout() : setErr(e.message))); return openLive(token, setV); }, [token]);
  useEffect(() => { store.set(`lang_${user.username}`, lang); }, [lang]);

  const act = async (action, body = {}, said) => {
    setBusy(true); setErr(null);
    if (said) setChat((c) => [...c, { me: true, text: said }]);
    const apply = (r) => {
      setV(r.view);
      if (r.reply) setChat((c) => [...c, { me: false, text: r.reply }]);
    };
    try {
      const r = await rapi.customer(action, { lang, ...body });
      if (r.queued) {
        setChat((c) => [...c, { me: false, text: t.queued }]);
        r.sent.then(apply).catch((e) => setErr(e.message));
      } else apply(r);
    } catch (e) { setErr(e.message); }
    finally { setBusy(false); }
  };
  const ask = (s) => { const m = (s ?? text).trim(); if (!m) return; setText(""); act("ask", { text: m }, m); };
  const [listening, speak] = useSpeech(lang, (s) => ask(s), {
    onError: (why) => setErr(why === "blocked" ? t.micBlocked : t.voiceMissing),
  });

  if (!v) return <div className="p-8 text-mut">{err ? `Can't load: ${err}` : "Loading…"}</div>;
  if (!v.car) return (
    <div className="min-h-screen bg-white text-ink flex justify-center">
      <div className="w-full max-w-[460px] px-[18px] pt-4 flex flex-col gap-4">
        <header className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2"><Logo size={22} dark /><span className="font-semibold text-[15px]">Patna Motors</span></div>
          <div className="flex items-center gap-3">
            <button onClick={() => setLang(lang === "en" ? "hi" : "en")} className="h-9 px-3 rounded-md border border-[#cfcfca] text-[13px] font-semibold">{t.lang}</button>
            <button onClick={onLogout} className="text-[13px] underline">{t.signOut}</button>
          </div>
        </header>
        <section className="bg-coal text-[#f2f1ee] rounded-2xl p-[18px]">
          <div className="text-[13px] text-[#b5b4af]">{t.hi} {v.me.name} · {v.me.car}</div>
          <div className="font-display font-bold text-[24px] leading-tight mt-3">{t.noCar}</div>
          <div className="text-[14px] mt-2 text-[#d6d5d0]">{t.noCarHint}</div>
        </section>
      </div>
    </div>
  );
  const c = v.car;
  const done = c.status === "done";

  return (
    <div className={`${embedded ? "h-full" : "min-h-screen"} bg-white text-ink flex justify-center`}>
      <div className="w-full max-w-[460px] flex flex-col">
        <header className="px-[18px] pt-4 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2"><Logo size={22} dark /><span className="font-semibold text-[15px]">Patna Motors</span></div>
          <div className="flex items-center gap-3">
            <button onClick={() => setLang(lang === "en" ? "hi" : "en")} className="h-9 px-3 rounded-md border border-[#cfcfca] text-[13px] font-semibold">{t.lang}</button>
            {!embedded && <button onClick={onLogout} className="text-[13px] underline">{t.signOut}</button>}
          </div>
        </header>

        <main className="px-[18px] pt-3.5 pb-6 flex flex-col gap-3.5">
          {!embedded && <CaptionBanner ap={v.autopilot} lang={lang} label={t.demo} />}
          <OfflineBanner text={t.offline} queuedText={t.waiting} />
          {err && <div role="alert" className="text-hotdark text-[13px] font-semibold">{err}</div>}
          <section className="bg-coal text-[#f2f1ee] rounded-2xl p-[18px]" aria-label="Your car">
            <div className="text-[13px] text-[#b5b4af]">{t.hi} {c.customer} · {c.car}</div>
            <div className="text-[14px] mt-3 text-[#d6d5d0]">{done ? t.readyPickup : t.readyBy}</div>
            <div className="font-display font-bold text-[42px] leading-none">{c.eta || "–"}</div>
            {c.promised && (
              <div className={`text-[13px] mt-2 font-semibold ${c.late > 0 ? "text-[#ff8a6b]" : "text-[#8fd6a8]"}`}>
                {c.late > 0 ? t.late(c.late) : t.onTime} ({t.promised} {c.promised})
              </div>
            )}
          </section>

          {v.approvals.map((a) => (
            <section key={a.id} className="border-2 border-hot rounded-2xl p-3.5 flex flex-col gap-2" aria-label="Approval needed">
              <div className="text-[12px] font-semibold text-hotdark">{t.approvalNeeded}</div>
              <div className="font-semibold text-[16px]">{a.description}</div>
              <div className="text-[14px] text-[#3b3b38]">{t.adds(a.cost.toLocaleString("en-IN"), a.minutes)}</div>
              <div className="flex gap-2">
                <button disabled={busy} onClick={() => act("approval", { id: a.id, approved: true }, t.yes)} className="flex-1 h-[46px] rounded-[10px] bg-ink text-white font-semibold">{t.yes}</button>
                <button disabled={busy} onClick={() => act("approval", { id: a.id, approved: false }, t.notNow)} className="flex-1 h-[46px] rounded-[10px] border-[1.5px] border-ink font-semibold">{t.notNow}</button>
              </div>
            </section>
          ))}

          <section aria-label={t.progress} className="flex flex-col">
            <h2 className="font-display font-bold text-[18px] mb-2">{t.progress}</h2>
            {v.steps.map((s, i) => (
              <div key={i} className="grid grid-cols-[28px_1fr_auto] gap-3 items-start pb-2.5">
                <div className={`w-[18px] h-[18px] rounded-full mt-0.5 ml-1 ${s.status === "done" ? "bg-ink" : s.status === "running" ? "bg-hot ring-[5px] ring-[#ffd9cf]" : "border-2 border-[#b9b9b3]"}`} />
                <div>
                  <div className="font-semibold text-[15px]">{s.name}</div>
                  {s.status === "running" && s.tech && <div className="text-[13px] text-mut">{s.tech} {t.working}</div>}
                </div>
                <div className="text-[13px] text-mut whitespace-nowrap">{s.status === "done" ? t.stepDone : s.status === "running" ? t.stepNow : s.start || ""}</div>
              </div>
            ))}
          </section>

          {done && (
            <section className="bg-paper rounded-2xl px-3.5 py-3 flex items-center justify-between gap-3" aria-label="Rating">
              {c.rating ? <span className="text-[14px] font-semibold">{t.thanksRate}</span> : (<>
                <span className="text-[14px] font-semibold">{t.rateQ}</span>
                <span className="flex gap-2">
                  <button aria-label="Yes" disabled={busy} onClick={() => act("rate", { rating: "up" })} className="w-11 h-11 rounded-full border-[1.5px] border-ink bg-white text-[18px]">👍</button>
                  <button aria-label="No" disabled={busy} onClick={() => act("rate", { rating: "down" })} className="w-11 h-11 rounded-full border-[1.5px] border-ink bg-white text-[18px]">👎</button>
                </span></>)}
            </section>
          )}

          <section className="flex flex-col gap-2" aria-label={t.askTitle}>
            <h2 className="font-display font-bold text-[18px]">{t.askTitle}</h2>
            <Chat items={chat} />
            <div className="flex gap-2">
              <input aria-label={t.askTitle} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && ask()}
                placeholder={t.askPh} className="flex-1 min-w-0 h-12 px-3 border-[1.5px] border-[#cfcfca] rounded-[10px] text-[16px]" />
              <button aria-label={t.speak} onClick={speak} className={`w-12 h-12 rounded-full ${listening ? "bg-hotdark animate-pulse" : "bg-hot"} flex items-center justify-center`}>
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="2" aria-hidden="true"><path d="M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v3" /></svg>
              </button>
              <button disabled={busy || !text.trim()} onClick={() => ask()} className="h-12 px-3 rounded-[10px] bg-ink text-white font-semibold disabled:opacity-40">{t.send}</button>
            </div>
          </section>

          {v.messages.length > 0 && (
            <section className="flex flex-col gap-2">
              <h2 className="font-display font-bold text-[18px]">{t.updates}</h2>
              {[...v.messages].reverse().map((m, i) => (
                <div key={i} className="bg-paper rounded-xl px-3 py-2 text-[14px]"><div className="text-[12px] text-mut font-semibold">{m.time}</div>{m.text}</div>
              ))}
            </section>
          )}
        </main>
      </div>
    </div>
  );
}
