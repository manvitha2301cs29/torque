# Put Torque online (Render)

One web service serves both the API and the screens, built from the `Dockerfile`.

## Before you start

- **Anyone with the link can sign in as manager.** The sign-in page has one-click demo accounts (password `torque123`). A visitor can reset the day, run the autopilot, switch faults on and use your Claude credits. Share the link only with people you trust, set a spending limit on the API key, and suspend the service after the event.
- **Never commit `backend/.env`.** Keys are typed into Render's dashboard.

## Steps

1. Push the branch you want to deploy to GitHub. It must contain `render.yaml`.
2. Create an account at [render.com](https://render.com) and sign in with GitHub. Allow Render to see the `torque` repository (it can be private).
3. In the dashboard choose **New → Blueprint**, pick the repository, then pick your branch.
4. Render reads `render.yaml` and asks for these values:

   | Variable | What to enter |
   |---|---|
   | `ANTHROPIC_API_KEY` | Your Claude key. Without one the app still runs on built-in rules. |
   | `TORQUE_STAFF_PASSWORD` | A password of at least 8 characters for the staff accounts `neha`, `farhan`, `amit`, `imran` and `sanjay`. The free plan has no shell, so this is the way to set it. |

5. Click **Apply** and wait for the build.
6. Open the service's `https://….onrender.com` address and sign in.
7. Check `https://….onrender.com/api/health`. It should show `"ok": true` and `"repeatable": true`.

After pushing new changes, use **Manual Deploy → Deploy latest commit**. Automatic deploys are off on purpose.

## Environment variables

| Variable | Set by | Purpose |
|---|---|---|
| `TORQUE_REPEATABLE` | `render.yaml` (`1`) | Keep it on. Without a full CPU the default solver returned poor plans in our tests. |
| `TORQUE_SECRET` | Render generates it | Keeps sign-ins valid across restarts |
| `ANTHROPIC_API_KEY` | You | Claude for messy messages and replies |
| `TORQUE_STAFF_PASSWORD` | You | First password for the staff accounts |
| `TORQUE_MODEL` | Optional | Choose the Claude model |
| `PORT` | Render | The app listens on it automatically |

`PUBLIC_URL` and the Twilio variables are **not used yet**: QR joining and WhatsApp messages haven't been built.

## Speed: free plan or paid

We ran the Docker image on a laptop with Docker's CPU and memory limits (512 MB). This imitates Render's sizes; it is not a measurement on Render.

| | 0.1 CPU (free) | 0.5 CPU |
|---|---:|---:|
| App ready after start | about 20–23 s | about 5 s |
| First screen (builds the morning plan) | 13–16 s | 2 s |
| One event, until the new plan shows | 2–7 s | 0.3–1.2 s |
| Solver time per re-plan | 0.9–2.6 s | 0.2–0.4 s |
| **End of day** (screens wait) | **about 78 s** | about 12 s |
| Memory used | about 190 MB | about 190 MB |

- The "re-plans in under 0.4 s" claim **does not hold on the free plan**. Present from a laptop, or use a plan with at least 0.5 CPU for the event.
- The default solver (without `TORQUE_REPEATABLE`) fell back to the simple rule 5 times at 0.1 CPU, and at 0.5 CPU planned only 8 of 30 operations in the morning.

## Free plan notes

- It **sleeps after 15 minutes without incoming traffic** and takes about a minute to wake. Open the site at least 3 minutes before judging, and reload it every few minutes while waiting.
- **Data resets** whenever the service restarts, redeploys or sleeps: customer sign-ups, passwords changed later, and logs are lost. That is fine for a demo.
- It runs as a single instance. Keep it that way: the workshop state lives in memory.

## Run the same container on your computer

```bash
docker build -t torque .
docker run -p 8000:8000 --env-file backend/.env torque
```

## If something goes wrong

| Problem | Check |
|---|---|
| Build fails | The build log; run `docker build -t torque .` locally |
| Health check fails | The service log for a Python error |
| "Offline — reconnecting…" stays on | The service may be waking or restarting; reload after a minute |
| Header says "Claude: off" | `ANTHROPIC_API_KEY` is missing or wrong |
| Staff can't sign in | `TORQUE_STAFF_PASSWORD` must be set and 8+ characters, then redeploy |
