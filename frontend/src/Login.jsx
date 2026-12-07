import React, { useEffect, useState } from "react";
import { demoAccounts, login, signup } from "./api";

export function Logo({ size = 30, dark = false }) {
  return (
    <svg width={size} height={size} viewBox="0 0 34 34" aria-hidden="true">
      <circle cx="17" cy="17" r="15" fill="none" stroke="#ff4a1c" strokeWidth="3" />
      <path d="M17 6v11l7 5" fill="none" stroke={dark ? "#111" : "#f2f1ee"} strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}

const DEMOS = [
  { role: "Manager", who: "Whole board", username: "priya",
    icon: <path d="M3 4h18v16H3zM3 10h18M9 10v10" /> },
  { role: "Mechanic", who: "Arun · my jobs", username: "arun",
    icon: <path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z" /> },
  { role: "Customer", who: "Ravi · Swift", username: "ravi",
    icon: <path d="M5 16l1.5-5h11L19 16M4 16h16v3H4zM7 19v1M17 19v1" /> },
];

const DEMO_PASSWORD = "torque123";

const SIGNUP_FIELDS = [
  { key: "name", label: "Full name", autoComplete: "name" },
  { key: "phone", label: "Phone number", type: "tel", autoComplete: "tel" },
  { key: "car", label: "Car model", placeholder: "e.g. Maruti Swift" },
  { key: "username", label: "Username", autoComplete: "username" },
  { key: "password", label: "Password (at least 8 characters)", type: "password", autoComplete: "new-password" },
  { key: "confirm", label: "Repeat password", type: "password", autoComplete: "new-password" },
];

function SignUpForm({ onSignIn, onBack }) {
  const [f, setF] = useState({ name: "", phone: "", car: "", username: "", password: "", confirm: "" });
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    if (f.password !== f.confirm) { setErr("Passwords don't match."); return; }
    setBusy(true); setErr(null);
    const { confirm, ...account } = f;
    try { onSignIn(await signup(account)); }
    catch (x) { setErr(x.status ? x.message : `Can't reach Torque: ${x.message}`); }
    finally { setBusy(false); }
  };

  return (
    <form className="w-full max-w-[400px] flex flex-col gap-[14px]" onSubmit={submit}>
      <div>
        <h2 className="font-display font-bold text-[32px] mb-1">Create account</h2>
        <p className="text-mut text-[15px]">For customers. Staff accounts are created by the workshop.</p>
      </div>
      {SIGNUP_FIELDS.map(({ key, label, ...input }) => (
        <div key={key} className="flex flex-col gap-1.5">
          <label htmlFor={`new-${key}`} className="text-[14px] font-semibold">{label}</label>
          <input id={`new-${key}`} required value={f[key]} onChange={(e) => setF({ ...f, [key]: e.target.value })} {...input}
            className="h-12 px-3.5 border-[1.5px] border-[#cfcfca] rounded-lg text-[16px]" />
        </div>
      ))}
      {err && <div role="alert" className="text-hotdark text-[14px] font-semibold">{err}</div>}
      <button disabled={busy} className="h-[50px] bg-ink text-white rounded-lg font-semibold text-[16px] disabled:opacity-50">{busy ? "Creating…" : "Sign up"}</button>
      <button type="button" onClick={onBack} className="text-[14px] font-semibold underline underline-offset-4 hover:text-hot">Already have an account? Sign in</button>
    </form>
  );
}

export default function Login({ onSignIn }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [demo, setDemo] = useState(true); // the server turns demo accounts off in production
  useEffect(() => { demoAccounts().then((d) => setDemo(d.accounts.length > 0)).catch(() => {}); }, []);

  const go = async (u, p, presenter = false) => {
    setBusy(true); setErr(null);
    try {
      const s = await login(u, p);
      if (presenter) location.hash = "presenter";
      onSignIn(s);
    } catch (e) {
      setErr(e.status === 401 ? "Wrong username or password." : `Can't reach Torque: ${e.message}`);
    } finally { setBusy(false); }
  };

  return (
    <div className="min-h-screen flex flex-wrap bg-white">
      <section className="flex-[1_1_520px] min-w-0 bg-coal text-[#f2f1ee] p-10 md:p-14 flex flex-col justify-between gap-10">
        <div className="flex items-center gap-3">
          <Logo size={34} />
          <span className="font-display font-bold text-[26px] tracking-tight">Torque</span>
          <span className="text-[13px] text-[#a8a7a2] ml-1">Patna Motors · main workshop</span>
        </div>
        <div>
          <h1 className="font-display font-bold text-[40px] md:text-[48px] leading-[1.05] max-w-[520px] mb-4">The workshop day that re-plans itself.</h1>
          <p className="text-[17px] leading-relaxed text-[#c9c8c3] max-w-[480px]">One sign-in for everyone. Managers see the whole board, mechanics see their next job, customers see their car — in English or Hindi.</p>
        </div>
        <div className="bg-[#1f1f1e] rounded-xl p-4 flex flex-col gap-2" aria-hidden="true">
          <div className="flex justify-between text-[12px] text-[#8f8e89]"><span>9 am</span><span>11 am</span><span>1 pm</span><span>3 pm</span><span>5 pm</span></div>
          {[[["4%", "22%", "#6b6b66"], ["30%", "34%", "#f2f1ee"]], [["12%", "18%", "#ff4a1c"], ["36%", "40%", "#4d7fb3"]], [["2%", "30%", "#b9b9b3"], ["58%", "26%", "#6b6b66"]]].map((row, i) => (
            <div key={i} className="relative h-[26px] bg-[#262625] rounded">
              {row.map(([l, w, c], k) => <div key={k} className="absolute top-[3px] bottom-[3px] rounded-sm" style={{ left: l, width: w, background: c }} />)}
            </div>
          ))}
          <div className="text-[12px] text-[#8f8e89] mt-1">8 cars · 30 operations · re-planned in under 0.4 s</div>
        </div>
      </section>

      <section className="flex-[1_1_440px] min-w-0 p-8 md:p-14 flex items-center justify-center">
        {creating ? <SignUpForm onSignIn={onSignIn} onBack={() => setCreating(false)} /> : (
        <form className="w-full max-w-[400px] flex flex-col gap-[18px]" onSubmit={(e) => { e.preventDefault(); go(username, password); }}>
          <div>
            <h2 className="font-display font-bold text-[32px] mb-1">Sign in</h2>
            <p className="text-mut text-[15px]">We take you to the right screen for your role.</p>
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="user" className="text-[14px] font-semibold">Username</label>
            <input id="user" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username"
              className="h-12 px-3.5 border-[1.5px] border-[#cfcfca] rounded-lg text-[16px]" placeholder={demo ? "e.g. priya, arun, ravi" : ""} />
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="pass" className="text-[14px] font-semibold">Password</label>
            <input id="pass" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password"
              className="h-12 px-3.5 border-[1.5px] border-[#cfcfca] rounded-lg text-[16px]" />
          </div>
          {err && <div role="alert" className="text-hotdark text-[14px] font-semibold">{err}</div>}
          <button disabled={busy} className="h-[50px] bg-ink text-white rounded-lg font-semibold text-[16px] disabled:opacity-50">{busy ? "Signing in…" : "Sign in"}</button>
          <button type="button" onClick={() => { setErr(null); setCreating(true); }} className="text-[14px] font-semibold underline underline-offset-4 hover:text-hot">
            New customer? Create an account
          </button>

          {demo && (<>
          <div className="flex items-center gap-3 text-mut text-[13px]">
            <span className="flex-1 h-px bg-line" />Demo for judges — one click<span className="flex-1 h-px bg-line" />
          </div>
          <div className="grid grid-cols-3 gap-2.5">
            {DEMOS.map((d) => (
              <button type="button" key={d.role} disabled={busy} onClick={() => go(d.username, DEMO_PASSWORD)}
                className="flex flex-col gap-1.5 items-start text-left p-3 border-[1.5px] border-ink rounded-[10px] hover:bg-paper">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">{d.icon}</svg>
                <span className="font-semibold text-[15px]">{d.role}</span>
                <span className="text-[12px] text-mut">{d.who}</span>
              </button>
            ))}
          </div>
          <button type="button" disabled={busy} onClick={() => go("priya", DEMO_PASSWORD, true)} className="text-[14px] font-semibold underline underline-offset-4 hover:text-hot">
            Open presenter view (all three side by side) →
          </button>
          <p className="text-[12px] text-mut text-center">Demo accounts: priya (manager) · arun, suresh, deepa, rahul (mechanics) · ravi, meena, pooja, rohit (customers). Password: {DEMO_PASSWORD}</p>
          </>)}
        </form>
        )}
      </section>
    </div>
  );
}
