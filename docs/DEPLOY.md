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
| `AUTH_TRUSTED_PROXY_HOPS` | `1` (preset by `render.yaml`). Failed console logins are counted per client IP: the last `X-Forwarded-For` entry, the one Render's proxy appended. 10 wrong passwords from one IP within 60 s give 429 for the rest of the minute | no |
| `WEBHOOK_SECRET` | leave it **empty until task B-15** registers the TMS webhook. When set (at least 16 characters, e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`; URL-safe characters only, since it goes in the webhook URL), the webhook is mounted at `/api/webhooks/tms/<secret>/ndr`; a wrong secret is 404. Shorter or empty: not mounted | **yes** |
| `OPS_CONTACT` | optional: the support contact customers see when a chat is closed for abuse (e.g. a support desk name or official number). Default: `Dellivery support` | no |

Leave `CORS_ORIGINS` and `ENABLE_API_DOCS` unset: the console is served from the same origin, so no CORS header is needed (a `*` is ignored anyway), and the API docs stay off.

**Organisers' evaluation window (once the demo ships, B-11):** set `ENABLE_DEMO=false` while they test and back to `true` only afterwards (CONTRACTS C8, R-06 F6): it removes every demo request from our TMS key's budget.

**Do not set** `TMS_API_KEY` or `POLL_ENABLED` on the host. The eval hooks use the key the organisers send with each request; host polling stays off (decision D1(e)) and `/health` shows `"poll": false`. `GEMINI_API_KEY` and `LLM_PROVIDER` will be added when the LLM fallback ships (C-08, decision D3).

## 4. Keep it warm
Render's free plan sleeps after about 15 minutes without traffic, and waking takes tens of seconds, which could fail the organisers' tests.
1. Sign in at https://uptimerobot.com (or https://cron-job.org).
2. **New monitor** → type **HTTP(s)**, URL `https://<your-service>.onrender.com/health`, interval **5 minutes**.
3. Name it, for example `ndr-rescue keep-warm`, and save. The monitor also tells you when the service is down.

## 5. Check the deploy
From any terminal (`<host>` is your `*.onrender.com` name):
```bash
curl -s https://<host>/health
# expect (among other keys): "ok":true, "eval_hooks":true, "poll":false, "console_auth":true, "webhook":false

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
The two eval checks mean something only once the hooks are deployed (task B-04). Before B-04, every `/api/eval/*` path returns 404 because the routes don't exist yet, so the first check passes trivially. After B-04, the 422 on an empty body to `/api/eval/conversations` shows the route is mounted.

Render's **Logs** tab should show `Application startup complete` and no tracebacks. The **Events** tab shows which commit is live.

## 6. Database reset policy
Tables are created at startup with `create_all`, which creates missing tables but **never alters an existing one**. There are no migrations.

**Startup schema check.** After creating tables, the app compares every model table and column with the live database. If a table or column is missing, it logs `schema check: missing <table>.<column>` (names only, no values) and **refuses to start**. Render then marks the deploy failed and keeps the previous version serving. Extra columns in the database are fine. A model change deployed without the reset below therefore never half-works: it fails cleanly, and the fix is to reset, then redeploy.

**Deploys wait for green CI.** Auto-deploy runs only after the GitHub checks on the commit pass. A model-changing commit needs the reset done first. Otherwise its deploy fails the startup check, the old version keeps serving, and you reset and then redeploy by hand.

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
If the keep-warm monitor stops, the first request after sleep waits for the container to start (Render free: often 30–60 s).

The keep-warm ping does **not** keep Neon warm: `/health` doesn't touch the database. Neon's free plan suspends compute after about 5 minutes idle, so the first database call after a quiet spell (for example the first start-hook request) also waits for Neon to wake up. B-06b measures this.

The measured figures go here after the first deploy (task B-06b):
- first `/health` after ≥ 20 min idle: _not yet measured_
- first start-hook call after ≥ 20 min idle: _not yet measured_
- first database call with the service warm but Neon idle ≥ 5 min: _not yet measured_

## 9. Fallback host
If Render's free plan proves unreliable: Oracle Cloud Always Free VM (Ampere or AMD, Mumbai/Hyderabad region) running the same image with `docker run -d --restart=always -p 80:8000 --env-file <file outside the repo> <image>`, with Neon kept as the database.
