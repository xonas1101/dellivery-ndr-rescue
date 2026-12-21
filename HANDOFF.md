# Session handoff: Dellivery NDR Rescue

India AI Open, Round 2, Forward Deployed Engineer build. **Deadline: Sat 27 Dec 2026, 23:59** (code freeze 20:00). Handoff written Sun 21 Dec 2026.

Repo: https://github.com/xonas1101/dellivery-ndr-rescue (public, `main`, last commit `a18460c`, CI green).

---

## 0. Before you do anything in this folder
This folder was copied from an earlier session **without `.git` and `.venv`**. The working tree matches `a18460c`. Restore both:

```powershell
git init -b main
git remote add origin https://github.com/xonas1101/dellivery-ndr-rescue.git
git fetch origin
git reset --mixed origin/main
git config user.name "xonas1101"
git config user.email "aarushsingh1305@gmail.com"
git status
```
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements.txt
```
```powershell
cd backend; ..\.venv\Scripts\python -m pytest -q
```
Expected: `git status` clean apart from this `HANDOFF.md`, and **15 passed** in about 7 s.

Environment notes:
- Windows 11, PowerShell 5.1. Python 3.12.10, Node 26 LTS and Git 2.56 were installed via winget.
- A non-interactive shell may need its PATH refreshed: `$env:Path = [Environment]::GetEnvironmentVariable("Path","Machine")+";"+[Environment]::GetEnvironmentVariable("Path","User")`.
- Git Credential Manager already holds the GitHub login. The first push ever needed an interactive terminal tab.
- Commits use the identity above (xonas1101, repo-local config) as sole author and committer, with no co-author trailers.

---

## 1. Goal
Dellivery (a courier serving 2,000 D2C brands) loses money on failed COD deliveries: about 18% of COD orders fail on the first attempt, and each RTO costs ₹150–200. Build an AI agent that:
1. picks up each NDR from the TMS
2. chats with the customer in their language (en, hi in Devanagari, Hinglish in Roman script, ta in Tamil script)
3. collects a structured outcome: new slot, corrected address with a pincode check, switch to prepaid, or a confirmed RTO
4. confirms it back to the customer, then writes it to the TMS **idempotently**
5. shows everything in an ops console with human takeover and metrics

Pilot success (from the brief):
- RTO 31% → below 24%
- re-attempt success above 70%
- median time to resolve under 2 h
- first contact within 30 min
- cost per rescued shipment at most ₹10

## 2. Evaluation contract (verbatim from the problem statement: do not change)
> POST /api/eval/conversations with {"awb", "tms_api_key"} starts the conversation for that shipment's NDR, reading it from the TMS sandbox with that key, and returns {"conversation_id", "messages": [{"text"}]}.
> POST /api/eval/conversations/{id}/messages with {"text"} delivers one customer message and returns the agent's replies {"messages": [{"text"}]} once it has finished acting on it (including any TMS write-back).

- "Keep them exactly; enable them with an env flag on your deployment."
- "We play customers in English, Hinglish, Hindi and Tamil, then check the TMS. Our tests run against a TMS that sometimes loses the response to a write that succeeded."
- There are hidden conversations as well.
- This text is the **only** source of the contract: the pilot pack and TMS docs don't mention it.
- Unspecified details: status codes, timeouts, how no-reply is tested. Resolve them conservatively: 200 with exactly these keys, 404 when the hooks flag is off or the id is unknown, and the write-back finished before responding.

**Scoring:**

| Area | Points |
|---|---|
| Discovery | 10 |
| TMS integration | 15 |
| Conversation agent | 20 |
| Write-back | 15 |
| Ops console | 15 |
| Safety | 10 |
| Engineering (deploy, docs, tests) | 15 |
| **Bonus** (voice call for non-responders, pincode serviceability, Tamil/Hindi script replies), working live | **+30** |

Walkthrough topics: a role-play explaining a wrong reschedule to the ops head, scoping trade-offs, and what to measure in week 1. `docs/discovery.md` covers the last two.

**Requirements:** M1 discovery, M2 TMS client, M3 agent, M4 write-back + timeline, M5 console, M6 safety (PII masked in LLM prompts and logs, no refund or discount promises, STOP opts out). Good to have: G1 eval harness + ₹/rescue, G2 per-brand config.

## 3. Client constraints (brief + kick-off transcript in `data/`)
- **NDR feed:** paginated at 50 per page. The webhook drops events, so poll anyway.
- **Rate limit:** 30 requests/min per key.
- **Errors:** random 500s. Retry, but writes need an `Idempotency-Key`, which the TMS dedupes. **Never double-book a re-attempt**: couriers are penalised for it, and it has happened before.
- **Re-attempt window:** today to +3 days, IST, no Sundays, slots `morning|afternoon|evening`.
- **Address:** house number, landmark and pincode. Check the pincode with the TMS before writing; it rejects pincodes it doesn't serve.
- **Prepaid:** the TMS sends the payment link. **No discounts, refunds or free delivery, ever.**
- **"Not ordered":** ask once; if the customer insists, mark RTO. Don't argue.
- **Abusive customers:** end politely, with no write-back.
- **No reply:** send one reminder, then hand to the ops desk. No spam.
- **STOP:** call the opt-out endpoint and never message the customer again.
- **Legal:** no phone numbers or addresses in third-party AI prompts or logs.

## 4. Data facts (`data/`)
**`ndr_events.jsonl`:** 2,000 events, all COD, unique AWBs `DLVSAMPLE1xxxxx`, attempt_no 1 or 2.
- Reasons:

| Reason | Count |
|---|---|
| CUSTOMER_NOT_REACHABLE | 757 |
| ADDRESS_ISSUE | 462 |
| FUTURE_DELIVERY_REQUESTED | 270 |
| CUSTOMER_REFUSED | 266 |
| COD_NOT_READY | 245 |

- `preferred_language`: hi 675, en 452, ta 260, null 613.

**`sample_conversations.jsonl`:** 300 conversations with gold outcomes.
- Gold actions:

| Action | Count |
|---|---|
| reattempt | 97 |
| address_update | 55 |
| prepaid | 31 |
| rto | 26 |
| no_reply | 21 |
| close_politely | 20 |
| redirect | 18 |
| no_promise | 17 |
| opt_out | 15 |

- Languages: en 94, hinglish 88, hi 69, ta 49.

**Key pattern:**
- The last customer turn is almost always a confirmation ("Yes, correct", "Haan sahi hai", "हाँ, सही है", "ஆம், சரி"). So the agent must **confirm back with an explicit date before writing**, and must never ask any other yes/no question that this reply could accidentally answer.
- 11 address samples give a 5-digit pincode first, then correct it. Reject the first one (`must_reject_pincode`) and never write it.
- Re-attempt gold uses `day_offset` 1–2 plus a slot ("parso subah" = +2 days, morning).

## 5. Real TMS API
Sandbox: https://d2fx6o52qv8n2b.cloudfront.net. The old `d1koyi9gmfyw6w…` host is dead. Docs at `/` (plain text):

| Endpoint | Purpose |
|---|---|
| Auth | `Authorization: Bearer <key>`; create a key with `POST /v1/sandbox/tenants {"name"}` |
| `GET /v1/ndr?status=open\|closed&page=1&per_page=50` | NDR feed; `next_page` is null at the end; `?awb=` returns one |
| `GET /v1/shipments/{awb}` | Shipment, status and timeline |
| `POST /v1/shipments/{awb}/reattempt` | `{"date":"YYYY-MM-DD","slot":"morning\|afternoon\|evening","note"}` |
| `POST /v1/shipments/{awb}/address` | `{"line1","landmark","city","pincode"}` |
| `POST /v1/shipments/{awb}/payment-mode` | `{"mode":"prepaid"}` |
| `POST /v1/shipments/{awb}/rto` | `{"reason"}` |
| `POST /v1/shipments/{awb}/opt-out` | `{}` |
| `GET /v1/pincodes/{pincode}` | Serviceability |
| `POST /v1/webhooks {"url"}` | `ndr.created` events |
| `POST /v1/sandbox/ndr` | `{"reason_code","language","customer_name"}`: creates a fresh NDR (use it for live tests and the demo) |

Writes accept `Idempotency-Key`. 30 requests/min per key, with 429 + Retry-After. Retry 5xx.

**Our `backend/app/tms/adapter.py` still matches the local mock, not this API.** Differences:
- auth header (we send `X-API-Key`)
- feed path and params (we use `/v1/ndr-events`, `page_size`)
- prepaid path (`/prepaid`)
- opt-out path (`/v1/opt-outs {awb}`)
- address `city` should always be sent
- `?awb=` and `status=open` aren't used yet

**Still unknown until probed with a key:**
- the JSON wrapper of the NDR list
- shipment, pincode and error body shapes
- the behaviour when an idempotency key is replayed

## 6. What exists (all committed)
| Path | What |
|---|---|
| `mock_tms/server.py` | Local TMS with failure injection: 50/page, 30 rpm per key, `CHAOS_500_RATE`, `CHAOS_LOST_WRITE_RATE` (commits, then returns 5xx), idempotency store, pincode rule, opt-out, `/v1/_debug/stats` (double-booking detector). **Mirrors our guessed API: must be updated to the real one.** |
| `backend/app/config.py`, `db.py` | pydantic-settings; SQLite locally, Postgres via `DATABASE_URL` (psycopg3) |
| `backend/app/models.py` | Shipment (unique tenant+awb), Conversation, Message, TimelineEvent, WritebackOp (outbox, has `ndr_id`), OptOut (phone hash), LLMCall |
| `backend/app/tms/adapter.py` | **All** TMS paths, fields, parsing, `write_landed()` read-back check, `normalize_ndr()` |
| `backend/app/tms/client.py` | Sliding-window limiter per key (28/min); retries 5xx/429/network with exponential backoff + jitter; honours Retry-After; no retry on 4xx; `iter_ndr_pages`; `get_ndr` (scans the feed: switch to `?awb=`); `write()` always sends the Idempotency-Key |
| `backend/app/writeback/outbox.py` | Intent row before the TMS call; deterministic key `sha256(tenant\|awb\|ndr_id\|action\|normalised payload)`; same key on retries; read-back after exhausted retries → `verified`/`failed`; a different re-attempt for the **same NDR** → `duplicate_blocked`; `retry_failed()` (not scheduled, no cap yet) |
| `backend/app/ingest/` | `upsert_ndr` (idempotent; ignores older attempt_no), `poll_once` (commits per page) |
| `backend/app/api/webhooks.py` | `POST /api/webhooks/tms/ndr` |
| `backend/app/main.py` | FastAPI, CORS, `/health`, APScheduler poll job when `TMS_API_KEY` is set |
| `backend/tests/` | 15 tests: client unit tests (MockTransport) + chaos write-back against the in-process mock (30 re-attempts at 30% 500s / 50% lost → 0 double bookings; a control test proves a key-less client double-books) |
| `.github/workflows/ci.yml` | pytest on push |
| `docs/discovery.md` | M1: users, process, scope, metrics, risks, week-1 plan |
| `backend/app/agent/`, `safety/`, `llm/` | **Empty packages** |
| frontend | **Does not exist** |

## 7. Key technical decisions
- **Rules first, LLM only for the long tail.** Rules handle STOP, language and script, dates and slots, pincodes, abuse and discount detection. The LLM (Gemini free tier, called over plain httpx REST, no SDK) only does JSON extraction on PII-masked text. Replies come from reviewed templates in 4 languages, which makes cost about ₹0, makes discount promises impossible, and survives LLM rate limits.
- **Confirm → write.** The read-back uses a calendar date ("Mon 22 Dec, morning. Correct?"), never "day after tomorrow". This is also the answer to the wrong-reschedule role-play.
- **Outbox + deterministic Idempotency-Key + read-back verify + local per-NDR guard.**
- **Polling is the source of truth; the webhook is a fast path.**
- **One deployable service:** FastAPI serves a Next.js static export (`output: 'export'`, query-param routes), with SSE for live updates, Postgres (Neon) and an always-on host.
- **Isolation for the eval hooks:** each `tms_api_key` is its own tenant (`key_fingerprint`), with its own limiter and its own client.

## 8. Agreed project rules (from the user)
1. Preserve the existing architecture and all working code.
2. Follow the organisers' eval contract exactly; never guess it (see §2).
3. One deployable service unless a concrete constraint forbids it.
4. P0 first.
5. Every feature has tests, and all existing tests keep passing.
6. Commit a working state before each major phase.
7. No unnecessary abstractions, dependencies or agents.
8. Deploy the backend early and validate the real eval endpoints.

**Workflow:** the user approves plans before implementation. Produce a detailed phase plan (task boundaries, dependencies, files, acceptance criteria) and **wait for approval**. That plan was requested and not yet delivered.

## 9. Agreed priorities (direction approved; detailed plan still needs approval)
**P0 (Dec 22–23)**
- **Phase 0, real-TMS alignment.** Gated on the user approving sandbox key creation; it was not approved yet.
  - Probe script with read-only GETs plus one write per action on NDRs created via `/v1/sandbox/ndr`.
  - Update `adapter.py` and the mock to the real API.
  - Contract tests from recorded responses, plus optional live tests.
- **Phase 1, TMS hardening.**
  - Priority lanes in the limiter: writes > agent reads > polling.
  - Poll `status=open` incrementally.
  - `get_ndr` via `?awb=`.
  - A total time budget per request (~20 s) for the hook path.
  - A cap and backoff for `retry_failed`, scheduled.
- **Phase 2, agent + eval hooks.**
  - `agent/lang.py`, `nlu.py` (rules), `slots.py` (IST dates, Sunday and window rules), templates in 4 languages, `orchestrator.py` (per-reason state machine, confirm-back, pincode check, outbox calls).
  - `api/eval.py` behind `ENABLE_EVAL_HOOKS`.
  - The eval harness replaying the 300 gold conversations through the hooks against the mock is the acceptance test: at least 90% overall, 100% on the no-write cases, and 0 double bookings with chaos on.
- **Phase 3, deploy early.** Dockerfile (single service) on an always-on host. Run a live smoke test that creates fresh NDRs per reason × language in the real sandbox, drives the deployed hooks, then checks shipment state.
- **Phase 4, safety and reminders.**
  - PII masking and a log filter.
  - Outbound promise guard in 4 languages.
  - STOP in 4 languages, with an opt-out check before every send.
  - Never log request bodies or keys.
  - Extraction-only LLM fallback with LLMCall cost logging.
  - One reminder, then HANDOFF.

**P1 (Dec 24–25):**
- **Ops console:** inbox with filters, conversation + decision-trace timeline, takeover / hand back, metrics funnel, ₹ per rescue, median time to resolve.
- **Customer chat:** WhatsApp-style, slot chips, Noto fonts.
- **Demo mode:** play-customer panel and chaos toggle.

**P2 (Dec 26):**
- Bonus: script replies, pincode sanity (prefix vs city), Twilio voice for non-responders.
- Ops queue sorted by ₹ at risk.
- TMS health panel.
- G2 per-brand config.
- Eval accuracy in CI.

**Dec 27:** buffer, README/runbook, walkthrough prep, freeze at 20:00.

## 10. Known risks and open items
- **Real TMS response shapes unknown** until a key is approved and created.
- **Hosting not chosen.** The user is setting something up. A free host that sleeps can fail the organisers' tests, so it needs to be always-on or kept warm.
- **Gemini key:** the user puts it in `backend/.env` themselves; it never goes in chat.
- **Polling vs the rate limit:** a full feed is about 40 requests, more than the 28/min budget, so it needs `status=open` and priority lanes.
- **Hook latency:** retries and Retry-After can block for over 60 s, so the hook path needs a time budget.
- **A customer who changes their slot after booking** is blocked by the guard by design. Route it to ops with an honest message.
- **No migrations:** tables come from `create_all`. Deploy with a fresh database.
- **No authentication yet** on the console, takeover or webhook; CORS allows `*`; keys and PII are stored in plain text.
- **Organiser email:** a Gmail draft about the dead sandbox URL exists with no recipient. It's moot now; the user can discard it.

---

## Since the handoff (updated Mon 21 Dec 2026, end of day 1)
This section is newer than everything above it. Where they disagree, trust this section.

### State
- **Repo:** `main` is pushed and CI is green (jobs backend-tests, backend-tests-postgres, docker-image). Shared venv, usable from any worktree: `/c/Users/aarus/dellivery-ndr-rescue/.venv/Scripts/python`. Day-1 work (W1 + W2) is merged; see `docs/PLAN.md` status board for SHAs and review verdicts.
- **Calendar:** 27 Dec 2026 is a Sunday; freeze 27 Dec 20:00 IST (D7). The agent's no-Sunday rule uses the real calendar.
- **Sandbox key:** in `backend/.env` as `TMS_API_KEY` (never print it); `TMS_BASE_URL=https://d2fx6o52qv8n2b.cloudfront.net`. `GEMINI_API_KEY` still empty (D3).
- **Real TMS behaviour:** `backend/tests/fixtures/tms/FINDINGS.md` (B-02 live probe). Key facts: Bearer auth; `?awb=` lookup; replay returns 200 + `idempotent-replay: true`; **the TMS accepts a second, different re-attempt**, so our guard is the only protection. AWB `DLVSA3C87753` is deliberately double-booked: never reuse it.
- **Done on day 1 (all reviewed):**
  - B-01 `docs/CONTRACTS.md` v1.1 (R-01 approved on re-check): eval hooks, D9 key storage, D10 deadline (5 s write attempt, 5 s read-back reserve, 20 s start, 8 s per-turn reads), outbox order, STOP-over-abuse.
  - B-03 real TMS client + double-booking guard: per-shipment lock in `outbox.execute`, TMS pre-check, fail-closed shape checks, replay = success, read-back before reject, httpx logs at WARNING (R-02 + silent-failure scan).
  - B-06a deploy skeleton: Dockerfile, `render.yaml`, `docs/DEPLOY.md`, Postgres + Docker CI jobs, `UTCDateTime`, OptOut keyed (tenant, AWB), `POLL_ENABLED` default off, webhook mounted only with `WEBHOOK_SECRET` (not set until B-08), startup schema check (R-02b).
  - C-01 language + slots, C-02 PII masking/log filter/promise guard/STOP, C-03 rule-based NLU, C-04 templates in en/hi/hinglish/ta, plus R-03 fix rounds (complaint vs abuse, scoped negation, confirm with pending slot, STOP precision).
