# Deploying Dellivery NDR Rescue

One service: a Docker image runs FastAPI (one uvicorn worker) on Render's free plan, with Neon's free Postgres as the database. An external monitor pings `/health` every 5 minutes so the service doesn't sleep (decision D2).

Never paste a secret into this file, the repo or a chat. Secrets go only into the Render and Neon dashboards.

---

## 1. Create the database (Neon)
1. Sign in at https://neon.tech and click **New Project**.
2. Name it, for example `dellivery-ndr-rescue`. Choose **AWS Asia Pacific (Singapore)** as the region, so it sits next to the Render service. Postgres version: the default.
3. When it's created, open **Connection Details** (Dashboard → Connect) and copy the connection string. It looks like this:
   `postgresql://<user>:<password>@<host>.ap-southeast-1.aws.neon.tech/<dbname>?sslmode=require`
4. Change the scheme so the app uses the psycopg3 driver: `postgresql://` → `postgresql+psycopg://`. The result is your `DATABASE_URL`:
   `postgresql+psycopg://<user>:<password>@<host>.ap-southeast-1.aws.neon.tech/<dbname>?sslmode=require`
   - Keep `?sslmode=require`. If Neon also adds `&channel_binding=require`, you can keep it.
   - The app also rewrites `postgres://` and `postgresql://` itself, so a pasted string without `+psycopg` still works. The explicit form is just clearer.
   - Use the **direct** host (no `-pooler`) or the pooled one; both work with a single instance.

## 2. Create the web service (Render)
Either way below gives the same service. The Blueprint is quicker.

**Option A: Blueprint (uses `render.yaml`)**
1. Sign in at https://render.com, then **New → Blueprint**.
2. Connect GitHub and pick the repository `xonas1101/dellivery-ndr-rescue`, branch `main`.
3. Render reads `render.yaml`: one web service `dellivery-ndr-rescue`, runtime Docker, plan Free, region Singapore, health check `/health`, auto-deploy **after checks pass** (`autoDeployTrigger: checksPass`).
4. It asks for the values of the `sync: false` variables (section 3). Fill them in and click **Apply**.

**Option B: by hand**
1. **New → Web Service** → connect the GitHub repository `xonas1101/dellivery-ndr-rescue`.
2. Branch `main`; Root Directory empty; **Language/Runtime: Docker** (Dockerfile path `./Dockerfile`, context `.`).
3. Region **Singapore**; Instance type **Free**.
4. Advanced → Health Check Path: `/health`. Auto-Deploy: **After CI Checks Pass** (not "On Commit").
5. Add the environment variables from section 3, then **Create Web Service**.

**Single instance.** Run exactly one instance (the free plan's default; don't scale it). The app holds its per-conversation and per-shipment locks, its rate limiter and its scheduler in process memory, and the Dockerfile starts exactly one uvicorn worker. A second instance or worker could double-book a re-attempt.

## 3. Environment variables
Set them in Render → the service → **Environment**. Names are exact.

