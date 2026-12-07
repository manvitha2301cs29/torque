import React, { useEffect, useState } from "react";
import QRCode from "qrcode";
import { L } from "./i18n";
import { Logo } from "./Login.jsx";

async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(data.detail || r.statusText), { status: r.status });
  return data;
}

// /join — a judge scans the QR code on the projector and becomes the customer of one demo car.
export default function Join({ onJoined }) {
  const [lang, setLang] = useState("en");
  const t = L[lang];
  const [name, setName] = useState("");
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const session = await post("/api/join", { name });
      history.replaceState(null, "", "/");
      onJoined(session);
    } catch (x) { setErr(x.message); }
    finally { setBusy(false); }
  };

  return (
    <div className="min-h-screen bg-white text-ink flex justify-center">
      <form onSubmit={submit} className="w-full max-w-[420px] px-5 pt-6 pb-10 flex flex-col gap-5">
        <header className="flex items-center justify-between">
          <div className="flex items-center gap-2"><Logo size={24} dark /><span className="font-semibold">Patna Motors</span></div>
          <button type="button" onClick={() => setLang(lang === "en" ? "hi" : "en")} className="h-9 px-3 rounded-md border border-[#cfcfca] text-[13px] font-semibold">{t.lang}</button>
        </header>
        <section className="bg-coal text-[#f2f1ee] rounded-2xl p-5">
          <h1 className="font-display font-bold text-[26px] leading-tight">{t.joinTitle}</h1>
          <p className="text-[14px] text-[#d6d5d0] mt-2">{t.joinHint}</p>
        </section>
        <label className="flex flex-col gap-1.5 text-[14px] font-semibold">{t.joinName}
          <input required maxLength={30} autoFocus value={name} onChange={(e) => setName(e.target.value)} autoComplete="given-name"
            className="h-12 px-3.5 border-[1.5px] border-[#cfcfca] rounded-lg text-[16px] font-normal" />
        </label>
        {err && <div role="alert" className="text-hotdark text-[14px] font-semibold">{err}</div>}
        <button disabled={busy || !name.trim()} className="h-[52px] rounded-[10px] bg-hot text-white font-semibold text-[17px] disabled:opacity-50">{busy ? "…" : t.joinGo}</button>
        <p className="text-[12px] text-mut">{t.joinNote}</p>
      </form>
    </div>
  );
}

// "Show QR" for the presenter: a big code that opens /join (PUBLIC_URL from the server, else this address)
export function JoinQR({ dark = true }) {
  const [open, setOpen] = useState(false);
  const [img, setImg] = useState(null);
  const [info, setInfo] = useState(null);
  useEffect(() => {
    if (!open) return;
    fetch("/api/join/info").then((r) => r.json()).then((i) => {
      const url = i.url || `${location.origin}/join`;
      setInfo({ ...i, url });
      QRCode.toDataURL(url, { width: 560, margin: 1 }).then(setImg);
    }).catch(() => setInfo({ enabled: false }));
  }, [open]);
  return (
    <>
      <button onClick={() => setOpen(true)} className={`h-9 px-3 rounded-lg text-[12.5px] font-semibold border ${dark ? "border-white/30 text-white" : "border-slate-300 text-slate-700"}`}>Show QR</button>
      {open && (
        <div role="dialog" aria-label="Join as a customer" className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4" onClick={() => setOpen(false)}>
          <div className="bg-white text-ink rounded-2xl p-6 max-w-[620px] w-full flex flex-col items-center gap-3" onClick={(e) => e.stopPropagation()}>
            <div className="font-display font-bold text-[28px] text-center">Scan to become a customer</div>
            {info && !info.enabled ? <div className="text-mut">Joining is only open in demo mode.</div> : (<>
              {img ? <img src={img} alt={`QR code for ${info?.url}`} className="w-full max-w-[420px] aspect-square" /> : <div className="h-[420px] grid place-items-center text-mut">Loading…</div>}
              <div className="text-[15px] font-semibold break-all text-center">{info?.url}</div>
              <div className="text-[13px] text-mut">{info?.free_cars ?? "–"} demo cars free · resets with the day</div>
              {info?.url?.includes("localhost") || info?.url?.includes("127.0.0.1") ? <div className="text-[13px] text-hotdark text-center">Phones can't open a localhost address: set PUBLIC_URL or use the hosted link.</div> : null}
            </>)}
            <button onClick={() => setOpen(false)} className="h-11 px-5 rounded-lg border-[1.5px] border-ink font-semibold">Close</button>
          </div>
        </div>
      )}
    </>
  );
}