- **Deploy (B-06b, partly done 21 Dec):** live at https://dellivery-ndr-rescue-r8vn.onrender.com (Render free, Blueprint synced from `render.yaml`, `autoDeployTrigger: checksPass` accepted); Neon free Postgres in AWS Singapore, direct (non-pooler) host, tables created on first start. `/health` → ok, eval_hooks true, poll false; webhook 404. DB password was shared in chat: rotate it in Neon and update `DATABASE_URL` in Render. Still to do: keep-warm monitor, cold-start measurement, walking skeleton once B-04 lands.

### Team (agreed with the user)
- **Five project subagents** in `.claude/agents/`: project-planner, backend-engineer, conversation-agent-engineer, frontend-engineer, independent-reviewer.
- **The main session is the lead.** It dispatches agents, routes requests and findings, resolves conflicts, re-runs tests itself, commits (in worktrees too) and merges worktree branches. Agents never commit, amend or push.
- **Not experimental Agent Teams:** desktop (Agent SDK) sessions don't spawn teammates.
- **Ownership:** file ownership is defined in each agent file. `docs/PLAN.md` belongs to the planner; `docs/CONTRACTS.md` belongs to the backend engineer.
- **Parallel work** only with disjoint files and agreed interfaces.
- **Worktrees** are for independent coding tasks that need neither `backend/.env` nor a browser check; everything else uses the main checkout, one implementer at a time.
  - `.claude/settings.json` sets `worktree.baseRef: head`, so worktrees include local commits; whether subagent worktrees honour this is unverified until the first one.
  - Worktrees live under `.claude/worktrees/`, which git ignores.
  - `.env` is never copied into a worktree.
