# Architecture

Dellivery NDR Rescue is one deployable service: a FastAPI process that serves the API, the conversation agent, the scheduled jobs and the static Next.js console. State lives in Postgres (Neon). It runs on Render as a single Docker container.

Contents: [diagram](#diagram), [one customer message](#what-happens-to-one-customer-message), [components](#components), [data model](#data-model), [write-back](#write-back), [safety](#safety-and-access), [trade-offs](#trade-offs), [limits](#known-limits-and-what-comes-next).

## Diagram
```mermaid
flowchart LR
    subgraph outside[Outside]
        TMS[(TMS API)]
        EVAL[Organisers' tests]
        CUST[Customer in the web chat]
        OPS[Ops desk]
        GEM[Gemini API]
    end
    subgraph app[One FastAPI process]
        HOOKS["Eval hooks<br/>/api/eval"]
        WH["Webhook receiver<br/>/api/webhooks/tms"]
        DEMO["Demo and chat API<br/>/api/demo"]
        CON["Console API and live stream<br/>/api/console"]
        ING["Ingest<br/>(idempotent upsert)"]
        AG["Agent orchestrator<br/>rules, state machine, templates"]
        SAFE["Safety<br/>PII masking, promise guard, STOP"]
        LLM["LLM fallback<br/>extraction only"]
        OUT["Write-back outbox"]
        CLIENT["TMS client<br/>rate limit, retries"]
        JOBS["Scheduled jobs<br/>retry, reminders, polling"]
    end
    DB[(Postgres)]

    TMS -- ndr.created --> WH --> ING
    JOBS -- "poll (off on the live service)" --> ING
    EVAL --> HOOKS --> AG
    CUST --> DEMO --> AG
    OPS --> CON
    CON -- takeover, desk replies --> AG
    AG <--> SAFE
    AG -- unreadable messages only --> LLM -- masked text --> GEM
    AG -- after the customer's yes --> OUT --> CLIENT --> TMS
    AG -- NDR and pincode reads --> CLIENT
    JOBS -- unfinished writes --> OUT
    AG & ING & OUT & CON --> DB
```

## What happens to one customer message
1. The route takes the conversation's lock, so two messages in one conversation never run at the same time.
2. Rules read the language, intent, date, slot, address and pincode. STOP and abuse are checked in every state.
3. If the rules can't read it and no question is open, personal details are masked and Gemini may return an intent, a date and a slot. Anything outside that fixed shape is ignored.
4. The state machine picks the next step. When it has everything, it reads the exact date, address or action back to the customer.
5. Only a yes to that read-back starts a write, and the write goes through the outbox.
6. The reply is a fixed template in the customer's language, and it claims success only if the TMS confirmed the write.
7. Every step adds a timeline row, which the console shows live.

```mermaid
stateDiagram-v2
    [*] --> OPENED
    OPENED --> COLLECTING: customer replies
    OPENED --> AWAITING_CONFIRMATION: everything in one message
    COLLECTING --> AWAITING_CONFIRMATION: read-back sent
    AWAITING_CONFIRMATION --> COLLECTING: no, or a change
    AWAITING_CONFIRMATION --> RESOLVED: yes, and the write is confirmed
    AWAITING_CONFIRMATION --> HANDOFF: write rejected or unconfirmed
    COLLECTING --> HANDOFF: repeated unclear replies
    OPENED --> HANDOFF: no answer after one reminder
    HANDOFF --> COLLECTING: clear request after unclear replies
    OPENED --> CLOSED: STOP or abuse
    COLLECTING --> CLOSED: STOP or abuse
    AWAITING_CONFIRMATION --> CLOSED: STOP or abuse
```
This shows the main paths. The full rules are at the top of [orchestrator.py](backend/app/agent/orchestrator.py).

## Components
| Part | Job | Code |
|---|---|---|
| Eval hooks | The two endpoints from the problem statement, behind `ENABLE_EVAL_HOOKS` | [api/eval.py](backend/app/api/eval.py) |
| TMS adapter and client | The adapter holds every TMS path and field. The client limits the request rate per key and retries | [tms/](backend/app/tms) |
| Ingest | Stores each NDR once, whether it came from the webhook, a poll or an eval hook | [ingest/](backend/app/ingest) |
| Agent | Language, intent and slot reading, state machine, templates, per-brand rules | [agent/](backend/app/agent) |
| LLM fallback | Extraction on masked text, with a call cap and a strict parser | [llm/](backend/app/llm) |
| Outbox | Records the intent, writes with an idempotency key, checks the result | [writeback/outbox.py](backend/app/writeback/outbox.py) |
| Safety | PII masking, STOP detection, blocking of refund and discount promises | [safety/](backend/app/safety) |
| Console and chat | Inbox, decision trace, takeover, metrics and customer chat | [frontend/src/](frontend/src) |
| Eval harness | Replays conversations through the eval hooks against a mock TMS that injects failures | [eval/](eval), [mock_tms/](mock_tms) |

### Endpoints fixed by the organisers
```
POST /api/eval/conversations                 {"awb", "tms_api_key"} -> {"conversation_id", "messages": [{"text"}]}
POST /api/eval/conversations/{id}/messages   {"text"}               -> {"messages": [{"text"}]}
```
The second one answers only after any TMS write-back has finished or reached its deadline. The internal APIs are specified in [docs/CONTRACTS.md](docs/CONTRACTS.md).

## Data model
```mermaid
erDiagram
    SHIPMENT ||--o{ CONVERSATION : has
    SHIPMENT ||--o{ TIMELINE_EVENT : records
    SHIPMENT ||--o{ WRITEBACK_OP : "is changed by"
    CONVERSATION ||--o{ MESSAGE : contains
    CONVERSATION ||--o{ WRITEBACK_OP : requests
    CONVERSATION ||--o{ LLM_CALL : "may cause"
    SHIPMENT ||--o| OPT_OUT : "may have"

    SHIPMENT {
        int id PK
        string tenant "unique with awb"
        string awb
        string ndr_id
        string brand
        string reason_code
        string customer_phone "PII"
        string address_line1 "PII"
    }
    CONVERSATION {
        string id PK
        int shipment_id FK
        string state
        string language
        json context_json "collected fields, open question"
        string outcome
        bool agent_paused "human takeover"
    }
    MESSAGE {
        int id PK
        string conversation_id FK
        string role "agent, customer, ops, system"
        string text
    }
    TIMELINE_EVENT {
        int id PK
        int shipment_id FK
        string type
        json detail_json
    }
    WRITEBACK_OP {
        int id PK
        int shipment_id FK
        string ndr_id
        string action
        string idempotency_key UK
        string status
        int attempts
    }
    OPT_OUT {
        string tenant PK
        string awb PK
        string source
    }
    LLM_CALL {
        int id PK
        string conversation_id
        string prompt_masked
        float cost_inr
        int latency_ms
    }
```
- **Tenant** is a fingerprint of the TMS key, so each key sees only its own shipments and has its own rate limit.
- **Phone and address have columns only on `shipment`.** What a customer types is also stored in `message`, and a confirmed address in the outbox payload. Neither is written to the logs.
- **The idempotency key is unique in the database.** The same intent can't create a second outbox row.
- **Opt-outs are per shipment**, as in the TMS.

All columns are in [models.py](backend/app/models.py).

## Write-back
The TMS returns random 500s and sometimes loses the response to a write that succeeded. A careless retry then books the courier twice.

1. Store the intent in the outbox and commit, before any TMS call.
2. For a re-attempt, read the shipment first. If it already has a booking for this NDR, don't book another.
3. Send the write with a key derived from tenant, AWB, NDR, action and payload. Every retry reuses it.
4. After an unknown result (5xx, timeout, network error), read the shipment before sending again. If the write is there, it is done.
5. If the outcome is still unknown at the deadline (about 25 seconds), tell the customer it isn't confirmed yet. The retry job finishes it with the same key.
6. A 4xx is normally final, and the desk sees it. After an unknown attempt, the shipment is read first.

The tests run this with 30% random 500s and 50% lost responses and find no double booking. A control test shows that a client without the key does double-book.

## Safety and access
- **Personal data:** names, phones, addresses and pincodes are masked before a Gemini call, and the call is dropped if a check still finds any.
- **Prompt injection:** the LLM can't write replies or choose an action, so an injected instruction can at most produce a wrong intent. The customer still has to confirm the read-back.
- **Promises:** replies are templates, and a guard checks every outgoing text, including those typed by the desk.
- **Access:** everything needs a login except `/health`, the eval hooks and the webhook, which checks its own secret. Without a configured password, the console refuses to serve.

## Trade-offs
| Choice | Why | Cost |
|---|---|---|
| Rules first, LLM only for what they can't read | Predictable, fast, almost free, works when the LLM is down | More language rules to maintain, and unusual wording can need a second question |
| Templates instead of generated replies | No invented promises, and every sentence can be reviewed | Less natural conversation |
| Always confirm before writing | A wrong date or an unwanted return is costly | One more message per conversation |
| One process with in-memory locks and rate limiter | Simple, enough for a pilot, no Redis | Can't run a second instance until those move to Postgres or Redis |
| Postgres outbox instead of a message queue | The intent is saved with the rest of the state | Retries wait for the next job run, every 30 seconds |
| Polling as the source of truth, webhook as the fast path | The webhook drops events | Polling uses rate limit, so it is off on the live service |
| Static console served by the API | One deploy, one origin, no CORS | No server-side rendering |
| HTTP Basic login | Quick and safe enough over HTTPS for a pilot | One shared login, no roles |
| Web chat instead of WhatsApp | Business API approval takes longer than the build | The real channel still needs an integration |
| TMS key stored on eval conversations | The retry job needs it to finish a write | It is stored unencrypted, so production needs encryption or a secret store |

## Known limits and what comes next
- One instance only, as described above.
- RTO reduction and re-attempt success aren't measured. They need a pilot with real deliveries.
- The free hosting plan sleeps without a keep-warm ping.
- Next: the WhatsApp Business API, shared locks and rate limits for several instances, individual logins with roles, and a pilot on two brands with a holdout group.
