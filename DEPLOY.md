# Deploying Torque

One container serves the API, the live connection (`/ws`) and the screens. It runs **exactly one worker**:
the workshop day lives in that process's memory. Accounts and logs go to PostgreSQL (or a SQLite file).

## 1. On your computer with Docker Compose (app + PostgreSQL)

```bash
docker compose up --build            # http://localhost:8000
```

- `backend/.env` is read if it exists (Claude key and other settings). The database URL comes from `docker-compose.yml`.
- `http://localhost:8000/api/health` should show `"db": "postgresql"`.
- Data stays in the `pgdata` volume. `docker compose down -v` deletes it.
- Server-side voice: `WITH_VOICE=1 docker compose up --build` (a larger image; the model downloads on first use).
- Without Docker: `run_windows.bat` or `./run.sh` (SQLite, nothing else to install).

## 2. On Render (Blueprint: web service + managed PostgreSQL)

1. Push the branch to GitHub. It must contain `render.yaml`.
2. On [render.com](https://render.com), choose **New → Blueprint**, then pick the repository and branch.
3. Fill in the values Render asks for:

   | Variable | Value |
   |---|---|
   | `TORQUE_STAFF_PASSWORD` | 8+ characters. **This is how you sign in**: managers `neha`, `farhan`; mechanics `amit`, `imran`, `sanjay` |
   | `ANTHROPIC_API_KEY` | Your Claude key (optional: without it, built-in rules are used) |
   | `PUBLIC_URL` | `https://<your-app>.onrender.com` (after the first deploy you know the name) |
   | `TORQUE_CORS_ORIGINS` | The same address as `PUBLIC_URL` |

4. **Apply** and wait. Then open `https://<your-app>.onrender.com/api/health`: it should show `"db": "postgresql"` and `"env": "production"`.

The blueprint sets `TORQUE_ENV=production`. That means there are **no public demo accounts**, `TORQUE_SECRET` is generated, and API calls are only allowed from your own site. HTTPS and the live connection (`wss://`) work through Render's proxy.

Deploys are manual (`autoDeployTrigger: off`) so a teammate's push can't restart the app during a demo. Use **Manual Deploy → Deploy latest commit**.

**Free plan limits:**
- The service sleeps after 15 minutes without traffic, and waking takes about a minute.
- It has 0.1 CPU. In our tests that made re-plans take 1–7 s and End of day over a minute.
- Render's free databases are time-limited, so check the dashboard for the expiry date.

Use a paid instance for judging, or present from a laptop.

### More managers or mechanics in production

On a paid plan (which has a shell), or from your computer with the production `DATABASE_URL`:

```bash
cd backend
python -m torque.users add --role manager --username asha --name Asha
python -m torque.users add --role mechanic --username vijay --name Vijay --skills general,brakes
python -m torque.users passwd neha
python -m torque.users phone ravi +919876543210      # for real WhatsApp messages
```

To copy an existing SQLite database: `python -m torque.migrate_sqlite_to_pg --from backend/torque_demo.db --to <DATABASE_URL>`.

## 3. WhatsApp through Twilio (optional)

1. In Twilio, open **Messaging → Try it out → WhatsApp sandbox**. Each test phone sends `join <your-code>` to the sandbox number.
2. Set the webhook **When a message comes in** to `https://<your-app>/api/whatsapp/inbound` (method POST).
3. Add these variables (Render dashboard or `backend/.env`):

   ```
   TORQUE_WHATSAPP_LIVE=1
   TWILIO_ACCOUNT_SID=...
   TWILIO_AUTH_TOKEN=...
   TWILIO_WHATSAPP_FROM=whatsapp:+14155238886
   TORQUE_WHATSAPP_ALLOWLIST=+919876543210,+91...
   PUBLIC_URL=https://<your-app>.onrender.com
   ```

4. Give each person a phone number: `python -m torque.users phone <username> <number>`.

How it behaves:
- Only numbers on the allow-list get real messages; everyone else still sees them in the dashboard as *WhatsApp (simulated)*.
- Webhooks without a valid Twilio signature are refused.
- Customers can reply YES/NO (or haan/nahi) to approve extra work, or ask a question.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `TORQUE_ENV` | `demo` | `production`: no demo accounts, secret required, limited CORS |
| `TORQUE_SECRET` | random per start | Keeps sign-ins valid across restarts (required in production) |
| `DATABASE_URL` | SQLite file | `postgresql+psycopg://user:pass@host:5432/torque` |
| `TORQUE_REPEATABLE` | off | Same inputs give the same plan; recommended on small servers and on stage |
| `ANTHROPIC_API_KEY` | none | Claude for messy messages and replies |
| `TORQUE_STAFF_PASSWORD` | none | First password for the staff accounts |
| `TORQUE_CORS_ORIGINS` | none | Allowed websites in production (comma-separated) |
| `TORQUE_NOSHOW_MODEL` | `xgboost` | `logreg` to use logistic regression |
| `TORQUE_TUNED_WEIGHTS` | `backend/tuned_weights.json` | Optuna-tuned weights (used only if they won on held-out days) |
| `WHISPER_MODEL` | `base` | With `WITH_VOICE=1` images |
| `PORT` | `8000` | Set by the hosting platform |
