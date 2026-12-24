# Dellivery NDR Rescue

[![CI](https://github.com/xonas1101/dellivery-ndr-rescue/actions/workflows/ci.yml/badge.svg)](https://github.com/xonas1101/dellivery-ndr-rescue/actions/workflows/ci.yml)

An AI agent that rescues failed cash-on-delivery shipments. It reaches the customer on a WhatsApp-style chat in English, Hindi, Hinglish or Tamil, fixes what can be fixed (a new slot, a corrected address, a switch to prepaid), and writes the outcome back to the TMS without double-booking a courier. An ops console lets a person watch every conversation and take over at any point.

> India AI Open, Round 2: Forward Deployed Engineer build.

**Live service:** https://dellivery-ndr-rescue-r8vn.onrender.com ([health](https://dellivery-ndr-rescue-r8vn.onrender.com/health)). The console and the customer chat need a [login](#test-logins). The design is described in [ARCHITECTURE.md](ARCHITECTURE.md).

## Results
| Check | Result | Reproduce |
|---|---|---|
| 300 gold conversations | 300/300 | `python eval/run.py --ci` |
| 185 robustness conversations (native digits, injection attempts, spaced pincodes, STOP inside a sentence) | 183/185 (the other 2 ended in a handoff to ops after repeated simulated TMS errors, no write; 185/185 with outages off) | same command |
| 215 generated variations of the gold cases | 215/215 | `python eval/run.py --chaos --data eval/adversarial.jsonl` |
| Wrong writes, writes before the customer confirmed, refund or discount promises | 0 | part of each run |
| Double bookings with injected 500s and lost responses | 0 | part of each run |
| Live sandbox, 23 Dec: address, prepaid, return and opt-out flows | 6/6 end in the expected TMS state, p95 reply 0.36 s | [run record](docs/reviews/B-07-live-topup.md) |
| Live sandbox, 23 Dec, deployed service: harder conversations in English, Hindi, Hinglish and Tamil | 10/10 end in the expected TMS state, p95 reply 0.41 s | [run record](docs/reviews/R-08-final-live.md) |

The first five run against the local mock TMS, and we developed the agent on these conversations, so read them as regression checks rather than a forecast for unseen customers. RTO reduction and re-attempt success can only be measured in a pilot; the metrics page says so instead of estimating them. Targets are in the [discovery note](docs/discovery.md).

## Feature status
| Feature | Status |
|---|---|
| Discovery note | Done: [docs/discovery.md](docs/discovery.md) |
| TMS integration: feed, webhook, rate limit, retries | Done. The webhook is on; polling is built but off on the live service |
| Conversation agent in English, Hindi, Hinglish and Tamil | Done |
| Evaluation endpoints | Done, on in the live service |
| Idempotent write-back and per-shipment timeline | Done |
| Ops console: queue, decision trace, takeover, metrics | Done |
| Safety: PII masking, no refund or discount promises, STOP | Done |
| Pincode check before an address is written | Done |
| Replies in Hindi and Tamil script | Done. A native speaker has not checked the Tamil |
| One reminder, then handoff to the desk | Done |
| Per-brand rules | Done for prepaid on or off |
| Voice in the browser chat | Built. Not yet checked with a person speaking |
| Phone calls to customers who don't answer | Not built |
| Real WhatsApp channel | Not built, simulated by the web chat |

## How it works
```
TMS NDR feed ──poll (source of truth)──┐
TMS webhook ───fast path───────────────┴─▶ ingest (idempotent upsert) ─▶ agent orchestrator ─▶ customer chat
Eval hooks ──────────────────────────────────────────────────────────────▶      │
                              write-back outbox ◀───────────────────────────────┘
                              (Idempotency-Key, retry, read-back) ─▶ TMS
                              per-shipment timeline ─▶ ops console (live updates, takeover, metrics)
```
One FastAPI process serves the API, the scheduled jobs and the static Next.js console. Postgres (Neon) holds the state. On the live service the webhook is on. Polling and auto-start are built but switched off there, so that background traffic never uses the rate limit.

### Conversations
- **Rules first, LLM for the leftovers.** Rules read language, slots, addresses, pincodes, refusals and STOP. Only a message they can't read goes to Gemini, with personal details masked, and it may only return structured fields. With the LLM off or down, the agent keeps working.
- **Replies are fixed templates**, never generated text, and a guard blocks any discount or refund promise, including in messages typed by the ops desk. If the desk claims a booking the TMS has not confirmed, it gets a warning.
- **Nothing is written without a yes.** The agent reads back the exact date, address or action, and only a reply to that question counts.
- **STOP is final.** One acknowledgement, the opt-out is written to the TMS, then silence.
- **It hands over when it should:** after repeated unclear replies, a rejected or unconfirmed write, or no answer to the reminder.
- **Browser voice** in the customer chat (Chrome and Edge): speech fills the message box, and only Send sends it. Speech input goes to the browser vendor's speech service, so the page asks people to type addresses and phone numbers. Replies are spoken only with an on-device voice.
- **Per-brand rules** in [brands.yaml](backend/app/agent/brands.yaml): prepaid can be switched off for a brand.

### Write-backs
The TMS returns random 500s, allows 30 requests a minute per key, and sometimes loses the response to a write that succeeded. A naive retry double-books the courier, which has happened to Dellivery before.

1. **Intent first.** Each write is stored in an outbox row before the TMS is called.
2. **Deterministic Idempotency-Key** from tenant, AWB, NDR, action and normalised payload. Every retry reuses it, so the TMS deduplicates.
3. **Retry only what is retryable.** 5xx, 429 (honouring `Retry-After`) and network errors are retried with backoff. A 4xx such as an unserviceable pincode is a final answer.
4. **Read-back.** If every response was lost, the shipment is read to see whether the write landed. If that is still unknown, the customer is told it isn't confirmed yet and ops see it.
5. **Local guard.** A second, different re-attempt for the same NDR is refused before it reaches the TMS.

`test_no_double_booking_under_chaos` tests this with 30 re-attempts under 30% random 500s and 50% lost responses. Its control test shows that a client without the key does double-book on the same mock.

## Run it locally (Windows PowerShell)
Needs Python 3.12+ and Node 22.12+ (CI uses 26). Run everything from the repo root.

Set up once:
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
```
Terminal 1, the mock TMS:
```powershell
.\.venv\Scripts\python -m uvicorn mock_tms.server:app --port 8001
```
Terminal 2, the app with a throwaway local database:
```powershell
$env:DATABASE_URL = "sqlite:///./local.db"
$env:TMS_BASE_URL = "http://127.0.0.1:8001"
$env:TMS_API_KEY = (Invoke-RestMethod -Method Post http://127.0.0.1:8001/v1/sandbox/tenants -ContentType application/json -Body '{"name":"local"}').api_key
$env:LLM_PROVIDER = "none"; $env:ENABLE_DEMO = "true"; $env:FRONTEND_DIR = "frontend/out"
$env:CONSOLE_USER = "local"; $env:CONSOLE_PASSWORD = "local-only-password"
.\.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --port 8000
```
Open http://127.0.0.1:8000/chat/ to play the customer and http://127.0.0.1:8000/console/ for the ops desk. The chaos control on the chat page drops the TMS response after a write, so you can watch the recovery in the decision trace.

> The app also reads a `.env` file from the folder it starts in. Start it from the repo root as above, so that a `backend/.env` holding real credentials is never picked up by accident.

All settings, with safe local defaults, are listed in [backend/.env.example](backend/.env.example). To use a file instead of the variables above, copy it to `.env` in the repo root, which git ignores.

### Test logins
| Where | User | Password |
|---|---|---|
| Local, with the commands above | `local` | `local-only-password` |
| Live service | `accio` | `India@ai-open` |

The evaluation endpoints need no login. They take a TMS sandbox key in the request.

Tests:
```powershell
cd backend; ..\.venv\Scripts\python -m pytest -q; cd ..
npm --prefix frontend test
$env:PYTHONIOENCODING = "utf-8"; .\.venv\Scripts\python eval\run.py --ci --no-save
```
CI runs all of these on every push. The eval step fails on a single wrong or unconfirmed write, missed opt-out or refund promise, not only on low accuracy. CI also runs the backend suite on both SQLite and Postgres and builds and starts the Docker image.

## Operating it
| Situation | What to do |
|---|---|
| Is it healthy? | `/health` shows the running commit and which features are on. The metrics page counts retries, 429s, 5xx and network errors per TMS key. |
| The TMS is failing | Nothing to do at first. Unconfirmed writes are finished by the retry job with the same key; those it gives up on go to the "Needs human" queue. |
| "Needs human" is filling up | Open the conversation, read the trace, then **Take over** to reply yourself. The agent stays silent until you hand back. |
| The LLM is down or costly | Set `LLM_PROVIDER=none`. The rules carry on, and unclear messages go to ops. |
| Stop the demo | Set `ENABLE_DEMO=false`. It must be off during any evaluation run, because the demo uses real rate limit. |
| Bad deploy | Roll back in Render; see [DEPLOY.md](docs/DEPLOY.md#7-redeploy-and-roll-back). |

Known limits: one process only, because locks, the rate limiter and the scheduler live in memory. WhatsApp is simulated by the web chat. The Tamil texts have not been checked by a native speaker. The free hosting plan sleeps without a keep-warm ping.

## AI usage log
**In the product:** Gemini (`gemini-3.5-flash-lite`) reads customer messages the rules can't. It gets masked text and returns only an intent, a date and a slot. It never writes a reply or decides an action.

**In building it:** I used Claude Code throughout, 21 to 24 December. It wrote most of the code, tests and documentation, under my direction. Its role definitions are in [.claude/agents](.claude/agents).

| Work | What AI did | What I did |
|---|---|---|
| Discovery and planning | Researched the problem, drafted the discovery document, and developed the project plan ([plan](docs/PLAN.md)) | Defined the project vision, priorities, constraints, and approved the plan |
| Architecture and design | Explored implementation options and proposed architectural approaches | Made key product and architectural decisions, including hosting, authentication, browser voice, polling strategy, demo limits, and deadlines |
| Backend, agent and frontend | Designed and implemented the backend, AI agent, frontend, integrations, and automated tests | Directed development, reviewed implementations, refined requirements, and guided iterations, including a complete homepage redesign |
| Quality assurance and review | Conducted independent review runs, identified potential bugs, improved test coverage, and generated realistic test conversations ([records](docs/reviews)) | Evaluated findings, prioritized fixes, and approved changes |
| Language and conversation quality | Developed conversation templates, evaluated language quality, and generated 12 suggested improvements ([suggestions](eval/language_suggestions.md)) | Reviewed and approved the language improvements |
| Deployment and infrastructure | Implemented the Dockerfile, CI/CD workflows, and deployment documentation | Configured hosting, provisioned secrets, managed deployment, and validated the live application |

**What the AI got wrong, and how it was caught:** the first agent passed all 300 gold conversations but missed STOP when other words surrounded it. Fresh test conversations exposed that. The first fix was too broad and opted out customers who only meant "wait", which a second round caught. Those cases are now regression tests.

## Where things are
```
backend/app/agent/      language, intent and slot reading, templates, orchestrator, brand rules
backend/app/tms/        adapter.py (TMS paths and fields), client.py (retries, rate limit)
backend/app/writeback/  outbox.py, chaos.py (demo failure injection)
backend/app/ingest/     upsert, poller, auto-start
backend/app/safety/     PII masking, promise guard
backend/app/llm/        extraction-only fallback
backend/app/api/        eval hooks, console, demo, webhook, auth
frontend/src/           ops console, customer chat, metrics
eval/                   replay harness and case sets
mock_tms/server.py      local TMS with failure injection
data/                   organiser pilot pack
ARCHITECTURE.md         diagram, data model, trade-offs
docs/                   discovery note, interface contracts, plan, deploy guide, walkthrough prep
```