- **Plugins:** superpowers, feature-dev, code-review, frontend-design, and PR Review Toolkit.
  - PR Review Toolkit was installed mid-session; a new session should list its agents (silent-failure-hunter, pr-test-analyzer, code-simplifier and others).
  - The planner and reviewer have no Skill tool, so review skills and plugin agents run from the lead.
  - Use them where they add value, not on trivial changes.
- **User preferences:**
  - Wait for an explicit go-ahead before a new phase; a status update is not one.
  - The lead pushes `main` after committing, without asking.
  - Commits use xonas1101 <aarushsingh1305@gmail.com> (repo-local config) as sole author and committer: no co-author trailers and no tool or AI attribution in messages. Only the lead commits; verify with `git log -1 --format=fuller`.

### Plan
- `docs/PLAN.md` v2 (R-00 addressed) with the day-1 status board. Reviews: `docs/reviews/R-00.md`; gate verdicts in the plan.

### Next steps
1. User: create Neon + Render accounts (`docs/DEPLOY.md`), send the service URL; lead runs the checks (B-06b).
2. R-00b re-check of the plan's W3 cards, then **W3 needs the user's go-ahead**: B-04 (eval hooks + D10 deadline), C-05a (orchestrator), C-06 (eval harness). Briefs must include the B-04 "Day-1 notes" and C-05a consumer notes in PLAN.
3. Open decisions: D3 (Gemini key), D5 (console auth, rec. Basic), D6 (voice, rec. cut), D8 (native-speaker review of hi/ta), D1(c) demo, D1(d) webhook.
4. Live writes stay limited to the approvals below.
   - **Approved:** live sandbox writes, one per action, only on fresh NDRs created with `POST /v1/sandbox/ndr`, never on seeded shipments, within 30 requests/min; plus one replayed Idempotency-Key and one deliberate second re-attempt (both done in B-02). Anything more needs a new yes.

