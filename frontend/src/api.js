let TOKEN = null;
export function setToken(t) { TOKEN = t; }

// ------------------------------------------------------------------ offline handling
// While offline, actions are kept in order (in memory) and sent once the connection is back.
let online = true, flushing = false, retryTimer = null;
const queue = [];
const watchers = new Set();
const notify = () => watchers.forEach((f) => f({ online, queued: queue.length }));
export const net = {
  state: () => ({ online, queued: queue.length }),
  watch: (f) => { watchers.add(f); return () => watchers.delete(f); },
};
function setOnline(value) {
  if (online !== value) { online = value; notify(); }
  if (online && queue.length) flush();
}
const isOffline = (e) => e.status === 503 || e instanceof TypeError; // TypeError: fetch couldn't connect

function enqueue(args) {
  const item = { args };
  item.sent = new Promise((resolve, reject) => Object.assign(item, { resolve, reject }));
  item.sent.catch(() => {});
  queue.push(item);
  notify();
  if (!retryTimer) retryTimer = setInterval(flush, 2000);
  return { queued: true, sent: item.sent };
}

async function flush() {
  if (flushing) return;
  flushing = true;
  while (queue.length) {
    const item = queue[0];
    try { item.resolve(await send(...item.args)); }
    catch (e) {
      if (isOffline(e)) break;
      item.reject(e);
    }
    queue.shift();
    notify();
  }
  flushing = false;
  if (!queue.length) { clearInterval(retryTimer); retryTimer = null; setOnline(true); }
}

async function call(path, body, method = "POST", token = TOKEN) {
  const queueable = method === "POST" && token && path !== "/api/faults";
  if (queueable && (!online || queue.length)) return enqueue([path, body, method, token]);
  try { return await send(path, body, method, token); }
  catch (e) {
    if (!queueable || !isOffline(e)) throw e;
    setOnline(false);
    return enqueue([path, body, method, token]);
  }
}

async function send(path, body, method, token) {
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

// audio upload (multipart): the browser sets the Content-Type with its boundary
async function sendAudio(path, blob, lang, token) {
  const form = new FormData();
  form.append("audio", blob, "voice." + (blob.type.split("/")[1] || "webm"));
  if (lang) form.append("lang", lang === "hi" ? "hi" : "en");
  const r = await fetch(path, { method: "POST", headers: { Authorization: `Bearer ${token}` }, body: form });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw Object.assign(new Error(msg), { status: r.status });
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
  tuning: () => call("/api/tuning", null, "GET"),
  stack: () => call("/api/stack", null, "GET"),
  ideas: () => call("/api/ideas"),
  applyIdea: (id) => call(`/api/ideas/${id}/apply`),
  dmsSample: () => call("/api/dms/sample", null, "GET"),
  dmsImport: (repair_orders) => call("/api/dms/import", { repair_orders }),
  dmsSchedule: () => call("/api/dms/schedule", null, "GET"),
  faults: (change) => call("/api/faults", change),
  autopilot: (action) => call("/api/demo/autopilot", { action }),
  voice: (blob, lang) => sendAudio("/api/voice", blob, lang, TOKEN),
};

// mechanic / customer API, bound to one token (the presenter view holds three at once)
export function roleApi(token) {
  return {
    view: () => call("/api/view", null, "GET", token),
    mechanic: (action, body) => call(`/api/mechanic/${action}`, body, "POST", token),
    mechanicVoice: (blob, lang) => sendAudio("/api/voice/mechanic", blob, lang, token),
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
      ws.onmessage = (m) => { setOnline(true); try { onData(JSON.parse(m.data)); } catch {} };
      ws.onclose = (e) => {
        if (closed) return;
        if (e.code !== 4401) setOnline(false); // 4401: signed out, not offline
        retry = setTimeout(connect, 1500);
      };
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
