let TOKEN = null;
export function setToken(t) { TOKEN = t; }

async function call(path, body, method = "POST", token = TOKEN) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const r = await fetch(path, {
    method,
    headers,
    body: method === "GET" ? undefined : JSON.stringify(body || {}),
  });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    const err = new Error(msg);
    err.status = r.status;
    throw err;
  }
  return r.json();
}

export const login = (username, password) => call("/api/login", { username, password }, "POST", null);
export const signup = (account) => call("/api/signup", account, "POST", null);
export const demoAccounts = () => call("/api/demo_accounts", null, "GET", null);

// manager API (uses the signed-in manager's token)
export const api = {
  state: () => call("/api/state", null, "GET"),
  reset: () => call("/api/reset", { seed: 7, realistic: true }),
  advance: (minutes) => call("/api/advance", { minutes }),
  intake: (text) => call("/api/intake", { text }),
  event: (ev) => call("/api/event", ev),
  acceptQuote: (id) => call(`/api/quote/${id}/accept`),
  declineQuote: (id) => call(`/api/quote/${id}/decline`),
  approve: () => call("/api/pending/approve"),
  reject: () => call("/api/pending/reject"),
  answer: (id, approved) => call(`/api/approval/${id}`, { approved }),
  pin: (op, bay, tech, start) => call("/api/pin", { op, bay, tech, start }),
  whyNot: (op, tech, bay) => call("/api/why_not", { op, tech, bay }),
  rate: (job, rating) => call("/api/rate", { job, rating }),
  endOfDay: () => call("/api/end_of_day"),
  benchmark: () => call("/api/benchmark", null, "GET"),
};

// mechanic / customer API, bound to one token (the presenter view holds three at once)
export function roleApi(token) {
  return {
    view: () => call("/api/view", null, "GET", token),
    mechanic: (action, body) => call(`/api/mechanic/${action}`, body, "POST", token),
    customer: (action, body) => call(`/api/customer/${action}`, body, "POST", token),
  };
}

// live updates: the server pushes this user's view after every change
export function openLive(token, onData) {
  let ws, closed = false, retry;
  const connect = () => {
    try {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(token)}`);
      ws.onmessage = (m) => { try { onData(JSON.parse(m.data)); } catch {} };
      ws.onclose = () => { if (!closed) retry = setTimeout(connect, 1500); };
    } catch {}
  };
  connect();
  return () => { closed = true; clearTimeout(retry); ws && ws.close(); };
}

export function clock(m) {
  if (m === null || m === undefined) return "–";
  const t = 9 * 60 + Math.round(m);
  const h = Math.floor(t / 60), mm = t % 60;
  const h12 = h > 12 ? h - 12 : h;
  return `${h12}:${String(mm).padStart(2, "0")} ${h < 12 ? "am" : "pm"}`;
}

export const store = {
  get: (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
  del: (k) => { try { localStorage.removeItem(k); } catch {} },
};