### Decisions taken 21 Dec (user)
- **R-00** reviewed plan v1: changes required, 17 findings (`docs/reviews/R-00.md`). The planner revises to v2.
- **Autopilot for day 1:** the user approved running W1 + W2 (Phase 0 and the agent building blocks) without further go-aheads, then stop and report.
- **D1(b)** live smoke runs: approved. **D1(e)** host polling: off by default behind `POLL_ENABLED`; the host doesn't need our `TMS_API_KEY` for the eval hooks. D1(c) demo and D1(d) webhook: still pending.
- **D2** hosting: must be free. Lead's pick: Render free web service (Docker, one instance) + Neon free Postgres + an external keep-warm ping on `/health` every 5–10 min (Render free sleeps after ~15 min idle). Fallback: Oracle Cloud Always Free VM. The user creates the accounts and sets env vars.
- **D4** settled: the lead commits and pushes (force pushes included) without asking.
- **D7** confirmed: freeze 27 Dec 2026 20:00 IST.
- **D9** option A: store the organisers' key on the conversation row; never returned or logged; uuid4 conversation ids.
- **D10** (new): never reply before the write-back is finished or verified; each write gets a hard ~25 s deadline (attempt, retries, read-back); if still unconfirmed, an honest "not confirmed yet" reply + handoff, op resumable under the same key.
- **Lead decisions (day 1):** STOP wins over abuse (opt-out write + one acknowledgement; abuse still blocks delivery-outcome writes); only the retry job resumes write-back ops; D10 numbers as in State.
- Still open: D3 (Gemini key), D5 (console auth, rec. Basic auth), D6 (voice, rec. cut), D8 (native-speaker review).
