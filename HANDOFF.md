# Session handoff: Dellivery NDR Rescue

India AI Open, Round 2, Forward Deployed Engineer build. **Deadline: Sun 27 Dec 2026, 23:59 IST** (confirmed on the organisers' page 22 Dec; code freeze 20:00). Handoff written Sun 21 Dec 2026.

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

## Since the handoff (updated Wed 23 Dec 2026, morning)
This section is newer than everything above it. Where they disagree, trust this section.

### State (Wed 23, morning)
- **Everything in the plan that needs no user action is built and merged**, about two days ahead. Milestones M0, M1 and "P0 done" were met on Tue 22. Deadline **Sun 27 Dec 23:59 IST**; our freeze is Sun 27 20:00.
- **Done today:** F-03 and F-04 browser checks (local backend, temp SQLite, mock TMS); R-07 and all its fixes; B-07 live top-up S21 to S26, 6/6, 37 requests, message p95 0.36 s (**live run 1 of 4**); B-06b AC7 persistence (a stored conversation answers after a redeploy); B-13 health API; B-15 registration script; C-12 and B-12 eval gate in CI; C-11 per-brand prepaid switch; F-05 health panel; F-06 browser voice (code only); R-08 parts 1 and 2 (approve with fixes, applied); README rewritten.
- **F-04 live part passed (Wed 23, 10:27), so "P1 done" is met on the code side** (language fixes still to come). Commit `48446b9`, local backend with temp SQLite against the real sandbox, three fresh NDRs. Hindi: explicit-date confirm-back, booked in one attempt. Tamil with every write response dropped: the read-back verified it. Read straight from the TMS afterwards: exactly one `REATTEMPT_SCHEDULED` on each of the two booked shipments. Hinglish: one follow-up from the server, then the button disables; a finished chat is refused (409). No overflow at 360 px, no key in the log. The demo on the Render URL is checked too (see the webhook fix below).
- **B-15 done (Wed 23, 11:09):** the user set `TMS_API_KEY`, `ENABLE_DEMO=true` and `WEBHOOK_SECRET` in Render; `/health` shows `demo: true`, `webhook: true`. `register_webhook.py --live` ran once: HTTP 200. A fresh sandbox NDR (`DLVS28805806`) was already in our database when we posted the same item to our own receiver about 5 minutes later (`new: false`), so the TMS had delivered it.
- **Demo create broken by the webhook, fixed (Wed 23):** the user got "The sandbox TMS did not answer" on Render with no failed TMS request in Metrics. The TMS webhook stored the new NDR before the demo did, and the demo refused the existing row. `claim_for_demo` now takes over a row only our webhook has touched (CONTRACTS C8.2, v2.6.4). Local live checks run with the webhook off, so they cannot show this. **Demo on Render checked by the user after the fix (Wed 23, commit `c082fc8`): the write-back showed Verified.**
- **Wave of Wed 23, evening:** interim review of `bb3c9bb..e46e2f4`: approve with fixes, no blockers, fixes applied (PLAN v2.7 still shows it as running). Webhook: an event that is not an NDR is 422, a lost insert race answers 200. Demo create holds the shipment lock. The promise guard also blocks "return your amount" and "cancel the fee". Home page copy no longer claims every customer is messaged, and links to metrics instead of the chat, which is off during the evaluation. New: `docs/walkthrough.md`. The eval now has its own money-word check, `eval/money_words.py`, separate from the product's guard: when the `no_promise` wording changes (C-14), change its refusal sentences too. Home page and a full demo booking with every write reply dropped were checked in a local browser after these changes. Never run the demo with `AUTOSTART_ENABLED` or `POLL_ENABLED` on.
- **Final R-08 (offline part) pulled forward to Wed 23, on `8d7f0b5`: changes required, all applied.** 256 new conversations found what 364/364 had missed. Blocker: STOP with other words around it was not an opt-out and a booking could follow. Majors: a day inside an address, one-part address corrections, "my house no is 45", a discount next to online payment, a yes with a harmless remark, phone numbers in words reaching the LLM. The merged code was replayed on all 256: 0 double bookings, every listed transcript fixed. 28 new eval cases (extra set now 92). Decisions: "stop calling me, deliver tomorrow" still books; "already paid" always goes to ops. Known, left as they are: "can't do tomorrow or Friday" gets the generic reply, "after 7 tomorrow" asks for the slot, "only the pincode is wrong" asks for the whole address, desk messages that mention refunds at all are blocked, "pay by card at the door" is read as online payment. **Live part passed the same evening: 10 of 10 on Render (`88ef840`) with fresh sandbox NDRs, `docs/reviews/R-08-final-live.md`; 2 of the 4 allowed live runs used. Still to do for R-08: cold-start timing and a short re-check of the language fixes.**
- **C-14 and F-R8 done (Wed 23, evening):** the lead's first pass found 12 lines to change (`eval/language_suggestions.md`); the user approved all and they are applied in templates, web app and home page example.
- **Second blind round (254 new conversations on `2faa568`):** 196 correct, 0 double bookings, 0 writes without a yes. The first STOP fix was too wide: "wait, stop. I want it on friday" opted out. Rule now: a "stop" followed by a request is "hold on", except STOP in capitals as its own clause, which always opts out. A bare "don't bother me" is still a complaint, as in the gold set. All findings are fixed and merged: the same 254 now score 252, and the 2 left are STOP judgement calls ("Pls stop i am in a meeting", a bare Tamil "don't bother me"). Decisions: "after 3 pm" asks for the slot instead of guessing afternoon; "after 5/6/7" and "after office" are evening; "only the pincode is wrong" reads back the address line on file; romanised Tamil gets Tamil-script replies; a yes that needs a filler word ("haan beta") never confirms a return.
- **Third round (on `7f48e1a`): 152 new ordinary conversations, 145 correct before these fixes, 152 after; 0 double bookings.** It also found that the round 2 fixes had broken three things: "stop, wrong number" no longer opted out, "pareshan mat ho, message kar dena" did, and "return kar do mat" confirmed the return. All fixed, with near-miss tests. Decisions: only a positive request (a delivery verb or a day, with no complaint next to it) keeps the chat open after a "stop"; when unsure, opt out. "nahi return karo" is asked again, because a return cannot be undone. A bare area name sent alone ("kothrud") is asked about, since it reads like a person's name. "Pls stop i am in a meeting" now opts out. Lesson: every wide rule caused a new fault; narrow rules only, and replay all sets after each change. Known: "A wing" after the read-back asks for the whole line; "near Axis Bank" as the very first message is not understood.
- **Home page redesigned (Wed 23):** a worked example in four languages (answer yes or no as the customer, and the shipment slip changes), the four rules, and links to the queue, metrics and chat. It runs in the page only. `homeExample.test.ts` fails when its replies drift from `templates.py`, so after the C-14 language fixes update `frontend/src/lib/homeExample.ts` too.
- **C-10 closed, not built:** a pincode re-check question drops gold from 300/300 to 263/300, because the gold scripts end after the yes. The read-back already names the city.
- **Eval gate (R-08 M1):** the first version passed an agent that ignored every STOP. It now also fails on any wrong write, any missed opt-out or polite close, and any action or language under 90%. After the second review pass it also fails on any write before the customer's yes, any success reply the TMS does not back up, and any refund or discount promise. Four broken agents in `eval/doubles.py` prove it.
- **Tests:** 5313 backend, 372 frontend, gold 300/300, adversarial 215/215, extra 183/185 (the other 2 end in a handoff after repeated simulated TMS errors, nothing written; 185/185 with outages off). The backend suite is faster as 3 parallel pytest processes over separate files (each gets its own temp database).
- **Plan:** `docs/PLAN.md` v2.7 is up to date. Only the final R-08 on Sat 26 is left. Merge the C-14 template fixes and the frontend phrase fixes (F-R8) together: `homeExample.test.ts` reads `templates.py`.
- **Contract:** `docs/CONTRACTS.md` v2.6.5. Demo budget default is 20 a minute.

- **Thu 24 Dec:** `ARCHITECTURE.md`, the README submission sections and a complete `backend/.env.example` added. The owner edits the README; ask before changing it. Cold start timed (`docs/DEPLOY.md` section 8): the first requests after sleep got a 502, so the keep-warm monitor stays on until 31 Jan.
- **Live run 3 of 4 (Thu 24, `49ca5fb`): 9 of 9**, including the round 2 and 3 fixes (`docs/reviews/R-08-final-live.md`). One live run left.
- **Voice check (Thu 24), in progress:** "Speak new replies" did nothing when no conversation was open, because it stored the conversation id. It is now one switch for the whole page. English mic and spoken reply confirmed by the user. From their feedback, dates are now spoken in full ("Friday 25 December") and the opening message of a chat created with the switch on is spoken. Hinglish is now read by an on-device Hindi voice, which gets the words in Devanagari (`frontend/src/lib/voice/hinglish.ts`; a test fails if a template uses a word that is not listed there). With no Hindi voice, the Indian English one reads it with English day names and the page shows a note. Not yet heard with a real Hindi voice. Frontend tests: 380. The demo laptop has English voices only, so Hindi and Tamil replies stay as text there.
- **Database hours:** the retry and reminder jobs kept Neon awake all day (12.7 of 100 free compute hours used by Thu 24). `app/idle.py` now slows them to one pass an hour after 2 quiet hours. Backend tests: 5319 passed, 2 skipped. Close console tabs after use: the live stream also keeps the database awake.

### Still true from Tue 22
- **Live:** https://dellivery-ndr-rescue-r8vn.onrender.com (`/health` shows the commit). On `/health`: eval hooks on, `llm: gemini`, `console_auth: true`, `frontend: true`, `demo: false`, `tick: true`, poll/autostart/webhook off. The console at `/console/` works behind Basic auth and shows Live (user-checked). Render env: `DATABASE_URL`, `PHONE_HMAC_SECRET`, `ENABLE_EVAL_HOOKS`, `TMS_BASE_URL`, `OPS_CONTACT`, `GEMINI_API_KEY`, `LLM_PROVIDER=gemini`, `CONSOLE_USER`, `CONSOLE_PASSWORD`, `FORWARDED_ALLOW_IPS=*`, `AUTH_TRUSTED_PROXY_HOPS=3` (Render chains three X-Forwarded-For hops, measured with the `xff_shape` log line).
- **Gemini:** `gemini-2.5-flash-lite` answers 404 for new keys; we use `gemini-3.5-flash-lite` with `thinkingLevel: low`, 4.5 s timeout. Live check: 5/6 correct readings, 1 safe timeout, about Rs 0.02.
- **Render auto-deploy caveat:** `cfbe8e9` deployed although its CI failed, so `checksPass` is not a reliable gate. Check CI before trusting a deploy.
- **Local `backend/.env`:** `DATABASE_URL` points at production Neon. Tests and eval force temp SQLite; any local server or probe must export a temp SQLite `DATABASE_URL` first (PLAN §0 BROWSER_CHECK runbook). `LLM_MODEL` there is `gemini-3.5-flash-lite`.
- **Built by Tue 22, all reviewed:** B-04/C-05/C-06/B-05/B-16/I-01 (hooks, agent, harness, retry job, auto-start), C-07 reminders + `tick`, C-08 LLM extraction fallback, C-09 (native digits, spaced pincodes, regional injection phrases, `remind_now`), B-08 auth/CORS/headers/webhook secret/`/me`/commit in `/health`, B-10 console API + SSE, B-11 demo endpoints + `/remind` + static frontend + Node Docker stage, F-01..F-04 (console, takeover/composer/metrics, customer chat + demo panel, code only). Reviews R-04, R-06, R-00c (approve with fixes, applied), R-05 (approve with fixes, applied).

### Next steps
Waiting on the user, in order:
1. **Voice check any time from now** (item 4): everything it needs is live. Demo off during any live smoke run.
2. **Any quiet half hour:** pause the keep-warm monitor so the lead can time a cold start (B-06b AC6).
3. **Fri 25, 12:00:** Hindi review of `eval/template_review.md`, Tamil by back-translation. Also new: `clarify_no_prepaid`, the "Not confirmed" chat labels, the mic labels and the spoken "hidden address" phrases (`frontend/src/lib/voice/clean.ts`). Then C-14 fixes.
4. **Fri 25 evening:** voice check together in Chrome or Edge on the Render URL (F-06 AC5; fallback Sat 10:00). Check which on-device Hindi and Tamil voices the demo laptop has.
5. Ask before `AUTOSTART_ENABLED`; never set `POLL_ENABLED`.

Lead: final R-08 on a pinned commit and final deploy (Sat 26), final live smoke and walkthrough prep (Sun 27). `ENABLE_DEMO=false` from the freeze through the evaluation. Live writes stay within D1(b): fresh NDRs only, never seeded shipments, never `DLVSA3C87753`.

### Team and working rules
- Five project subagents (planner, backend, conversation agent, frontend, independent reviewer); the main session is the lead and the only committer. Worktrees for coding tasks that need neither `.env` nor a browser; never `cd` into a worktree from the lead shell on Windows (use `git -C` and subshells).
- `docs/PLAN.md` belongs to the planner, `docs/CONTRACTS.md` to the backend engineer, HANDOFF/README/docs to the lead.
- **User preferences:** wait for an explicit go-ahead before a new phase; the lead pushes (force with lease included) without asking; commits by xonas1101 <aarushsingh1305@gmail.com> as sole author and committer, no co-author trailers and no tool or AI attribution.

### Decisions (user)
- D1(b) live smoke approved; D1(c) paced live demo using `TMS_API_KEY` on Render for the demo only; D1(d) register the webhook; D1(e) polling off.
- D2 free hosting (Render + Neon + keep-warm). D3 Gemini key provided. D4 lead pushes without asking. D5 HTTP Basic console auth. D6 voice: build it as **browser voice** (Web Speech API, task F-06); Twilio dropped (trial needs a paid upgrade). D7 freeze 27 Dec 20:00 IST. D8 user reviews Hindi, Tamil by back-translation. D9 organiser key stored on the conversation row. D10 about 25 s write deadline with honest "not confirmed yet" replies.
- Lead decisions (day 2): soft handoff after unclear turns; a write that never reached the TMS is retried only by the customer's own yes; maybe-sent writes are finished by the retry job even after STOP; returns need an explicit yes; demo scoped to demo-created shipments; auto-start defers when the TMS state is unknown.