| Name | What to put | Secret? |
|---|---|---|
| `ENABLE_EVAL_HOOKS` | `true` (turns on the organisers' `/api/eval/*` routes; preset by `render.yaml`) | no |
| `TMS_BASE_URL` | the TMS sandbox base URL (preset by `render.yaml`) | no |
| `DATABASE_URL` | the Neon string from step 1.4 | **yes** |
| `PHONE_HMAC_SECRET` | a long random string, e.g. the output of `python -c "import secrets; print(secrets.token_hex(32))"`. Changing it later only affects new opt-out rows | **yes** |
| `CONSOLE_USER` | the ops console user name, e.g. `ops`. It is shown as "taken over by" in the console | **yes** |
| `CONSOLE_PASSWORD` | a password of **at least 12 characters**, e.g. the output of `python -c "import secrets; print(secrets.token_urlsafe(18))"`. If either console variable is missing, or the password is shorter, the console and every page except `/health` and `/api/eval/*` answer **503 `console_auth_not_configured`** (never open), and `/health` shows `"console_auth": false`. The organisers' eval hooks keep working either way | **yes** |
| `FORWARDED_ALLOW_IPS` | `*` (preset by `render.yaml`). uvicorn then takes the `https` scheme from Render's proxy, which the console's CSRF check and HSTS need. Without it every console write (takeover, hand-back, send) is refused with 403 `csrf_rejected` | no |
| `AUTH_TRUSTED_PROXY_HOPS` | `3` (preset by `render.yaml`; measured 22 Dec 2026: a plain request reached us with `entries=3`). Failed console logins are counted per client IP: the 3rd `X-Forwarded-For` entry from the right, the address Render's outermost proxy saw. 10 wrong passwords from one IP within 60 s give 429 to further wrong guesses for the rest of the minute; the right password still gets in. Check the hop count with the `xff_shape` log line (§5) | no |
| `WEBHOOK_SECRET` | the secret part of the TMS webhook URL (registered 23 Dec 2026 with `backend/scripts/register_webhook.py --live`). If you change it, register the new URL again. When set (at least 16 characters, e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`; URL-safe characters only, since it goes in the webhook URL), the webhook is mounted at `/api/webhooks/tms/<secret>/ndr`; a wrong secret is 404. Shorter or empty: not mounted | **yes** |
| `TMS_API_KEY` | our own TMS sandbox key, **for the demo tenant only** (decision D1(c), CONTRACTS C8). It is used only by `/api/demo/*` (fresh `POST /v1/sandbox/ndr` NDRs, paced at `DEMO_BUDGET_PER_MIN` = 20 requests per minute) and by the retry job resuming demo write-backs. It starts no background TMS traffic by itself. Never printed, logged or committed | **yes** |
| `ENABLE_DEMO` | `true` to turn on the demo (customer chat, demo panel); `false` turns every `/api/demo/*` route into 404. See the rule below for when it must be `false` | no |
| `LLM_PROVIDER` | `gemini` turns on the extraction-only LLM fallback (C-08, D3); unset or `none` = rules only. It takes effect only together with `GEMINI_API_KEY`; `/health` shows `"llm": "gemini"` only when both are set | no |
| `GEMINI_API_KEY` | the Gemini API key, when `LLM_PROVIDER=gemini`. Never printed, logged or committed | **yes** |
| `LLM_MODEL` | optional, default `gemini-3.5-flash-lite` (Google answers 404 for `gemini-2.5-flash-lite` on new keys) | no |
| `LLM_TIMEOUT_S` | optional, default `4.5` seconds per fallback call; anything above 5 is clamped to 5 | no |
| `OPS_CONTACT` | optional: the support contact customers see when a chat is closed for abuse (e.g. a support desk name or official number). Default: `Dellivery support` | no |

Leave `CORS_ORIGINS` and `ENABLE_API_DOCS` unset: the console is served from the same origin, so no CORS header is needed (a `*` is ignored anyway), and the API docs stay off.

**Set `TMS_API_KEY` for the demo tenant only (D1(c), CONTRACTS C8), and never set `POLL_ENABLED`.** The eval hooks never use `TMS_API_KEY`: they use the key the organisers send with each request (each key is its own tenant). Host polling stays off (decision D1(e), amended by D1(c)): `/health` shows `"poll": false`, and auto-start stays off with it. **Never run the demo together with `AUTOSTART_ENABLED` or `POLL_ENABLED`:** either can pick up a new demo shipment first, and the demo then refuses it (503).

**`ENABLE_DEMO=false` rule.** Set `ENABLE_DEMO=false` (and redeploy or restart so it takes effect) for:
- every B-07 live top-up run against the sandbox,
- the R-08 live run,
- **from the submission freeze through the end of the organisers' evaluation** (CONTRACTS C8, R-06 F6).

It removes every demo request from our TMS key's budget while those run. Set it back to `true` only afterwards. With `ENABLE_DEMO=true` and the key set, `/health` shows `"demo": true`; the retry job and the reminder job also run then.

**Static console.** The image serves the ops console and the customer chat page from the same origin (`FRONTEND_DIR=/app/frontend/out`, set in the Dockerfile; do not override it). Every page needs the console credentials, the chat page included; `/health` shows `"frontend": true`.

## 4. Keep it warm
Render's free plan sleeps after about 15 minutes without traffic, and waking takes tens of seconds, which could fail the organisers' tests.
1. Sign in at https://uptimerobot.com (or https://cron-job.org).
2. **New monitor** → type **HTTP(s)**, URL `https://<your-service>.onrender.com/health`, interval **5 minutes**.
3. Name it, for example `ndr-rescue keep-warm`, and save. The monitor also tells you when the service is down.

## 5. Check the deploy
From any terminal (`<host>` is your `*.onrender.com` name):
```bash
curl -s https://<host>/health
# expect (among other keys): "ok":true, "eval_hooks":true, "poll":false, "console_auth":true, "webhook":true,
#   "frontend":true, "demo": true or false as set (false during B-07/R-08 runs and the evaluation window)

curl -s -o /dev/null -w "%{http_code}\n" https://<host>/console/
# expect: 401 without credentials; open https://<host>/console/ in a browser and sign in once

curl -s -o /dev/null -w "%{http_code}\n" https://<host>/api/console/conversations
# expect: 401 (503 means CONSOLE_USER / CONSOLE_PASSWORD are missing or the password is too short)

curl -s -o /dev/null -w "%{http_code}\n" -u "<CONSOLE_USER>:<CONSOLE_PASSWORD>" https://<host>/api/console/conversations
# expect: 200 (type the credentials yourself; never paste them into a file or chat)

curl -s -o /dev/null -w "%{http_code}\n" -X POST https://<host>/api/eval/conversations/does-not-exist/messages \
  -H "content-type: application/json" -d '{"text":"hi"}'
# expect: 404 (unknown conversation id)

curl -s -o /dev/null -w "%{http_code}\n" -X POST https://<host>/api/eval/conversations \
  -H "content-type: application/json" -d '{}'
# expect: 422 (route exists, empty body rejected)
```
The 422 on an empty body shows the eval routes are mounted. With `ENABLE_EVAL_HOOKS` off, every `/api/eval/*` path is 404.

Render's **Logs** tab should show `Application startup complete` and no tracebacks. The **Events** tab shows which commit is live.

**Check the proxy hop count (`AUTH_TRUSTED_PROXY_HOPS`).** Failed console logins are counted per client IP, taken as the `AUTH_TRUSTED_PROXY_HOPS`-th `X-Forwarded-For` entry from the right. After each start (deploy, restart, wake from sleep), the first request that comes through Render's proxy writes one line to the **Logs** tab. No IP address is ever logged:
```
... INFO app.api.auth auth xff_shape entries=1 trusted_hops=1 chosen_equals_other=False
```
To trigger it, run `curl -s https://<host>/health` (or open the console) once after the deploy, then search the logs for `xff_shape`. For a test with a forged entry, run `curl -s -H "X-Forwarded-For: 203.0.113.7" https://<host>/health` straight after a restart, before any other request reaches the app.
- `entries` is how many addresses the header had. With a plain `curl` and no header of your own, it is the number of proxies that appended an address. **`entries=1`: keep `AUTH_TRUSTED_PROXY_HOPS=1`.** With the forged-entry `curl`, expect `entries=2`: your entry plus the one Render appended.
- `entries=2` or more from a plain `curl` means Render chains more than one proxy. Set `AUTH_TRUSTED_PROXY_HOPS` to that number, so the limiter counts the address the outermost proxy saw rather than an internal hop that every visitor shares. Redeploy and check again.
- `chosen_equals_other=True` means the chosen entry also appears elsewhere in the header. That happens when a client forged an entry equal to its real address (harmless), or when the chosen entry is a shared internal hop repeated in the chain (wrong hop count, see above).
- The line is written once per process. You won't see it again until the next restart.

A wrong hop count can no longer lock anyone out: the right console password is always accepted, even when the IP it comes from is over the failure limit (CONTRACTS C6.0, R-05 M2). Only bots' wrong guesses get 429. A wrong hop count just makes the limiter less precise: all visitors who share the hop also share one failure budget.

## 6. Database reset policy
Tables are created at startup with `create_all`, which creates missing tables but **never alters an existing one**. There are no migrations.

**Startup schema check.** After creating tables, the app compares every model table and column with the live database. If a table or column is missing, it logs `schema check: missing <table>.<column>` (names only, no values) and **refuses to start**. Render then marks the deploy failed and keeps the previous version serving. Extra columns in the database are fine. A model change deployed without the reset below therefore never half-works: it fails cleanly, and the fix is to reset, then redeploy.

**Deploys should wait for green CI.** Auto-deploy is set to run only after the GitHub checks on the commit pass, but Render once deployed a commit whose CI had failed (`cfbe8e9`). Check the CI result yourself before trusting a deploy. A model-changing commit needs the reset done first. Otherwise its deploy fails the startup check, the old version keeps serving, and you reset and then redeploy by hand.

- **A deploy that changes `backend/app/models.py`** (any column added, removed or changed) needs a fresh schema before (or right after) it goes live, or Postgres errors on the new columns:
  1. In Neon → your project → **Branches**, either reset the branch, or open the **SQL Editor** and run `DROP SCHEMA public CASCADE; CREATE SCHEMA public;`.
  2. Redeploy on Render (**Manual Deploy → Deploy latest commit**) or restart the service. Startup recreates every table.
- This deletes all conversations, shipments and the outbox. Do it only between test runs, never while the organisers are testing.
- The merge commit says when a deploy changes models, so check for that note before deploying.
- Deploys without model changes keep all data.

## 7. Redeploy and roll back
- **Redeploy:** every push to `main` deploys automatically once its CI checks pass. To force one: **Manual Deploy → Deploy latest commit**.
- **Roll back:** Render → **Events** → pick an earlier successful deploy → **Rollback**. If the newer deploy changed models, the old code may not match the tables: apply the reset policy (section 6) after rolling back.
- A failed build or a failing `/health` keeps the previous version serving.

## 8. Cold start
If the keep-warm monitor stops, the service sleeps after 15 minutes without a request. The next requests then wait for the container, and **the first ones can get a 502 page instead of waiting**. Keep the monitor on.

The keep-warm ping does **not** keep Neon warm: `/health` doesn't touch the database. Neon's free plan suspends compute after about 5 minutes idle, so the first database call after a quiet spell (for example the first start-hook request) also waits for Neon to wake up. B-06b measures this.

Measured figures (task B-06b):
One run on Thu 24 Dec 2026, 14:37 IST, commit `d366997`, after the monitor was paused for 20 minutes:
- first `/health`: **502 from Render after 0.7 s**
- first start-hook call, a few seconds later: **502 after 0.5 s**
- the same call again: **200 after 23.1 s**, with the opening message
- `/health` once awake: 200 in 0.25 s
- first database call with the service warm but Neon asleep: not measured

### Free limits until 31 January
| Limit | Use | What happens at the limit |
|---|---|---|
| Render: 750 instance hours a month | 744 in a 31-day month with one service always on | The service stops until the next month. Don't run a second free service in the same workspace |
| Neon: 100 compute hours a month for the project | See below | The database stops until the next billing period |

Neon sleeps after 5 minutes without a query. The retry and reminder jobs used to query it every 30 to 60 seconds, which kept it awake all day: about 6 compute hours a day at the smallest size, so the month's hours would last about 17 days. Now the jobs run at that pace for 2 hours after the last activity (`JOB_ACTIVE_WINDOW_S`) and then once an hour (`JOB_IDLE_INTERVAL_S`), which is under 1 compute hour on a quiet day. In a quiet spell, a retry or reminder can be up to an hour late.

An open console tab also keeps the database awake, because its live stream reads new rows. Close console tabs after use, and look at the usage in the Neon dashboard once a week.

## 9. Fallback host
If Render's free plan proves unreliable: Oracle Cloud Always Free VM (Ampere or AMD, Mumbai/Hyderabad region) running the same image with `docker run -d --restart=always -p 80:8000 --env-file <file outside the repo> <image>`, with Neon kept as the database.
