# Dellivery NDR Rescue

An AI agent that rescues failed cash-on-delivery shipments over a WhatsApp-style chat, in English, Hindi, Hinglish and Tamil, and writes the outcome back to the TMS safely.

> India AI Open, Round 2: Forward Deployed Engineer build. Work in progress.

```
TMS (poll + webhook) → ingest → agent orchestrator → customer chat
                                        ↓
                    idempotent write-back outbox → TMS
                                        ↓
                      timeline + ops console (takeover, metrics)
```

- Discovery note: [docs/discovery.md](docs/discovery.md)
- Mock TMS for local development: [mock_tms/server.py](mock_tms/server.py)

## Run locally (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements.txt
.\.venv\Scripts\python -m uvicorn mock_tms.server:app --port 8001      # terminal 1
cd backend; copy .env.example .env; ..\.venv\Scripts\python -m uvicorn app.main:app --port 8000   # terminal 2
```

## Data
`data/` holds the pilot pack from the organisers: 2,000 NDR events and 300 sample conversations with gold outcomes.
