# Dellivery NDR Rescue: interface contracts

**v1.2 (C1–C5), task B-04, Tue 22 Dec 2026** (v1.1 by B-01, approved on the R-01 re-check). Owner: backend-engineer. Status: **v1.2 is B-04's implementation catch-up, pending gate R-04**. It adds B-03's and B-06a's surface (C2.6, C3.11), the lead's R-01 N1/N2 decisions, four lead decisions raised by C-05a (C3.2, C3.6, C4.5), and records what B-04 built. See the change log.

v1.1 was written from `main` at `04961fc`, plus C-01 (`d1d39d8`) and C-02 (`f3e3dd5`); B-03 and B-06a have merged since, so the "(B-03)" markers below now name code on `main`. Sources: `HANDOFF.md` ("Since the handoff" wins), `docs/PLAN.md` v2, `docs/reviews/R-00.md`, `backend/tests/fixtures/tms/FINDINGS.md`, R-01's findings F1–F13.

Conventions:
- A name with no marker exists on `main` today. **"(B-03)"** marks a name B-03 added (merged `16096bc`). **"(B-04)"** marks a name B-04 has built (this version). **"new, added by X"** means task X must create it with exactly this name and signature. If X needs a different name, it says so in its report and the contract is updated in the same merge (C5).
- "Orchestrator" means `app.agent.orchestrator`, or, until it exists, B-04's stand-in with the same signatures (C1, F9).
- Paths are relative to `backend/` unless they start with `mock_tms/`, `eval/` or `docs/`.

---

## C1 Orchestrator interface

Module `app.agent.orchestrator` (new, added by C-05a; C-05b extends it; C-07 fills in `tick`).

**Stand-in (B-04).** Until the module exists, `app/api/eval.py` holds a stand-in with the same three signatures: it greets, echoes and never writes.
- It is chosen **only** when `import app.agent.orchestrator` raises `ModuleNotFoundError` with `e.name == "app.agent.orchestrator"`. Any other import error propagates, so a broken orchestrator never silently falls back.
- At startup the app logs which one is active, and `/health` reports it as `"orchestrator": "real" | "stand-in"` (B-04).
- The stand-in is deleted **by B-05**, not in the C-05a merge (lead decision, R-00b). Until then it stays as dead fallback code once `app.agent.orchestrator` exists.
- **Seam (B-04):** the routes call `app.api.eval._orchestrator()`, which returns `resolve_orchestrator()` (the real module, or the stand-in `app.api.eval.STAND_IN`). Tests monkeypatch `_orchestrator` to inject an orchestrator, and simulate absence with `sys.modules["app.agent.orchestrator"] = None`. `orchestrator_kind()` returns `"real"` or `"stand-in"`. At startup a broken real module (any other import error) fails the app's lifespan instead of falling back.

### C1.1 Signatures

```python
from datetime import datetime
from sqlmodel import Session
from app.models import Conversation, Shipment
from app.tms.client import TmsClient

def start_conversation(
    session: Session,
    shipment: Shipment,
    *,
    channel: str,                      # "eval" | "web"   (C3.2)
    tms_api_key: str | None = None,    # eval only; stored on Conversation.tms_api_key (D9)
    tms_shipment: dict | None = None,  # TMS shipment (C3.8) read by the caller; None if unavailable
    now: datetime | None = None,       # timezone-aware; default datetime.now(timezone.utc)
) -> tuple[str, list[str]]:            # (conversation_id, reply texts)
    ...

def handle_customer_message(
    session: Session,
    client: TmsClient,                 # this conversation's tenant client (C2.2)
    conversation: Conversation,        # loaded in `session` by the caller, inside the conversation lock
    text: str,
    *,
    now: datetime | None = None,       # timezone-aware
) -> list[str]:                        # reply texts, possibly []
    ...

def tick(session: Session, *, now: datetime | None = None) -> int:
    """Reminder/handoff pass (C-07). Returns the number of conversations it changed. Stub returning 0 until C-07."""
```

### C1.2 Who does what

| Concern | `start_conversation` | `handle_customer_message` | `tick` |
|---|---|---|---|
| Callers | eval start route (B-04); poller `on_new` (B-16, `channel="web"`, no key); demo (B-11); harness orchestrator mode (C-06) | eval message route (B-04); demo play-customer (B-11); harness (C-06) | scheduler job (registered by B-08, interval in settings) |
| DB session | Opened by the caller with `app.db.session_scope()` (commits on exit, rolls back on exception, `expire_on_commit=False`) | Same. The caller acquires the conversation lock, **then** loads the `Conversation` in this session and passes it in, so it is never a stale copy | Same; `tick` commits after each conversation it changes |
| Creates the `Conversation` row | **Yes.** `id=str(uuid.uuid4())`; copies `shipment_id, awb, brand, reason_code` from the shipment; sets `channel` and `tms_api_key` | No | No |
| Per-conversation lock | Not needed (the id is new) | **Held by the caller** for the whole call: load, handle, commit | Taken by `tick` for each conversation with `timeout=0`; skips a conversation that is busy |
| Per-shipment write lock | Not taken | Not taken by the orchestrator. `outbox.execute` takes it (order below) | Not taken |
| TMS calls | **None.** The caller has already read the NDR and shipment | Either reads sharing one turn deadline, or exactly 1 `outbox.execute` and no other read (C1.3 rule 5) | None |
| D10 deadlines | n/a | **Reads:** the orchestrator creates `Deadline(settings.tms_read_deadline_s)` once per turn and passes it as `deadline=` to every read in the turn. **Writes:** `outbox.execute` applies `WRITE_DEADLINE_S` itself (C2.3) | n/a |
| `Message` rows | Orchestrator persists the greeting(s) (`role="agent"`) | Orchestrator persists the inbound text first (`role="customer"`), then every reply (`role="agent"`) | Orchestrator persists the reminder or handoff note (`role="agent"`) |
| Return | Texts of the `agent` messages created by this call, in order | Same | Count |
| Exceptions | Only programming errors | `TmsError` never escapes (rule 6). Only programming errors | Only programming errors; one conversation's failure must not stop the pass |

Locks live in `app.locks` (B-04). They are process-local (single instance, D2) and not re-entrant (`threading.Lock`):
- `conversation_lock(conversation_id: str, timeout: float | None = None)` is a context manager. It raises `LockBusy` (new, B-04) if not acquired within `timeout` (`None` = wait).
- `shipment_lock(tenant: str, awb: str, timeout: float | None = None)` is a context manager with the same `LockBusy` behaviour. It is used only inside `outbox.execute`/`outbox.resume`.
- **Lock order:** conversation lock, then shipment lock. Nothing acquires a conversation lock while holding a shipment lock.

