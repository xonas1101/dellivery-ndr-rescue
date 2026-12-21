# Dellivery NDR Rescue

[![CI](https://github.com/xonas1101/dellivery-ndr-rescue/actions/workflows/ci.yml/badge.svg)](https://github.com/xonas1101/dellivery-ndr-rescue/actions/workflows/ci.yml)

An AI agent that rescues failed cash-on-delivery shipments. It reaches the customer on a WhatsApp-style chat in English, Hindi, Hinglish or Tamil, fixes what can be fixed (a new slot, a corrected address, a switch to prepaid), and writes the outcome back to the TMS without ever double-booking a courier.

> India AI Open, Round 2: Forward Deployed Engineer build. Work in progress.

## Architecture
```
TMS NDR feed ──poll (source of truth)──┐
TMS webhook ───fast path───────────────┴─▶ ingest (idempotent upsert) ─▶ agent orchestrator ─▶ customer chat
                                                                               │
                              write-back outbox ◀──────────────────────────────┘
                              (Idempotency-Key, retry, read-back verify) ─▶ TMS
                                                                               │
                              per-shipment timeline ─▶ ops console (takeover, metrics)
```

## Status
| Area | State |
|---|---|
| Discovery note: users, process, scope, metrics, risks | ✅ [docs/discovery.md](docs/discovery.md) |
| TMS client: retries, backoff, rate limit, pagination | ✅ [backend/app/tms/client.py](backend/app/tms/client.py) |
| Idempotent write-back + read-back verification | ✅ [backend/app/writeback/outbox.py](backend/app/writeback/outbox.py) |
| NDR ingest: poller + webhook, per-shipment timeline | ✅ [backend/app/ingest](backend/app/ingest) |
| Conversation agent (4 languages), eval hooks | 🚧 next |
| Safety: PII masking, promise guard, STOP | 🚧 |
| Ops console + customer chat (Next.js) | 🚧 |
| Eval harness on 300 gold conversations, ₹ per rescue | 🚧 |

## How write-backs stay safe
The TMS returns random 500s, allows 30 requests a minute per key, and sometimes loses the response to a write that actually succeeded. A naive retry double-books the courier, which has happened to Dellivery before.

1. **Intent first.** Each write is stored in an outbox row before the TMS is called.
2. **Deterministic Idempotency-Key** from tenant, AWB, NDR, action and normalised payload. Every retry reuses it, so the TMS deduplicates.
3. **Retry only what is retryable.** 5xx, 429 (honouring `Retry-After`) and network errors are retried with exponential backoff and jitter. 4xx such as an unserviceable pincode are final answers.
4. **Read-back.** If every response was lost, the shipment is read back to check whether the write landed (`verified`) or not (`failed`, sent to the ops queue).
5. **Local guard.** A second, *different* re-attempt for the same NDR is refused before it reaches the TMS.

`test_no_double_booking_under_chaos` runs 30 re-attempts with 30% random 500s and 50% lost responses: 0 double bookings, exactly 30 writes. A control test shows that a client without the key does double-book on the same mock.

## Repo layout
```
backend/app/tms/        adapter.py (all TMS paths + fields), client.py
backend/app/writeback/  outbox.py
backend/app/ingest/     service.py (upsert), poller.py
backend/app/api/        webhooks.py
backend/tests/          client unit tests, chaos write-back tests
mock_tms/server.py      local TMS stand-in with failure injection
data/                   organiser pilot pack (2,000 NDRs, 300 gold conversations)
docs/discovery.md       discovery note
```

## Run locally (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements.txt
```
Start the mock TMS (terminal 1):
```powershell
.\.venv\Scripts\python -m uvicorn mock_tms.server:app --port 8001
```
Start the API (terminal 2):
```powershell
cd backend; copy .env.example .env; ..\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```
Run the tests:
```powershell
cd backend; ..\.venv\Scripts\python -m pytest -q
```

## About the TMS sandbox
The hosted sandbox URL in the brief did not resolve during the build (NXDOMAIN on public DNS). Everything TMS-specific sits in [adapter.py](backend/app/tms/adapter.py), and [mock_tms/server.py](mock_tms/server.py) reproduces the behaviour described in the kick-off call: 50 per page, 30 requests a minute per key, random 500s, Idempotency-Key dedupe, lost responses after a successful write, pincode serviceability, opt-out. Moving to the real API means changing the adapter only.