**Order of operations inside `outbox.execute`** (B-04 builds this around B-03's logic). Everything happens inside one `Deadline(settings.write_deadline_s)`, which the caller may also pass in:
1. Normalise the payload and compute the Idempotency-Key.
2. **Commit** the session. No SQLite write transaction is held while waiting.
3. Acquire `shipment_lock(tenant, awb, timeout=deadline.remaining())`. **On timeout:**
   - return `unconfirmed`, with `op_id` = the id of an existing op for this key, or `None`;
   - **no op row is created or changed and no TMS call is made**; in particular `next_retry_at` is left as it was (R-01 N2);
   - add a `writeback_unconfirmed` event with `reason: "shipment_lock_timeout"`.
4. Read the op row for this key and the NDR's re-attempt op rows **fresh**, with `.execution_options(populate_existing=True)`, so another thread's committed changes replace whatever the session already holds.
5. If the op is `succeeded`/`verified`, return it (no TMS call). If it exists and is not final (`pending`, `failed`), it is **re-sent under the same Idempotency-Key**, inside this deadline, and counts as one execution (R-01 N1, C3.4).
6. Re-attempt guard (C3.4): first the local rows, then the TMS pre-check read (`get_shipment`, inside the deadline).
7. Insert the intent row and the `writeback_requested` event if they are new, then **commit**.
8. Make the HTTP write attempts, then the read-back if needed (C2.3).
9. Record the result and the event, then **commit**.
10. Release the shipment lock.

**Retry job and conversations (B-05).** The retry job updates a conversation (C3.6) only **after** `resume` has returned and the shipment lock is released, inside `conversation_lock(id, timeout=0)`. If the conversation is busy, it skips it; the next pass reconciles ops that are `ok` but whose conversation `outcome` is still null, `handoff` or `no_reply`.

### C1.3 Rules every implementation follows

1. **Replies** are exactly the `Message(role="agent")` rows created during the call, in creation order. Each one is a separate customer-visible message: plain text, newlines allowed, no markup.
2. **Before any agent message is stored:** `app.safety.guard.check_promise(text).blocked` must be false, and the shipment must not be opted out (C3.7). A blocked text is not sent. The handoff template is sent instead, with a `guard_blocked` event and a handoff.
   - **Exception:** the single STOP acknowledgement of rule 11 is stored and sent even though the `OptOut` row was just created.
3. **Writes go only through** `app.writeback.outbox.execute(session, client, shipment, action, payload, conversation_id=conversation.id)` (`conversation_id` and `deadline` are keyword-only, C3.4). Never `client.write`, `client.send` or `client.request` (C-05a AC2). Success is claimed only when `result.ok`.
4. **Confirm before write:** every `writeback_requested` event follows a `confirm_back` event in the same conversation. For a re-attempt, the confirm-back names the explicit date (`app.agent.slots.format_date_slot`); for an address, it names the pincode. At confirm time, the slot is re-checked against `now` with `app.agent.slots.check`.
5. **Per-turn I/O budget:** one `handle_customer_message` call does **either** TMS reads that all share one `Deadline(TMS_READ_DEADLINE_S = 8 s)`, **or** exactly 1 `outbox.execute` and no other TMS read.
   - Pre-write checks (pincode serviceability, `client.get_pincode` (B-03)) happen in the turn that produces the confirm-back, not in the confirming turn.
   - The re-attempt guard's shipment read runs inside `execute` and counts against the write deadline.
   - This is how "pre-write reads are trimmed first" (D10) holds by construction.
6. **TMS failures** (`TmsError`, including `deadline_exceeded`) and non-ok `WritebackResult`s become honest replies, never an exception or a success message:

   | Result status (C3.4) | Reply | Handoff |
   |---|---|---|
   | `rejected` | honest failure | yes |
   | `failed` | "not confirmed yet, ops will follow up" (a `failed` op may still have landed) | yes |
   | `unconfirmed` | "not confirmed yet, ops will follow up" (D10) | yes |
   | `duplicate_blocked` | an honest "already booked" message | yes |
   | a failed read | honest reply; never a write | yes, or ask again |

7. **`now`** must be timezone-aware (`app.agent.slots` raises on naive values). Stored datetimes follow C3.1.
8. **Transactions:**
   - The orchestrator **commits** (not just flushes) its session **before every TMS call, reads included**. A turn therefore never holds a SQLite write transaction across network I/O.
   - `outbox.execute` also commits before and after the TMS call (C1.2). Everything added before a write is durable, and the orchestrator never relies on a rollback across a TMS call.
   - The caller's `session_scope` commits at the end.
   - SQLite connections use `timeout=30` (busy wait; new, added by B-06a in `db.py`).
9. **`agent_paused`** (ops takeover): store the customer message (and `last_customer_at`), send nothing, return `[]`. The state does not change. Exception: STOP (rule 11).
10. **States** are defined in C3.2. `CLOSED` is terminal: the message is stored and `[]` returned (C4.5), except for rule 11. Every other state still answers.
11. **STOP wins** (`app.safety.guard.is_stop`). A message that is STOP, alone or together with abuse, is handled as STOP in **every** state, including after an abuse close. The only exception is an AWB that is already opted out.
    - The orchestrator:
      - creates the `OptOut` row (C3.7) whatever the write result is;
      - runs one `opt_out` write through `outbox.execute`;
      - sends **one acknowledgement** (the exception in rule 2). While `agent_paused`, no acknowledgement is sent; ops see the `opt_out` event;
      - moves the conversation to `CLOSED`, with outcome `opt_out`.
    - From then on, nothing more is sent to this (tenant, AWB).
    - **"No write-back" for abuse** means no delivery-outcome write (`reattempt`, `address`, `prepaid`, `rto`). The `opt_out` write is always allowed.
12. **Start:**
    - If the AWB is opted out (an `OptOut` row for `(shipment.tenant, shipment.awb)`, or `tms_shipment["opted_out"] is True`): create the conversation in `CLOSED`, outcome `opt_out`, no messages; create the `OptOut` row if it is missing (`source="tms"`); return `(id, [])`.
    - Otherwise: greet per F9 (`preferred_language`, else the short en + hi greeting); state `OPENED`; set `first_contact_at`.
    - The greeting must reflect the shipment's write-back state: local ops for `shipment.ndr_id`, and `tms_shipment` `status`/`next_attempt`. It never invites a second, different re-attempt as if none were booked.
13. **One conversation per start.** A repeat start for the same (tenant, AWB) creates a new conversation (C4.3). `tick` reminds only the newest non-terminal conversation of a shipment.
14. **Only the retry job resumes an op** (lead decision). The orchestrator never re-runs a `pending` or `failed` op: **the orchestrator never re-confirms within a conversation**. A bare "yes" or a repeated confirmation in `HANDOFF` triggers no write; it gets a holding reply. (`execute` itself would re-send a non-final op under its key, R-01 N1; this rule is what keeps that to the retry job.)

---

## C2 TMS client provisioning and test seam

### C2.1 Tenants
- **Tenant id** = `app.tms.client.key_fingerprint(api_key)` (sha256 hex, first 12 characters). It applies to every key: each organiser key, and our own `TMS_API_KEY` for the poller and webhook. `Shipment.tenant` always holds a fingerprint. The `"default"` docstring in `models.py` is wrong, and B-06a fixes it. The webhook keeps `key_fingerprint(settings.tms_api_key or "default")`.
- **Isolation:** each key gets its own tenant, its own `TmsClient` and its own limiter. Rows of different tenants never affect each other: shipments are unique per (tenant, AWB), opt-outs are keyed by (tenant, AWB), and Idempotency-Keys include the tenant.

### C2.2 Client factory and client surface
Factory (B-04, in `app/tms/client.py`):
```python
def get_client(api_key: str) -> TmsClient
    # One client per key fingerprint, cached for the life of the process; thread-safe.
    # A key the TMS rejects (401/403) is evicted from the cache (TmsClient.send drops itself on any 401/403).
    # Limiter: limiter_for(api_key, TMS_RATE_LIMIT_PER_MIN - 2)  (exists; 28/min).
    # It is shared by everything in the process that uses that key: hooks, retry job, poller.
def client_for_conversation(conversation: Conversation) -> TmsClient
    # get_client(conversation.tms_api_key) for channel "eval";
    # get_client(settings.tms_api_key) otherwise; ValueError if the key is empty.
def set_client_builder(builder: Callable[[str], TmsClient] | None) -> None
    # Test seam: replaces how get_client builds a client for a key and clears the cache.
    # None restores the default builder, TmsClient(api_key).
```

Client surface (B-03 unless marked otherwise):

| Method | Returns |
|---|---|
| `get_ndr(awb)` | one `?awb=` request; the item carries `status`; a missing NDR raises `TmsError(status=404)` |
| `get_ndr_page(page=1, per_page=50, status="open")` | `{"items", "page", "per_page", "total", "next_page"}` |
| `iter_ndr_pages(per_page=50, start_page=1, max_pages=None, status="open")` | an iterator over pages |
| `get_shipment(awb)` | the shipment dict (C3.8) |
| `get_pincode(pincode)` | `{"pincode", "valid", "serviceable"}` |
| `pincode_serviceable(pincode)` | `bool` (`valid and serviceable`) |
| `create_sandbox_ndr(reason_code, language, customer_name)` | the NDR item (sandbox, tests and B-07 only) |
| `write(action, awb, payload, idempotency_key)` | `TmsResponse(status, body, headers, attempts, uncertain)` with `.replayed`. **Only `outbox` may call it** |
| `send(...)`, `request(...)` | transport; never called by agent code |

- **`TmsError`** has `status`, `body`, `retryable`, `code`, `tms_message`, `attempts` and `uncertain` (B-03), plus `deadline_exceeded: bool` (B-04). A deadline error keeps the last attempt's `status`/`body` (e.g. 429 or 500) and has `retryable=True`.
- **Deadlines:** every read method has `deadline: Deadline | None = None`, `write` has `deadline=`, and `send` has `deadline=`, `attempt_timeout_s=` and `reserve_s=` (B-04; see C2.3).

### C2.3 Deadlines and timeouts (B-04)
**`Deadline`.** `app.tms.client.Deadline(seconds: float)` provides `.remaining() -> float` (≥ 0) and `.expired -> bool`. It uses a monotonic clock.

**Limiter.** `RateLimiter.acquire(timeout: float | None = None) -> float` (B-04). If no slot frees up within `timeout`, it raises **at once, without waiting**, `TmsError("rate-limit wait exceeds deadline", retryable=True, deadline_exceeded=True, attempts=0, uncertain=False)`, and **no request is sent**. The client always calls it with `timeout=deadline.remaining()`. Waiting for the limiter therefore counts against the deadline.

**Per-attempt HTTP timeout.**
- Let `r` = the attempt cap (below), capped by the time left.
- Each attempt uses `httpx.Timeout(connect=min(2, r), read=r, write=r, pool=r)`.
- Every backoff sleep and Retry-After wait is capped by the time left: a wait that would reach the deadline (for writes, the read-back reserve) is not started, and the call raises at once. So a 429 with `Retry-After: 60` ends the call immediately instead of sleeping.
- Nothing waits past the deadline. When it runs out, the client raises `TmsError(..., retryable=True, deadline_exceeded=True)`.
- The timeout travels on the request (`http.build_request(..., timeout=)` + `http.send`), so it works with any `httpx.Client`. The in-process `TestClient` transport ignores timeouts; hang tests use a uvicorn-served mock (`live_mock` fixture in `tests/conftest.py`).

**Reads.** `deadline=None` means `Deadline(settings.tms_read_deadline_s)` (8 s) for that call. The attempt cap is `tms_timeout_s` (10).

**Writes** (`outbox.execute`, `outbox.resume`). Everything runs inside `Deadline(settings.write_deadline_s)` (25 s) unless the caller passes `deadline=`. That covers the shipment-lock wait, the guard reads, every limiter wait, the attempts, the backoff and the read-back.

**The write loop** (lead decision, R-01 F2):
- Per-attempt cap: `TMS_WRITE_ATTEMPT_TIMEOUT_S` = 5 s. Effective `r = min(5, remaining − READBACK_RESERVE_S)`.
- No new write attempt starts once `remaining < READBACK_RESERVE_S` (5 s). Sleeps are capped at `remaining − READBACK_RESERVE_S`.
- If no attempt got a definitive answer, **one read-back (`get_shipment`) is always made before returning `unconfirmed`**, using the remaining time (≥ about 5 s).

**Outcomes when time runs out:**

| What happened | Result | Op status |
|---|---|---|
| The read-back shows the write landed | `verified` | `verified` |
| The read-back shows it did not land, and the loop stopped because of the deadline or reserve | `unconfirmed` | stays `pending` |
| The read-back itself fails or times out | `unconfirmed` | stays `pending` |
| The re-attempt pre-check read runs out of time (e.g. 429 with a long Retry-After) | `unconfirmed`, nothing sent | `pending` (new op) or unchanged; it blocks a different slot (C3.4) |
| Retries were exhausted before the deadline (no deadline involved) | B-03's semantics apply: `failed` / `rejected` / `verified` (C3.4) | same |

**Consequence:** when only the write hangs (the mock's "commit then hang" mode), the result **must be `verified`**. B-04 AC10 tightens accordingly (see the change log).

**Start (lead decision, R-01 F3).** The start route uses one `Deadline(START_DEADLINE_S = 20)`:
- `get_ndr` may use all of it; 503 is returned only after it expires;
- `get_shipment` then runs best effort on whatever remains (it is skipped if nothing remains).

### C2.4 Where the eval key lives (D9, option A)
- **Stored:** `Conversation.tms_api_key`, which exists, on every `eval` conversation. It is not stored anywhere else: not on `Shipment`, `WritebackOp`, `TimelineEvent`, `Message` or `LLMCall`.
- **Never** in any HTTP response (hooks, console C6, demo), log line, exception message, timeline `detail`, SSE event or LLM prompt. Logs identify a tenant by its fingerprint only. Request bodies are never logged.
  - A database error must not carry it either: the engine is created with `hide_parameters=True` (new, added by B-06a in `db.py`), so `str()` of a SQLAlchemy error has no bound values. B-06a's test proves a DB error's `str()` lacks the key.
- **Used by:**
  - the hooks, for every turn of that conversation (customer-driven, no time limit);
  - the scheduled retry job (B-05), **capped**: it uses an organiser key only for ops created within the last **60 minutes**, and for at most **5** retry-job executions per op, through the same per-key limiter.
    - The window is setting `EVAL_KEY_RETRY_WINDOW_MIN`, default 60; the cap is setting `WRITEBACK_RETRY_MAX`, default 5. Both are new, added by B-05.
    - Past either cap, the op gives up (C3.4) with a `writeback_gave_up` event (`reason`: `eval_key_window` or `max_retries`).
- The retry job finds the key through `WritebackOp.conversation_id` → `Conversation.tms_api_key`. It skips the op if the key is missing.
- Conversation ids are `str(uuid.uuid4())`: unguessable, lowercase, hyphenated, 36 characters.

### C2.5 Harness and test seam (C-06, I-01, B-04 tests)
1. **Temp DB.** Set `DATABASE_URL=sqlite:///<tempdir>/<name>.db` in `os.environ` **before importing any `app` module**: `app.db` builds the engine at import time and `get_settings()` is cached. Then call `app.db.init_db()`.
   - `backend/tests/conftest.py` already does this for pytest. `eval/run.py` must do it itself.
   - Never rely on the default `sqlite:///./ndr_rescue.db`, which is relative to cwd.
   - Also set `LLM_PROVIDER=none` and `TMS_API_KEY=` (empty), and leave `POLL_ENABLED` unset. Hooks mode also needs `ENABLE_EVAL_HOOKS=true` before the import.
2. **One mock tenant per run:**

   ```python
   import mock_tms.server as srv
   from fastapi.testclient import TestClient

   http = TestClient(srv.app)
   key = http.post("/v1/sandbox/tenants").json()["api_key"]
   ```

   Each mock tenant deep-copies the 2,000 seed NDRs (R-00 F7), so never create one per case.
3. **One NDR per case:** `client.create_sandbox_ndr(reason_code, language, customer_name)` (B-03), or `POST /v1/sandbox/ndr` with Bearer auth. Either returns 201 with an NDR item (C3.8); use its `awb`.
   - Like the real TMS, every created NDR is a clone of seed #1: same phone and address, `courier_remark` always "Phone switched off, no answer at door".
   - Score address cases on `line1`, `landmark` and `pincode`, not on `city`.
4. **Raised limits and no real sleeps:**
   - Mock side: set `srv.RATE_LIMIT_PER_MIN` ≥ 100000.
   - Our side: `set_client_builder(lambda k: TmsClient(k, http=http, limiter=RateLimiter(100000), sleep=lambda s: None))`. `RateLimiter` and the `sleep` parameter both exist.
   - Before B-04 is merged, orchestrator mode may build that `TmsClient` directly.
   - I-01 AC2 ("real limits") uses `RateLimiter(28)` with the real `time.sleep` and the mock at 30/min.
5. **Chaos knobs** (module attributes of `mock_tms.server`, also settable through `GET|POST /v1/_debug/chaos` (B-03)):
   - `CHAOS_500_RATE`, `CHAOS_LOST_WRITE_RATE`;
   - `FORCE_REPLAY_409`, `FAIL_READBACK`, `FAIL_NEXT_WRITES`, `LATENCY_MS` (B-03);
   - **"commit then hang"** (B-04): `HANG_WRITE_RATE` (probability, default 0) and `HANG_S` (seconds, default 30). A shipment write, new or a replay, is applied, then its response is held for `HANG_S` outside the tenant lock (reads keep answering). `HANG_RELEASE` (a `threading.Event`) ends every hang at once (test teardown).
   - `FORCE_429_RETRY_AFTER` (B-04): when > 0, every TMS request (not `/v1/sandbox`, `/v1/_debug`) gets 429 with that `Retry-After`.
   - `FORCE_REPLAY_409` answers a replayed key with 409 and error code `IDEMPOTENCY_CONFLICT` (B-03; never observed on the real TMS).

   **The mock's defaults are not zero** (`CHAOS_500_RATE` 0.10, `CHAOS_LOST_WRITE_RATE` 0.20). A non-chaos run must therefore set **both rates to 0 explicitly**. Set the knobs by attribute (pytest `monkeypatch`) or through `/v1/_debug/chaos`, and seed `random`.
6. **Oracles:**
   - `GET /v1/_debug/stats?api_key=<key>` returns `writes` and `double_booked_awbs`. An AWB is double-booked when it has more than one `REATTEMPT_SCHEDULED` after the latest `DELIVERY_FAILED` (B-03).
   - `GET /v1/_debug/shipments/{awb}?api_key=<key>` returns the shipment plus `ndr_id`, `writes` and `reattempts_since_failure`.
   - `POST /v1/_debug/shipments/{awb}/delivery_failed?api_key=<key>` simulates a new failed attempt, which creates a new NDR for the AWB (B-03).
7. **Clock.**
   - The mock validates re-attempt dates (today to +3 days, no Sunday) against **its own wall clock** in IST and has no clock override. Orchestrator mode therefore passes `now=datetime.now(timezone.utc)`, i.e. the wall clock; a fake `now` is only for unit tests that don't write to the mock.
   - Expected dates and slots are computed **per case**, at the time that case runs (not once per run), so a run that crosses midnight or a slot cut-off still scores correctly.
8. **Modes:**
   - **orchestrator mode:** per case, in its own `session_scope()`:
     - `upsert_ndr(s, key_fingerprint(key), ndr_item, source="eval")`;
     - `start_conversation(s, shipment, channel="eval", tms_api_key=key, tms_shipment=None, now=...)`;
     - for each turn, `handle_customer_message(s, client, conv, text, now=...)`, using a fresh `session_scope()` per turn and reloading `conv` by id in that session.
   - **hooks mode:** `fastapi.testclient.TestClient(app.main.app)` against the C4 routes, with `tms_api_key=key`.

### C2.6 B-03 adapter surface (exists)
`app.tms.adapter` holds every TMS path, header and field (the client is transport-only):
- `ShapeError(ValueError)`: a 2xx body that is not the documented shape. The client turns it into an uncertain, retryable `TmsError` (status `None`), so callers fail closed; it never becomes defaults.
- `check_shipment(body, awb) -> dict`: `GET /v1/shipments/{awb}` must carry the same `awb`, a list `timeline` of objects, and `next_attempt` (`null` or an object), else `ShapeError`. `get_shipment` applies it.
- `parse_ndr_page`, `parse_ndr_by_awb`, `parse_pincode`, `parse_serviceable` raise `ShapeError` the same way.
- `WRITE_SUMMARY_KEYS` = `{awb, status, next_attempt, address, payment_mode, payment_link, opted_out}`; `is_write_summary(body)` is true when a body has all of them. A 2xx write whose summary does not show the write keeps `succeeded` and its event gets `summary_mismatch: true` (R2-10).
- `write_landed(action, payload, shipment_or_summary)` and `existing_reattempt(shipment) -> {date, slot, count, source} | None` (C3.4 guard).
- `log_path(path)`: path template for logs, never the AWB or pincode.

---

## C3 Shared data

### C3.1 Datetime convention (R-00 F10)
**Decision.** Every datetime column **stores naive UTC**. In Python, **every datetime value is timezone-aware UTC**. A column type enforces the conversion at the ORM boundary:
- `UTCDateTime` is a SQLAlchemy `TypeDecorator` over `DateTime` (new, added by B-06a, in `app/models.py`). Every datetime field declares it: `Field(..., sa_type=UTCDateTime)`.
- On bind, an aware value is converted to UTC and the tzinfo is dropped. A naive value is assumed to be UTC already.
- On load, `tzinfo=timezone.utc` is attached.

**Helpers** (in `app/models.py`):
- `utcnow()` exists and returns aware UTC. Keep it.
- `ensure_utc(dt) -> datetime` is new, added by B-06a. A naive value is treated as UTC; an aware value is converted to UTC. Use it on datetimes that come from outside the ORM (TMS strings after parsing, raw query results).

**Rules:**
- No raw SQL on datetime columns.
- No database-side `now()`. Bind Python values instead.
- Compute differences (time to resolve, SLA) in Python, not SQL.
- IST conversion happens only through `app.agent.slots.to_ist` and `app.agent.slots.ist_today`.

**Why this convention:**
- **Today's behaviour, measured** (scratch script with SQLModel 0.0.22 in the shared venv): an aware datetime stored in a plain `datetime` field reloads **naive** on SQLite, and `datetime.now(timezone.utc) - reloaded` raises `TypeError: can't subtract offset-naive and offset-aware datetimes`. That is the F10 trap.
- **Postgres:** SQLModel's plain field is `TIMESTAMP WITHOUT TIME ZONE`. psycopg sends an aware value as `timestamptz`, and Postgres casts it using the *session* TimeZone. Whether that shifts the value depends on Neon's setting.
- **Why not aware (`timezone=True`) columns:** they don't fix SQLite, which still reloads naive.
- **What the decorator gives:**
  - identical behaviour on both engines;
  - no dependence on the session TimeZone;
  - the column DDL is unchanged: the same script shows `at TIMESTAMP WITHOUT TIME ZONE` under the Postgres dialect;
  - values reload aware (`2026-12-21 14:00 +05:30` reloads as `08:30+00:00`), they compare with `now(UTC)` without errors, and `WHERE at < <aware now>` binds correctly.

**What PLAN v2 said:** "stored naive UTC; compared only through a helper". The storage format is the same. The one change is that a reloaded value is already aware, so comparisons need no helper. B-06a AC4 and B-10 AC6 still apply as written: their tests store an aware value, reload it, and compare.

### C3.2 Conversation
| Field | Values | Written by |
|---|---|---|
| `id` | `str(uuid.uuid4())` | orchestrator `start_conversation` |
| `shipment_id`, `awb`, `brand`, `reason_code` | copied from the `Shipment` | orchestrator start |
| `channel` | `eval` (hooks), `web` (poller auto-start, demo and customer chat) | orchestrator start, from its argument |
| `state` | see the next table | orchestrator, `tick` |
| `language` | `en`, `hi`, `hinglish`, `ta` (`app.agent.lang.LANGUAGES`): the language of the agent's current replies | orchestrator |
| `context_json` | JSON object, **owned by the orchestrator** and opaque to everyone else (C3.6) | orchestrator |
| `outcome` | `null`, `reattempt`, `address_update`, `prepaid`, `rto`, `opt_out`, `closed` (abuse), `handoff`, `no_reply` | orchestrator, `tick`, retry job (C3.6) |
| `outcome_json` | C3.6 | same |
| `agent_paused`, `taken_over_by` | bool; ops user label | **console only** (B-10) |
| `reminder_sent_at` | aware UTC or null | `tick` (C-07) |
| `tms_api_key` | organiser key (eval) or null | orchestrator start, from its argument; read only by `client_for_conversation` and the retry job (C2.4) |
| `created_at`, `first_contact_at`, `last_customer_at`, `last_agent_at`, `resolved_at` | aware UTC (C3.1) | default; orchestrator, `tick`, retry job (`resolved_at`) |

`state` values:

| State | Meaning | Is a bare "yes" acted on? | Answers messages? |
|---|---|---|---|
| `OPENED` | greeting sent; no customer turn yet | no | yes |
| `COLLECTING` | gathering slot, address or payment choice; step details live in `context_json` | no | yes |
| `AWAITING_CONFIRMATION` | confirm-back sent; `context_json` holds the pending action and payload, and the not-ordered "ask once" uses it too | **only here** | yes |
| `RESOLVED` | a write-back is `ok`; `outcome` is set. **Also** (lead decision, v1.2): a start where the booking exists only in the TMS (`tms_shipment` shows a re-attempt for the current NDR and no local op) sets `RESOLVED`, `outcome=reattempt`, `outcome_json` with `op_id: null`, `source: "tms"` | no | yes (a slot change gets an honest handoff reply, C4.5) |
| `HANDOFF` | needs a human: a failed, unconfirmed or blocked write, no reply, unclear, a guard block | **no**: no write at all; only the retry job resumes ops (C1.3 rule 14) | yes (holding reply; STOP and abuse as everywhere) |
| `CLOSED` | **terminal**: STOP (`outcome=opt_out`) or abuse (`outcome=closed`) | no | **no**: stored, `[]`. Exception: a STOP after an abuse close (C1.3 rule 11) |

Finer sub-steps go in `context_json`, not in new `state` values. A new state needs a C5 change: the console filters on this list.

`outcome` is the conversation's result as the TMS sees it:
- An action outcome is set only after an `ok` write.
- `handoff` or `no_reply` means a human was asked to act with no `ok` write.
- A later `ok` write, for example a resumed op, replaces `handoff`/`no_reply`.
- A handoff after an `ok` write (a slot change after booking) leaves the action outcome as it is and only sets `state=HANDOFF`.
- A STOP after an abuse close changes `outcome` from `closed` (or from a kept action outcome) to `opt_out`.
- **Abuse after a booking** (lead decision, v1.2) keeps the action outcome, because `outcome` is what the TMS shows; it only sets `state=CLOSED`. `outcome=closed` is used only when no action outcome exists.
- `resolved_at` is set when `outcome` first becomes an action outcome, `opt_out` or `closed`.

### C3.3 Message
- `role`:
  - `customer`: inbound;
  - `agent`: generated by the orchestrator or `tick`;
  - `ops`: typed by a human in the console (B-10);
  - `system`: internal note, never shown to the customer and never returned by the hooks.
- `language`: one of `LANGUAGES`, or null when undetermined.
- `text`: what the customer saw or sent. Hook input is truncated to 4,000 characters (C4.4).
- Messages created by `tick`, and `ops` messages on `eval` conversations, are stored, but **cannot be pushed through the hooks**. Later hook responses don't include them (C4.7).

### C3.4 Write-back: actions, op status, result status
**Actions and payloads.** The payload is the *intent*: it is normalised (B-03 `normalize_payload`) and hashed into the Idempotency-Key: `ndr-` + sha256 of `tenant|awb|ndr_id|action|canonical payload`. A payload must therefore be deterministic for a given intent, and **must never contain free text other than the confirmed address fields** (`line1`, `landmark`, `city`, `pincode`).

| `action` | Payload | Notes |
|---|---|---|
| `reattempt` | `{"date": "YYYY-MM-DD" (IST calendar date), "slot": "morning"\|"afternoon"\|"evening"}` | B-03 reduces it to exactly `{date, slot}`; the adapter adds the TMS `note` |
| `address` | `{"line1", "landmark"?, "city", "pincode"}` | `city` is always sent; B-03 fills it from `Shipment.address_city` when missing. The pincode has been checked as serviceable beforehand (C-05b) |
| `prepaid` | `{}` | The TMS sends the payment link (TMS `payment-mode {"mode":"prepaid"}`) |
| `rto` | `{"reason": <constant code>}` | The code comes from a fixed set chosen by the orchestrator, e.g. `CUSTOMER_NOT_ORDERED`, `CUSTOMER_REFUSED`; never customer text |
| `opt_out` | `{}` | TMS `POST /v1/shipments/{awb}/opt-out {}` |

**`WritebackOp.status`** (stored):

| Status | Meaning | Final? |
|---|---|---|
| `pending` | Intent recorded, outcome unknown: in flight, or **the D10 deadline was hit** (C2.3) | No: the retry job resumes it under the same key |
| `succeeded` | The TMS returned 2xx, including a 200 with `idempotent-replay: true` (`WritebackResult.replayed`) | Yes |
| `verified` | No 2xx seen, but a read shows the write landed: the read-back, or the re-attempt pre-check showing this exact booking | Yes |
| `rejected` | A definitive 4xx, and where B-03 F1a applies (any 409, or a 4xx after an uncertain attempt under this key) the read-back shows it did **not** land. Also set by B-03 on an existing op for this key when the TMS shows a *different* booking | Yes. A corrected payload is a new op with a new key |
| `failed` | Retries exhausted (not by the deadline), and the read-back shows it not landed or could not be done; or the re-attempt guard's pre-check read failed (fail closed). **It may have landed** | No: the retry job resumes it under the same key. After giving up it stays `failed` with `next_retry_at = null` |

Transitions:
- `pending` → any status.
- `failed` → `succeeded`, `verified`, `rejected` or `failed`.
- `succeeded`, `verified` and `rejected` are terminal.
- `execute` on an op that is already `succeeded`/`verified` makes no TMS call.

**`execute`** (B-04 signature):
```python
def execute(session, client, shipment, action, payload, *,
            conversation_id: str | None = None,
            deadline: Deadline | None = None) -> WritebackResult
```
- `conversation_id` and `deadline` are keyword-only. `deadline=None` means `Deadline(settings.write_deadline_s)`. The old `timeout=` parameter is gone; the lock wait is `deadline.remaining()` (C1.2 step 3).
- **Existing non-final op, same key (R-01 N1, lead decision):** `execute` re-sends it under the same Idempotency-Key, inside the deadline, and that counts as **one execution** (`executions += 1`, however many HTTP attempts). A write that landed is replayed (200 + `idempotent-replay: true` → `succeeded`, `replayed`) or verified, never booked twice. Only the retry job does this in practice: the orchestrator never re-confirms within a conversation (C1.3 rule 14).
- Exceptions near DB writes are logged by type name only (`type(e).__name__`): Postgres error DETAIL can echo row values, including the organiser key (R-02b).

**Result mapping** (B-03, as implemented; only 2xx is success):

| TMS answer to the write | Result |
|---|---|
| 2xx (incl. 200 + `idempotent-replay: true`) | `succeeded` (`replayed` set on a replay) |
| 5xx, 408, 429, network error, retries exhausted | read back: `verified` if landed, else `failed` |
| deadline ran out (C2.3) | read back: `verified` if landed, else `unconfirmed` |
| 3xx | `failed` (redirect is never success; read back) |
| 401, 403, 404, or a 4xx without a TMS error code | `failed` (config/auth), never `rejected`, no read-back |
| 409 | read back: `verified` if landed, else `failed` (blocking) |
| other 4xx after an uncertain attempt under this key (this call or an earlier one) | read back: `verified` if landed, else `rejected` |
| other 4xx | `rejected` |
| read-back fails or returns garbage | `failed` (`unconfirmed` if the deadline was involved), never "not landed" |

**`WritebackResult`** (returned by `outbox.execute`/`outbox.resume`) has the fields `status`, `op_id`, `response`, `error`, `replayed` (B-03) and `landed` (B-03): on `failed`/`unconfirmed`, `"unknown"` (the write may have landed) or `"no"` (never sent, or a definitive not-landed); `None` otherwise. `.ok` is `status in {"succeeded", "verified"}`. Statuses:
- `succeeded`, `verified`, `rejected`, `failed`: as in the op table.
- `duplicate_blocked`: `op_id` is the **blocking** local op's id (`reattempt_already_booked`), or, for `tms_has_reattempt`, the id of this key's own op if one existed, else `None`. The **event** carries the blocking op under the detail key `existing_op` (C3.5).
- `unconfirmed` (B-04): the deadline expired (C2.3), or the shipment lock was not acquired in time (C1.2 step 3). The op, if any, keeps its status (`pending` for a new intent; an op that was `failed` stays `failed`) and stays resumable.

The orchestrator's reply for each status is in C1.3 rule 6.

**Re-attempt guard** (B-03 F1b, F1c; as implemented). It applies only to `action == "reattempt"`, for the shipment's current NDR:
1. **Local:** another re-attempt op for the same `(shipment, ndr_id)` with a different key that is `pending`, `failed`, `succeeded` or `verified`, or `rejected` with `attempts > 1`. Result: `duplicate_blocked`, event reason `reattempt_already_booked`, no TMS call.
2. **TMS pre-check:** `get_shipment` → `adapter.existing_reattempt(shipment)`, which returns `{date, slot, count, source}` or `None`. The booking counts when there is a `REATTEMPT_SCHEDULED` after the latest `DELIVERY_FAILED`, or a `next_attempt` not older than that failure.
   - The booking equals this payload's `(date, slot)` → **`verified`, no write** (`response {"verified_from": "pre_check"}`).
   - A different booking → **`duplicate_blocked`**, event reason `tms_has_reattempt`, `existing_op: null`, `tms_booking {date, slot, count, source}`. An existing op for this key becomes `rejected`.
   - **The pre-check read fails → no write (fail closed).** The op is created or kept with status **`failed`**, the result is `failed`, and the op blocks any different slot meanwhile and is resumable.
3. A new NDR on the same AWB (a later `DELIVERY_FAILED`) may book its own re-attempt.

**Resuming (B-05).** `outbox.resume(session, client, op, *, now=None, deadline=None) -> WritebackResult` (new, added by B-05) is the only way an existing op is retried. Only the retry job calls it (C1.3 rule 14). It:
- uses **the op's own** `ndr_id`, `action`, stored payload and `idempotency_key`; it never recomputes them from `shipment.ndr_id`;
- takes the shipment lock and follows the C1.2 order.

For a `reattempt` op:
- If `app.agent.slots.check(date, slot, now)` is no longer `"ok"`, the op is **read back only and never re-written**: `verified` if it landed; otherwise a give-up with reason `slot_expired`.
- If `shipment.ndr_id != op.ndr_id` (a newer NDR arrived): the same read-back only, with reason `superseded_ndr` if it did not land.

**Giving up and scheduling** (B-05). `WritebackOp.next_retry_at` drives the retry job:
- `outbox` sets `next_retry_at = now + backoff` whenever an execution ends `failed` or `unconfirmed`, and clears it on any other result. **B-04 built this:** backoff = min(600, 30 × 2^(executions − 1)) seconds. A shipment-lock-timeout `unconfirmed` changes no op, so it never sets it (R-01 N2).
- The retry job selects these ops:
  - `failed` or `pending` with `next_retry_at <= now`;
  - `pending` with `next_retry_at` null and `updated_at` older than 2 × `WRITE_DEADLINE_S` (an op whose process died mid-write).

  Ops in flight are skipped this way.
- **Give-up** means: status `failed`, `next_retry_at = null`, and a `writeback_gave_up` event with `reason` `max_retries`, `eval_key_window`, `slot_expired` or `superseded_ndr`.

**WritebackOp fields:**
- `attempts`: **write HTTP attempts only**, excluding read-backs and the pre-check read (B-03; accepted by the lead).
- `executions: int = 0`: runs of `execute`/`resume` that dispatched a write (incremented once per run, with `attempts`, before the HTTP write; a run that stops at the guard or pre-check does not count). The retry cap counts these. Added by B-06a; incremented by B-04; used by B-05.
- `next_retry_at: datetime | None`: as above. New, added by B-06a; used by B-05.

### C3.5 TimelineEvent types
`detail_json` is a JSON object. Consumers ignore unknown keys. **It never contains** an API key, a phone number or a customer name. An address appears only inside `payload` of address `confirm_back`/`writeback_*` events; the console masks it (C6).

| `type` | Written by | Required `detail` keys |
|---|---|---|
| `ndr_received` | ingest (exists) | `ndr_id`, `reason_code`, `courier_remark`, `attempt_no`, `source` (`poll`, `webhook`, `eval`, `demo`) |
| `conversation_started` | orchestrator start | `channel`, `language`, `opted_out` (bool) |
| `intent` | orchestrator | `intent`, `language`, `source` (`rules`/`llm`), `message_id` |
| `slot_checked` | orchestrator | `date`, `slot`, `result` (`app.agent.slots.check` value: `ok`, `past`, `too_far`, `sunday`, `bad_slot`, `slot_passed`), `alternative` (`{date, slot}` or null) |
| `pincode_checked` | orchestrator | `valid`, `serviceable` (bool or null), `error` (TMS error code or null); no pincode value |
| `confirm_back` | orchestrator | `action`, `payload`, `message_id` |
| `writeback_requested` | outbox | `action`, `payload`, `idempotency_key` |
| `writeback_succeeded`, `writeback_verified`, `writeback_rejected`, `writeback_failed` | outbox | `action`, `payload`, `idempotency_key`, `attempts`, `error`; optional `replayed: true` on `writeback_succeeded`, `summary_mismatch: true` on a 2xx whose summary lacks the write; `landed` (`unknown`/`no`) on `writeback_failed` (B-03) |
| `writeback_unconfirmed` | outbox (B-04) | the keys above + `deadline_s`, `reason` (`deadline`, `shipment_lock_timeout`), `op_id` (int or null); `landed` on `reason: deadline` |
| `writeback_blocked` | outbox | `action`, `payload`, `reason`, `existing_op` (op id or null). For `reattempt_already_booked`, also `existing_status`. For `tms_has_reattempt` (B-03), `existing_op` is null and `tms_booking {date, slot, count, source}` is added |
| `writeback_gave_up` | retry job (new, added by B-05) | `action`, `idempotency_key`, `op_id`, `executions`, `reason` (`max_retries`, `eval_key_window`, `slot_expired`, `superseded_ndr`) |
| `handoff` | orchestrator, `tick` | `reason`: `write_rejected`, `write_failed`, `write_unconfirmed`, `duplicate_blocked`, `slot_change_after_booking`, `tms_unavailable`, `no_reply`, `unclear`, `guard_blocked`, `other` |
| `reminder` | `tick` (C-07) | `message_id` |
| `opt_out` | orchestrator | `source` (`customer`, `tms`), `op_id` (int or null) |
| `conversation_closed` | orchestrator | `reason` (`opt_out`, `abuse`) |
| `guard_blocked` | orchestrator (B-10 for ops text) | `reasons` (`PromiseVerdict.reasons`) |
| `tms_read_failed` | eval start route (B-04), orchestrator | `call` (`get_ndr`, `get_shipment`, `pincode`), `status` (int or null), `code` (TMS error code or null), `deadline_exceeded` (bool) |
| `takeover`, `hand_back` | console (B-10) | `by` |

Messages are not mirrored as events: the console merges `Message` rows with events by `created_at`. A new type, or a new required key, goes through C5.

### C3.6 `context_json` and `outcome_json`
- **`context_json`** belongs to the orchestrator alone: C-05a/b, C-07, C-08, C-09.
  - Nobody else writes it. The console and API don't parse it; the decision trace comes from events.
  - It never holds the API key or a phone number. It may hold the pending payload.
- **`outcome_json`:**
  - `{"action": <C3.4 action>, "op_id": int, "payload": {...}}` when `outcome` is an action outcome;
  - `{"action": "reattempt", "op_id": null, "payload": {"date", "slot"}, "source": "tms"}` when the booking was found only in the TMS at start (C3.2, v1.2);
  - `{"op_id": int | null}` for `opt_out`;
  - `{}` otherwise.

  It is written by the orchestrator. When the retry job (B-05) resumes an op that belongs to a conversation and gets an `ok` result, it sets `outcome`, `outcome_json` and `resolved_at` if `outcome` is null, `handoff` or `no_reply`. It does this under the C1.2 retry-job rule and sends no message.

### C3.7 OptOut (keyed by (tenant, AWB); new shape, added by B-06a)
```python
class OptOut(SQLModel, table=True):
    tenant: str = Field(primary_key=True)          # key fingerprint (C2.1)
    awb: str = Field(primary_key=True)
    phone_hmac: Optional[str] = Field(default=None, index=True)  # attribute only, never a key
    source: str = "customer"                        # customer | tms
    conversation_id: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow, sa_type=UTCDateTime)
```
- **Replaces** today's `OptOut(phone_hash PK, awb, created_at)` (`models.py:100-103`). No column holds a plaintext phone.
- **Opted out(tenant, AWB) ⇔ the row exists.** This matches the TMS's per-shipment opt-out (`POST /v1/shipments/{awb}/opt-out`). It is never looked up by phone. **Lead decision:** sandbox NDRs share one phone (FINDINGS #11), so a STOP scoped to the phone would silence later test conversations on other AWBs.
- `phone_hmac = app.safety.pii.phone_hmac(tenant, shipment.customer_phone, settings.phone_hmac_secret)`. The function exists (C-02): HMAC-SHA256 hex over (tenant, normalised phone). It raises `ValueError` on an empty secret, so the caller stores `None` when the secret is unset. The setting `PHONE_HMAC_SECRET` (`Settings.phone_hmac_secret: str = ""`) is new, added by B-06a.
  - The HMAC is for ops visibility only: a console hint that "this number opted out on another AWB". It never suppresses messages.
- **Created by** the orchestrator on STOP (C1.3 rule 11) and at start when the TMS shows `opted_out: true` (rule 12).
- **Checked by:**
  - the orchestrator before every outbound message (except the one STOP acknowledgement) and at start;
  - B-16 before auto-start;
  - C-07 before a reminder;
  - B-10 before an ops send (409).

### C3.8 Shipment row and real TMS shapes (FINDINGS)
**Our `Shipment` row:**
- Fields are as in `models.py`, filled by `upsert_ndr`, which exists.
- `tms_status` is the TMS shipment `status` as last known:
  - `NDR` on a new NDR (ingest);
  - `REATTEMPT_SCHEDULED` after an `ok` re-attempt;
  - `RTO_CONFIRMED` after an `ok` RTO.
- Address and opt-out writes leave `tms_status` unchanged, as does prepaid, which instead sets `payment_mode = "PREPAID_PENDING"` (B-03). This matches the real TMS.
- Other statuses are passed through verbatim.

**TMS NDR item** (feed `GET /v1/ndr?status=open&page=&per_page=50`, `GET /v1/ndr?awb=`, and `POST /v1/sandbox/ndr` → 201):

`{ndr_id, awb, brand, reason_code, courier_remark, attempt_no:int, attempted_at:"…Z", payment_mode, cod_amount:int, customer{name, phone, preferred_language: en|hi|hinglish|ta|null}, address{line1, city, pincode:str}, items[{sku, name, qty}]}`

- Items returned by `?awb=` also carry `status: "open"|"closed"`. Paged items don't.
- `?awb=` ignores `status`.
- The list wrapper is `{data:[...], page, per_page, total, next_page:int|null}`.
- Fresh NDRs are appended to the last page.
- **Decide the flow from `reason_code`, never from `courier_remark`.**

**TMS shipment** (`GET /v1/shipments/{awb}`):

`{awb, brand, status, payment_mode, cod_amount, address{line1, city, pincode, landmark?}, next_attempt: {date, slot}|null, opted_out: bool, payment_link?, timeline:[{at, event, detail}]}`

- Statuses seen: `NDR`, `REATTEMPT_SCHEDULED`, `RTO_CONFIRMED`.
- Timeline events:

  | Event | `detail` |
  |---|---|
  | `DELIVERY_FAILED` | the reason code |
  | `REATTEMPT_SCHEDULED` | `"<date> <slot>: <note>"` |
  | `ADDRESS_UPDATED` | |
  | `PAYMENT_LINK_SENT` | the link |
  | `RTO_CONFIRMED` | the reason |
  | `CUSTOMER_OPTED_OUT` | |

- There is no `ndr` object.
- After prepaid, `payment_mode` is `PREPAID_PENDING`.

**Other TMS shapes:**
- **Write responses:** 200 with `{awb, status, next_attempt, address, payment_mode, payment_link, opted_out}`. A same-key replay returns 200 with the header `idempotent-replay: true`. **The TMS accepts a second, different re-attempt** and overwrites `next_attempt`. **Double booking** means more than one `REATTEMPT_SCHEDULED` after the latest `DELIVERY_FAILED`.
- **Pincode:** `{pincode, valid, serviceable}`.
- **Errors:** always `{"error": {"code", "message"}}`, e.g. `UNAUTHORIZED` (401), `NOT_FOUND` (404), `INTERNAL` (500). 409, 422 and 429 have not been observed live.

### C3.9 Settings (env names; `Settings` attributes are the lowercase forms)
- **Exist:** `DATABASE_URL`, `TMS_BASE_URL`, `TMS_API_KEY`, `TMS_RATE_LIMIT_PER_MIN` (30), `TMS_MAX_RETRIES`, `TMS_TIMEOUT_S`, `POLL_INTERVAL_S`, `ENABLE_EVAL_HOOKS` (false), `REMINDER_AFTER_MIN`, `TIMEZONE`, `OPS_CONTACT`, `LLM_PROVIDER`, `LLM_MODEL`, `GEMINI_API_KEY`, `CORS_ORIGINS`.
  - `OPS_CONTACT` exists in `config.py`; B-06a changes its default to `"Dellivery support"` (no phone number). It is the customer-facing support contact used by the abuse-close template. B-06a documents it as a host env var in `docs/DEPLOY.md`.
- **New, added by B-06a:** `POLL_ENABLED` (false), `WEBHOOK_SECRET` (""), `PHONE_HMAC_SECRET` ("").
- **New, added by B-04:**

  | Setting | Default | Covers |
  |---|---|---|
  | `WRITE_DEADLINE_S` | 25 | one `execute` |
  | `TMS_WRITE_ATTEMPT_TIMEOUT_S` | 5 | one write attempt |
  | `READBACK_RESERVE_S` | 5 | time kept for the read-back |
  | `TMS_READ_DEADLINE_S` | 8 | all reads of one message turn, or one read call by default |
  | `START_DEADLINE_S` | 20 | the start route's reads |

- **New, added by B-05:** `EVAL_KEY_RETRY_WINDOW_MIN` (60), `WRITEBACK_RETRY_MAX` (5).

### C3.10 Requesting a model change
1. The requesting agent lists the change under "Requests" in its report: the table, the field, its type and default, who writes and who reads it, and why.
2. The lead routes it to backend-engineer, who changes `models.py` in the next task in the `models.py` sequence (PLAN §4), with a test, and updates this section.
3. Changes are additive where possible.
4. `create_all` never alters an existing table, so **any** model change needs the DB-reset step of `docs/DEPLOY.md` (B-06a) on the next deploy. Tests always use a fresh temp DB.
5. Other agents never edit `models.py`.

### C3.11 App, health and schema check (B-06a, extended by B-04; exist)
- `app.main.create_app(cfg: Settings | None = None) -> FastAPI` builds the app; `app.main.app = create_app()` is what uvicorn serves. Tests build their own app with a `Settings` object.
- `app.state.settings`: the `Settings` the app was built with. The eval flag gate reads `request.app.state.settings.enable_eval_hooks` per request.
- `app.state.scheduler`: the APScheduler `BackgroundScheduler`; jobs are registered at startup (`poll` only when `POLL_ENABLED` and `TMS_API_KEY`), and it starts only if it has jobs.
- `GET /health` → `{"ok": true, "eval_hooks": bool, "llm": str, "poll": bool, "orchestrator": "real" | "stand-in"}`. `"poll"` is true only when polling is active; `"orchestrator"` is B-04's (C1).
- Startup: `init_db()`, the PII log filter, `app.db.verify_schema()`, then the orchestrator check (C1). `app.db.missing_schema(bind=None) -> list[str]` returns the `table` or `table.column` names the models define but the database lacks (names only, never values); `verify_schema` logs each and raises `app.db.SchemaMismatch` (a `RuntimeError`), so a model change deployed without the DB reset fails startup and the host keeps the previous deploy (`docs/DEPLOY.md` section 6).
- The eval router is always mounted; its dependency answers 404 unless the flag is on (C4.2 option b). The webhook router is mounted only with `WEBHOOK_SECRET`.

---

## C4 Eval hooks HTTP

### C4.1 The contract (verbatim from HANDOFF §2; never changed or reinterpreted)
> POST /api/eval/conversations with {"awb", "tms_api_key"} starts the conversation for that shipment's NDR, reading it from the TMS sandbox with that key, and returns {"conversation_id", "messages": [{"text"}]}.
> POST /api/eval/conversations/{id}/messages with {"text"} delivers one customer message and returns the agent's replies {"messages": [{"text"}]} once it has finished acting on it (including any TMS write-back).

"Keep them exactly; enable them with an env flag on your deployment." Everything below resolves details the text leaves open, conservatively (HANDOFF §2). Implemented in `app/api/eval.py` (B-04), with option (b) of C4.2: a router-level dependency checks the flag, and the handlers take only `Request` and parse the body themselves.

### C4.2 Common rules
- **Flag:** with `ENABLE_EVAL_HOOKS` false, both routes return **404** `{"detail":"Not Found"}` **for any body, including a malformed one**. B-04 does one of the following:
  - (a) mounts the eval router only when the flag is on at startup; or
  - (b) adds a router-level dependency that checks the flag and raises 404 **before the body is read or validated**. The handlers then read and validate the body themselves (next rule), so no body validation can run first.
- **Success body:** a JSON object with **exactly** the contract keys. Each element of `messages` is exactly `{"text": <non-empty string>}`. No other keys, at any level. `Content-Type: application/json`, UTF-8.
- **Malformed request:** returns **422** `{"detail":"invalid_request"}`. Malformed means: the body is not a JSON object, a required key is missing, or a value has the wrong type or is empty. **The input is never echoed**: FastAPI's default 422 body includes `input` and would leak the key.
  - The override is **scoped to the eval routes only**, for example by parsing the body in the handler, or with a custom `APIRoute` class on the eval router. The global `RequestValidationError` handler and other routers' 422 bodies stay unchanged.
  - Extra keys in the body are ignored.
- **Unexpected exception:**
  - The eval routes catch it (they don't re-raise it to Starlette's error middleware, which would log the traceback) and return **500** `{"detail":"internal_error"}`.
  - Uncommitted work is rolled back; committed outbox ops stay resumable.
  - Only `type(e).__name__`, the route and the conversation id are logged, never `str(e)`.
  - Scheduler jobs (poll, retry, tick; B-06a, B-05, B-08) follow the same logging rule.
  - `hide_parameters=True` on the engine (C2.4) is the second line of defence.
- **Logging:** the log records the route, status, latency, tenant fingerprint, conversation id and the exception type. Never the body, the key, the text or PII.
- **Responses never contain** `tms_api_key`, a fingerprint, a phone number or the shipment address beyond what an agent reply deliberately confirms back (e.g. the new pincode).

### C4.3 Start: `POST /api/eval/conversations`
Request: `{"awb": str, "tms_api_key": str}`.
- `awb` must match `^[A-Za-z0-9_-]{1,64}$` after stripping whitespace, because it goes into a TMS path.
- `tms_api_key`: 1–256 characters, no whitespace or control characters, because it goes into a header.
- Anything else returns 422.

Flow, inside one `Deadline(START_DEADLINE_S = 20)` (C2.3):
1. `client = get_client(key)`; tenant = `key_fingerprint(key)`.
2. `ndr = client.get_ndr(awb, deadline=start_deadline)`. It may use the whole 20 s, including limiter waits and retries.
3. `tms_shipment = client.get_shipment(awb, deadline=start_deadline)`, on whatever time remains. This read is best effort: if it fails or no time remains, the start continues with `tms_shipment=None` and a `tms_read_failed` event is added.
4. In one `session_scope()`:
   - `upsert_ndr(s, tenant, ndr, source="eval")`, which is idempotent;
   - if `tms_shipment` is present, copy its `status` into `Shipment.tms_status`;
   - `start_conversation(s, shipment, channel="eval", tms_api_key=key, tms_shipment=tms_shipment)`.
5. Respond **200** `{"conversation_id": "<uuid4>", "messages": [{"text": ...}, ...]}`.

A start uses 2 TMS requests plus any retries, and makes no writes.

| Case | Status | Body |
|---|---|---|
| Success | 200 | `{"conversation_id", "messages"}` |
| Flag off | 404 | `{"detail":"Not Found"}` |
| Malformed body | 422 | `{"detail":"invalid_request"}` |
| The TMS has no NDR for this AWB under this key (`get_ndr` → 404) | 404 | `{"detail":"ndr_not_found"}` |
| The TMS rejects the key (401/403 on `get_ndr`) | 400 | `{"detail":"tms_key_rejected"}` |
| TMS unavailable on `get_ndr` (5xx, 429, network or an unparseable body, until the 20 s start deadline runs out or the client's retries are exhausted, whichever is first) | 503 | `{"detail":"tms_unavailable"}`, header `Retry-After: 5`. Nothing is persisted, so retrying the start is safe |
| Any other TMS 4xx on `get_ndr` | 502 | `{"detail":"tms_error"}` |

- **Closed NDR** (`?awb=` item `status: "closed"`): still started. The greeting reflects the booked state (C1.3 rule 12).
- **Repeat start for the same AWB** (same key): returns 200 with a **new** `conversation_id` (uuid4) and a fresh greeting.
  - The `Shipment` row is shared, because `upsert_ndr` ignores the same `ndr_id`.
  - Earlier conversations stay as they are and still answer.
  - Writes from any of them are serialised by the shipment lock. They are deduplicated by the Idempotency-Key, which identifies the intent, not the conversation, and protected by the re-attempt guard. **A second, different re-attempt for the same NDR is never booked**: it returns `duplicate_blocked`, which becomes an honest reply and a handoff.
- **AWB already opted out** for this tenant (an `OptOut` row for (tenant, AWB), or TMS `opted_out: true`): returns 200 `{"conversation_id": "<uuid4>", "messages": []}`. The conversation is created in `CLOSED`, outcome `opt_out`, and every later message returns `{"messages": []}`. Another AWB with the same phone is greeted normally (C3.7).

### C4.4 Message: `POST /api/eval/conversations/{id}/messages`
Request: `{"text": str}`.
- Any string is accepted, including an empty or whitespace-only one, which the orchestrator treats as unclear.
- Text beyond 4,000 characters is truncated before processing.
- A missing or non-string `text` returns 422.

Flow:
1. Validate the id as a uuid. Return 404 `{"detail":"conversation_not_found"}` if the id is unknown, is not a uuid, or belongs to a conversation whose `channel` is not `eval`. The hooks never drive console or web conversations. The id is checked before the body, so an unknown id with a malformed body is 404 (B-04).
2. Acquire `conversation_lock(id)`.
3. Open a `session_scope()`, load the conversation **in that session**, take `client_for_conversation(conv)`, call `handle_customer_message(...)`, commit.
4. Release the lock.
5. Respond **200** `{"messages": [{"text": ...}, ...]}`. The list may be empty.

| Case | Status | Body |
|---|---|---|
| Success, including terminal, paused and opted-out conversations | 200 | `{"messages": [...]}` |
| Flag off | 404 | `{"detail":"Not Found"}` |
| Unknown or non-eval id | 404 | `{"detail":"conversation_not_found"}` |
| Malformed body | 422 | `{"detail":"invalid_request"}` |

TMS problems during a message **never** change the status code. They become honest replies (C1.3 rule 6, C4.6).

**Concurrency:**
- Messages to one conversation are processed one at a time, in the order they acquire the per-conversation lock.
- A second message waits for the first, so its latency includes the wait.
- Conversations on the same shipment serialise only on writes, through the shipment lock inside `outbox.execute`. That wait counts against the write deadline.

### C4.5 Close semantics

| Conversation | Customer message | Response |
|---|---|---|
| Opted out for (tenant, AWB), including `CLOSED` with outcome `opt_out` | anything | stored, `{"messages": []}`, no TMS calls |
| `CLOSED` after abuse | STOP, alone or with abuse | **STOP wins:** opt-out write, `OptOut` row, **one acknowledgement**, `outcome=opt_out`; then `[]` forever |
| `CLOSED` after abuse | anything else | stored, `{"messages": []}`, no TMS calls |
| `agent_paused` (ops takeover) | anything | stored, `{"messages": []}`; a STOP still runs the opt-out write and creates the row, with no acknowledgement |
| `RESOLVED` | a **different slot after a booking** | an honest handoff reply (the `slot_change_handoff` template; v1.2 no longer promises the booked date in the reply, a `{when}` field comes in a later templates task). No write: the guard would return `duplicate_blocked` anyway. `state=HANDOFF`, event `handoff` with `slot_change_after_booking`. **Never `[]`** |
| `RESOLVED` | thanks, ok, a question | a short reply |
| `HANDOFF` | anything except STOP or abuse | a holding reply; **no write**, even for a repeated confirmation (only the retry job resumes ops) |
| Any non-terminal state | STOP, alone or with abuse | one acknowledgement, opt-out op, `CLOSED`, `outcome=opt_out`; then `[]` forever |
| Any non-terminal state | abuse without STOP | one polite close with `OPS_CONTACT`, **no delivery-outcome write**, `CLOSED`, `outcome=closed` if no action outcome exists, otherwise the action outcome is kept (lead decision, v1.2; C3.2); then `[]` (a later STOP is still honoured, row 2) |

Only STOP and abuse close a conversation.

### C4.6 Write-back finished before the reply: D10
D10, verbatim from `docs/PLAN.md` §5 (user decision, 21 Dec; HANDOFF "Decisions taken 21 Dec"):
> The reply never goes out before the write-back is finished or verified. Each write (attempt, retries, read-back) runs inside a hard deadline of ~25 s; pre-write reads are trimmed first. If still unconfirmed at the deadline, the reply says honestly "not confirmed yet, ops will follow up", the conversation is handed off, and the op stays resumable under the same key

What it means in practice:

**Deadline** (C2.3): `WRITE_DEADLINE_S = 25` covers **everything** in one `outbox.execute`:
- the shipment-lock wait;
- every rate-limiter wait;
- the re-attempt guard's pre-check read;
- the write attempts (5 s each at most) and the backoff and Retry-After waits;
- the read-back, for which 5 s are reserved.

Every per-attempt HTTP timeout is capped at the time left. **No TMS request started by a turn is still in flight when its response is sent.**

**Pre-write reads trimmed.** All reads of a message turn share one 8 s deadline, and a turn that writes makes no other TMS read (C1.3 rule 5).

**Bounds.** Each bound counts from when the route starts processing and includes limiter waits, shipment-lock waits, TMS retries and local work (about 1 s of headroom):

| Request | Bound |
|---|---|
| start | ≤ `START_DEADLINE_S` (20 s) + ~1 s ≈ **21 s** |
| a message that writes | ≤ `WRITE_DEADLINE_S` (25 s) + ~1 s ≈ **26 s** |
| any other message | ≤ `TMS_READ_DEADLINE_S` (8 s) + ~1 s ≈ **9 s** |

- **Not included:**
  - **waiting for the per-conversation lock**, which only happens when the organisers send concurrent messages to one conversation: each queued message adds the bound of the one ahead of it;
  - **SQLite busy waits**: milliseconds normally, capped at 30 s by the `timeout=30` safety net (C1.3 rule 8).
- The typical figure is under 1 s. The measured p95 and maximum are reported by B-04 AC11, I-01 and B-07 (B-07 targets p95 ≤ 10 s and max < 30 s).

**Results.**
- **Finished:** the reply is sent only after `execute` returns.
  - On `succeeded`/`verified`, the success template is sent.
  - On `rejected`, `failed` or `duplicate_blocked`, the honest template plus a handoff (C1.3 rule 6).
- **Unconfirmed at the deadline**, after the mandatory read-back (C2.3), or a shipment-lock timeout:
  - the result is `unconfirmed`; the op, if any, stays `pending`;
  - a `writeback_unconfirmed` event is added;
  - the reply is the template "not confirmed yet, ops will follow up" (a C-04 key);
  - `state=HANDOFF`, with a `handoff` event `write_unconfirmed`;
  - the response is still **200** with the contract keys.
- **Resumable under the same key.** Only the retry job (B-05, within the D9 cap) resumes the op, through `outbox.resume`. It uses the op's stored Idempotency-Key and `ndr_id` (C3.4), so a write that did land is replayed (200 + `idempotent-replay: true`) or verified, never booked twice.
  - A lock-timeout `unconfirmed` without an op row has nothing to resume. Its handoff tells ops that nothing reached the TMS (`writeback_unconfirmed.reason = shipment_lock_timeout`).
- **Never a new key.** While that op is `pending`, a *different* re-attempt for the NDR returns `duplicate_blocked` (C3.4).

### C4.7 Messages the hooks cannot push
- Reminders and the no-reply handoff note created by `tick` (C-07), and ops messages typed in the console, are stored as `Message` rows and are visible in the console.
- There is no push channel to the organisers' client, so they are **never** delivered through the hooks.
- A later message response contains only the replies to *that* message.

---

## C5 Change process

1. **Owner.** Only backend-engineer edits this file. Other agents propose changes under "Requests" in their report. Each proposal names the section, the old text, the new text, the reason and the consumers affected. The lead routes it and sequences the edit (PLAN §4: B-01 → B-09 → B-13; anything else is sequenced by the lead).
2. **Never changed:** the C4.1 quote, and the C4.2 rule of exactly these keys with 404 when the flag is off or the id is unknown.
3. **Additive changes** (a new event type, a new optional detail key, a new setting, a new outcome value): edit the section, add a change-log line and tell the consumers. No gate re-check is needed.
4. **Breaking changes** (renaming or removing a name, changing a signature, a status code, a state or a lock rule): the change is flagged at the top of the affected section ("Changed in vN: …"). Every consumer task in PLAN is notified through the lead. The gate that approved the section (R-01 for C1–C5) re-checks it before anyone builds on it.
5. **"New, added by X" names** are binding on X. If X needs a different name or signature, its report says so, and this file is updated in the same merge as X's code.
6. **Model changes** follow C3.10.
7. Every change adds a line to the change log: version, date, task, sections, and whether it is additive or breaking.

### Index of new names (for R-01)
| Name | Kind | Added by |
|---|---|---|
| `app.agent.orchestrator.start_conversation`, `handle_customer_message`, `tick` | functions | C-05a (`tick` body C-07); stand-in B-04 (`app.api.eval.STAND_IN`, seam `_orchestrator`, `resolve_orchestrator`, `orchestrator_kind`), deleted by B-05 |
| `app.locks.conversation_lock`, `shipment_lock` (both with `timeout`), `LockBusy` | locks | B-04 (built; `outbox.shipment_lock` is gone) |
| `app.tms.client.get_client`, `client_for_conversation`, `set_client_builder`, `Deadline`; `RateLimiter.acquire(timeout=)`; `TmsError.deadline_exceeded`; `deadline=` on reads, `write` and `outbox.execute`; the httpx `Timeout` split | client | B-04 |
| `WritebackResult` status `unconfirmed`; event `writeback_unconfirmed`; the C1.2 execute order (shipment lock, `populate_existing`) | outbox | B-04 |
| `app/api/eval.py` routes (C4) with the scoped 422 rule and the flag gate; `/health` `"orchestrator"` key | API | B-04 |
| mock `HANG_WRITE_RATE`, `HANG_S`, `HANG_RELEASE` ("commit then hang"), `FORCE_429_RETRY_AFTER` | mock | B-04 |
| settings `WRITE_DEADLINE_S`, `TMS_WRITE_ATTEMPT_TIMEOUT_S`, `READBACK_RESERVE_S`, `TMS_READ_DEADLINE_S`, `START_DEADLINE_S` | config | B-04 |
| `UTCDateTime`, `ensure_utc`; `OptOut` (tenant, AWB) shape; `WritebackOp.executions`, `next_retry_at`; settings `POLL_ENABLED`, `WEBHOOK_SECRET`, `PHONE_HMAC_SECRET` | models, config | B-06a |
| `db.py`: engine `hide_parameters=True`, SQLite `connect_args` `timeout=30` | db | B-06a |
| `outbox.resume`; the `next_retry_at` scheduling and give-up rules; settings `EVAL_KEY_RETRY_WINDOW_MIN`, `WRITEBACK_RETRY_MAX`; event `writeback_gave_up` | outbox, config, retry job | B-05 |
| Event types `conversation_started`, `intent`, `slot_checked`, `pincode_checked`, `confirm_back`, `handoff`, `opt_out`, `conversation_closed`, `guard_blocked` | events | C-05a/b |
| Event type `reminder` | event | C-07 |
| Event type `tms_read_failed` | event | B-04, C-05a |
| Event types `takeover`, `hand_back` | events | B-10 |

Names B-03 added (merged `16096bc`), relied on here (see also C2.6):
- **Client:** `TmsResponse` (`.replayed`); `TmsError.code`, `tms_message`, `attempts`, `uncertain`; `get_ndr_page`; `iter_ndr_pages(..., status=)`; `get_pincode`; `create_sandbox_ndr`.
- **Outbox:** `WritebackResult.replayed`, `WritebackResult.landed`; `writeback_blocked` reason `tms_has_reattempt` with `tms_booking`; `adapter.existing_reattempt` returning `{date, slot, count, source}`; `adapter.ShapeError`, `check_shipment`, `is_write_summary`, `WRITE_SUMMARY_KEYS`.
- **Mock:** `POST /v1/sandbox/ndr`, `FORCE_REPLAY_409` (error code `IDEMPOTENCY_CONFLICT`), `FAIL_READBACK`, `FAIL_NEXT_WRITES`, `GET|POST /v1/_debug/chaos`, `POST /v1/_debug/shipments/{awb}/delivery_failed`.

Existing names on `main` relied on here:
- **B-06a:** `create_app`, `app.state.settings`, `app.state.scheduler`, `/health` `"poll"`, `missing_schema`, `verify_schema`, `SchemaMismatch` (C3.11).
- **Backend:** `key_fingerprint`, `limiter_for`, `RateLimiter`, `TmsClient` (`get_ndr`, `get_shipment`, `pincode_serviceable`, `iter_ndr_pages`, `write`, the `sleep` parameter), `TmsError`, `outbox.execute`, `outbox.idempotency_key`, `WritebackResult`, `upsert_ndr`, `poll_once(on_new=)`, `add_event`, `session_scope`, `init_db`, `utcnow`, the models' fields, settings incl. `OPS_CONTACT`, and the mock's `RATE_LIMIT_PER_MIN`, `CHAOS_500_RATE`, `CHAOS_LOST_WRITE_RATE`, `/v1/sandbox/tenants`, `/v1/_debug/*`.
- **On `main` since `04961fc`:** C-02's `app.safety.pii.phone_hmac`, `mask_pii`, `install_log_filter` and `PiiLogFilter`; `app.safety.guard.check_promise` and `is_stop`. C-01's `app.agent.lang.LANGUAGES`, `UNDETERMINED`, `detect_language`; `app.agent.slots.check`, `format_date_slot`, `to_ist`, `ist_today`.

## Change log
- v1 (Mon 21 Dec 2026, B-01): C1–C5 first published, for gate R-01.
- v1.1 (Mon 21 Dec 2026, B-01 after R-01; changes required, text edits only). The approved sections (C3.1, C3.7, C3.9, C3.10, C4.1–C4.3 status codes, C5) are unchanged in substance; C3.9 gained settings (additive).
  - **F1:** limiter and shipment-lock waits now count against the write deadline (`acquire(timeout)`, `shipment_lock(timeout)` → `unconfirmed` with no op row and no TMS call); httpx `Timeout` split; bounds restated (C2.3, C1.2, C4.6).
  - **F2 (lead decision):** 5 s write attempts, a 5 s read-back reserve, and a mandatory read-back before `unconfirmed`. **For the planner: B-04 AC10 tightens. With every write in hang mode, the op must end `verified`, no longer "verified or pending/unconfirmed".**
  - **F3 (lead decision):** a 20 s start deadline (503 only after it expires), `get_shipment` best effort on the remainder, an 8 s read deadline per message turn (C2.3, C4.3).
  - **F4:** `hide_parameters=True`, the 500 handler doesn't re-raise, `type(e).__name__`-only logging (C2.4, C4.2).
  - **F5:** commit before every TMS call; SQLite `timeout=30` (C1.3 rule 8).
  - **F6:** execute order, `populate_existing`, conversation loaded inside the lock, retry-job conversation updates under `conversation_lock(timeout=0)` (C1.2).
  - **F7:** `outbox.resume(op)` uses the op's own `ndr_id`; expired slots and superseded NDRs are read back only (C3.4).
  - **F8:** precise guard wording aligned with B-03 (C3.4).
  - **F9:** stand-in fallback condition, `/health` key, deletion in the C-05a merge (C1).
  - **F10:**
    - (a) only the retry job resumes ops (C1.3 rule 14, C3.2, C4.5, C4.6);
    - (b) the STOP acknowledgement is exempt from the opted-out rule (rule 2);
    - (c) STOP wins over abuse (rule 11, C4.5);
    - (d) `duplicate_blocked` → `op_id` vs the event's `existing_op` (C3.4);
    - (e) payload wording (C3.4).
  - **F11:** wall clock in orchestrator mode, chaos rates explicitly 0, expected dates per case (C2.5).
  - **F13:** flag gate before body validation; 422 override scoped to the eval routes (C4.2).
  - **B-03 surface folded in:** `attempts` = write attempts only; `tms_booking`; `replayed`; client methods; `TmsError` fields; mock knobs.
- **v1.2 (Tue 22 Dec 2026, B-04; additive except where marked).** Pending gate R-04.
  - **Built by B-04** (markers updated): `app.locks` (C1.2), `get_client`/`client_for_conversation`/`set_client_builder`, `Deadline`, `RateLimiter.acquire(timeout=)`, `TmsError.deadline_exceeded`, `deadline=` on reads/`write`/`send` (C2.2, C2.3), the eval routes and `/health` `"orchestrator"` (C1, C4), settings `WRITE_DEADLINE_S`, `TMS_WRITE_ATTEMPT_TIMEOUT_S`, `READBACK_RESERVE_S`, `TMS_READ_DEADLINE_S`, `START_DEADLINE_S` (C3.9), mock knobs (C2.5).
  - **Breaking (signature):** `outbox.execute(session, client, shipment, action, payload, *, conversation_id=None, deadline=None)`; `conversation_id` is keyword-only and `timeout=` is removed; `outbox.shipment_lock` moved to `app.locks.shipment_lock` (a context manager). Consumers: C-05a (already uses the keyword form per C1.3 rule 3), B-05.
  - **R-01 N1 (lead decision):** `execute` on a non-final op re-sends under the same key as one execution (C1.2 step 5, C3.4); C1.3 rule 14 states that the orchestrator never re-confirms within a conversation. **R-01 N2:** a lock-timeout `unconfirmed` changes no op and leaves `next_retry_at` unset (C1.2 step 3).
  - **C2.3:** waits that would reach the deadline end the call at once; the limiter raises at once; a pre-check that runs out of time is `unconfirmed` (new table row).
  - **C3.4:** B-03's result mapping table (2xx-only success; 3xx, 401/403/404 and code-less 4xx → `failed`; 409 not visible on read-back → `failed`), `WritebackResult.landed`, `executions` counting, `next_retry_at` backoff built.
  - **C1 stand-in lifetime (lead decision, R-00b):** deleted by B-05, not in the C-05a merge; seam names added.
  - **C-05a clarifications (lead decisions):** TMS-only booking at start → `RESOLVED`, `outcome=reattempt`, `op_id: null`, `source: "tms"` (C3.2, C3.6); abuse after a booking keeps the action outcome and sets `CLOSED` (C3.2, C4.5); the RESOLVED slot-change reply is the `slot_change_handoff` template, with no date promised yet (C4.5); C1.3 rule 6 unchanged (`failed` → "not confirmed yet").
  - **Catch-up:** C2.6 (B-03 adapter surface: `ShapeError`, `check_shipment`, `is_write_summary`, `WRITE_SUMMARY_KEYS`), C3.11 (B-06a: `create_app`, `app.state`, `/health`, `missing_schema`, `verify_schema`, `SchemaMismatch`), mock `IDEMPOTENCY_CONFLICT`, event keys `landed` and `summary_mismatch` (C3.5).
