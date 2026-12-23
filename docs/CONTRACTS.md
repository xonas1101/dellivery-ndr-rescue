# Dellivery NDR Rescue: interface contracts

**v2.6.3 (C-11 follow-up, Wed 23 Dec 2026; additive)**: C3.2 and C3.5: a `prepaid_disabled` handoff is soft when no op exists and nobody has taken over; `handoff_resumed.reason` gains `prepaid_disabled`.

**v2.6.2 (R-08 backend fixes, Wed 23 Dec 2026; flagged, no field changed)**: C8.5: demo chaos is off when the retry job resumes an op. C3.5: a prepaid write confirmed before its brand was switched off is still finished.

**v2.6.1 (C-11, per-brand config, Wed 23 Dec 2026; additive)**: C3.5 handoff reason `prepaid_disabled`, only for a brand with `prepaid_enabled: false`. Prepaid is on for every brand by default, so nothing changes until one is configured.

**v2.6 (B-13, TMS health, Wed 23 Dec 2026; additive)**: C6.9 `GET /api/console/tms-health` is built. Against the shape published in v2.1 it only adds two fields: top-level `since` and per-tenant `network_errors`; C6.9 now also says exactly what each counter counts, what sets `last_error_*`, the order, the empty case and what happens to a rejected key. C6.3.1: worked examples for the existing `cod_and_rto_cost_at_risk_inr` value and sort; **no new sort key, field or formula**. Consumer: F-05. See the change log.

**v2.5.2 (R-07 backend fixes, Wed 23 Dec 2026; flagged, no field changed)**: `DEMO_BUDGET_PER_MIN` default 20 (was 12, C8). C8.5: chaos needs both the executing conversation and the op's own conversation to be demo conversations. C8.6: with no bookable day the route answers 409 `reminder_not_sent` (text corrected to the code). C3.11: the static export sends `Cache-Control: no-cache` for pages and `private, max-age=31536000, immutable` for `_next/static/` files.

**v2.5.1 (R-05 backend fixes, Tue 22 Dec 2026; flagged, no field changed)**: C6.0: a **correct** credential is accepted even while its IP is over the auth-failure limit (wrong, malformed or missing credentials still get 429, and are not counted again while blocked), and a one-time `auth xff_shape` INFO log helps check `AUTH_TRUSTED_PROXY_HOPS` on the host; `HEAD /health` is served (200, was 405). C6.5: an ops send sets `last_agent_at` to its send time; `booking_claim_without_confirmed_op` also fires on "ho jayega", "pakka", "guarantee(d)". C6.10 masking: the conversation's partial or pending address (context) joins the known addresses, and a **customer** message is masked from the clause holding its first address cue to the end (`[ADDR]`). See the change log.

**v2.5 (B-11, demo endpoints and static serving, Wed 23 Dec 2026; additive)**: C8 is built (`app/api/demo.py`, `app/writeback/chaos.py`), with the details the text left open in the new **C8.0** (route order, `demo_not_configured` on every demo route, budget headers). New **C8.6** `POST /api/demo/conversations/{id}/remind` (the "Non-responder follow-up" server path, R-00c N3), which calls the new orchestrator hook **`remind_now`** (C1.1; provided by C-09, 501 `not_available` until it lands). The retry job and `tick` also run with `ENABLE_DEMO` and `TMS_API_KEY` (C3.11). FastAPI serves the static export from `FRONTEND_DIR` behind the C6.0 auth (C3.11 "Static frontend"). `/health` gains `"demo"` and `"frontend"`, and `"llm"` now reports the effective provider (C3.11). C3.5: `intent` gains the optional `llm` object (C-08), the `no_reply` `handoff` gains `message_id` (C-07). C3.9: `ENABLE_DEMO`, `DEMO_BUDGET_PER_MIN`, `DEMO_MIN_INTERVAL_S`, `FRONTEND_DIR`, `LLM_TIMEOUT_S`; `LLM_MODEL` default `gemini-3.5-flash-lite`. See the change log.

**v2.4 (B-08, auth and safety middleware, Tue 22 Dec 2026)**: C6.0 is built (`ConsoleAuthMiddleware`, `SecurityHeadersMiddleware`, the allow-list test) with two **flagged** changes: the auth-failure limiter's client IP comes from `AUTH_TRUSTED_PROXY_HOPS` (not uvicorn's `scope["client"]`), and only requests that present wrong or malformed credentials count as failures. New C6.11 `GET /api/console/me` (F-03). New C6.0.1 (webhook secret: path or header, 16+ characters, 404 otherwise), C6.0.2 (CORS: empty by default, never `*`, never credentials), C6.0.3 (security headers). `/health` gains `"console_auth"`, `"webhook"` and `"commit"` (C3.11). Error ids are 12 hex characters **starting with a letter a–f** (C4.2). `CORS_ORIGINS` default changed from `"*"` to empty (C3.9). See the change log.

**v2.3 (B-10, console API built + C-07 tick wiring, Tue 22 Dec 2026; additive)**: C6 and C7 are built (`app/api/console.py`, `app/api/views.py`, `app.api.auth.console_user`, `app/metrics.py`); the details C6/C7 left open are fixed in the new C6.10. The scheduler's `tick` job (`TICK_INTERVAL_S`) and `/health` `"tick"` (C3.9, C3.11). Conversation-side additions: the no-reply handoff (C3.2), handoff reason `address_unclear`, the third identical re-ask → `unclear`, `reminder.pending_dropped`, `handoff_resumed.reason: "no_reply"` (C3.5), the address `line1` city rule (C3.4), quiet hours (C1). A shipment-lock timeout inside a turn is never 503 (C4.4). No published C6/C7 field changed. See the change log.

**v2.2 (B-16, auto-start, Wed 23 Dec 2026; additive)**: new C2.7 (auto-start conversations from ingested NDRs, behind `AUTOSTART_ENABLED`, default off), event `auto_start` (C3.5, C6.6 category `ingest`), settings (C3.9), the `autostart` job and `/health` `"autostart"` (C3.11), and a C1.2 lock note (auto-start takes the shipment lock; lock order unchanged). See the change log.

**v2.1 (R-06 fixes to C6–C8, Wed 23 Dec 2026)**: hand-back hook `on_hand_back` (C6.7), demo scope by the `source: "demo"` marker and its own request budget (C8), deny-by-default auth middleware (C6.0), CSRF checks (C6.1), SSE look-back 60 s and C1.3 rule 15, honest metric names (C6.8), retry-hook failure cap (C1.2, C3.5). See the change log.

**v2.0 (C6–C8 added) + v1.3.2 (C1–C5), task B-09 + the R-04 N3 follow-up, Wed 23 Dec 2026**: C6 console API, C7 SSE and polling fallback, C8 demo, written for D5 option A (HTTP Basic, decided by the user) and D1(c) option (i) (demo on the real sandbox key, held on the host for the demo only, paced; amends D1(e)), pending gate R-06. v1.3.2: the retry job runs `apply_retry_success` exactly once per op (`retry_applied` marker, `via: "retry"` on resumed ok events; C1.2, C3.4, C3.5). **v1.3.1 (C1–C5), R-04 N1–N3 fix round, Tue 22 Dec 2026**: never auto-retry a write that never reached the TMS (`outbox.cancel_unsent`), the retry job's `apply_retry_success` hook, the shared 429 pause and the conditional start headroom (C1.2, C1.3 rule 14, C2.2, C2.3, C3.4, C3.5, C4.3). **v1.3 (C1–C5), tasks B-fix4 + B-05, Tue 22 Dec 2026** (v1.2 by B-04, reviewed at gate R-04; v1.1 by B-01, approved on the R-01 re-check). Owner: backend-engineer. Status: **v1.3 records the R-04 / silent-failure fixes, B-05 (retry job, rate headroom, pincode cache, stand-in removal) and the lead's decisions from the conversation-side fix round, pending gate R-05**. Two status-code changes are flagged in C4.3 and C4.4; the `tms_state_unknown` start keyword (C1.1) is new. See the change log.

v1.1 was written from `main` at `04961fc`, plus C-01 (`d1d39d8`) and C-02 (`f3e3dd5`); B-03 and B-06a have merged since, so the "(B-03)" markers below now name code on `main`. Sources: `HANDOFF.md` ("Since the handoff" wins), `docs/PLAN.md` v2, `docs/reviews/R-00.md`, `backend/tests/fixtures/tms/FINDINGS.md`, R-01's findings F1–F13.

Conventions:
- A name with no marker exists on `main` today. **"(B-03)"** marks a name B-03 added (merged `16096bc`). **"(B-04)"** marks a name B-04 has built (this version). **"new, added by X"** means task X must create it with exactly this name and signature. If X needs a different name, it says so in its report and the contract is updated in the same merge (C5).
- "Orchestrator" means `app.agent.orchestrator` (B-04's stand-in was deleted by B-05, v1.3).
- Paths are relative to `backend/` unless they start with `mock_tms/`, `eval/` or `docs/`.

---

## C1 Orchestrator interface

Module `app.agent.orchestrator` (new, added by C-05a; C-05b extends it; C-07 fills in `tick`).

**Changed in v1.3 (B-05): the stand-in is gone.** There is no fallback orchestrator.
- **Startup:** with `ENABLE_EVAL_HOOKS` on, `app.agent.orchestrator` must import, or the app's lifespan fails (`app.main.check_orchestrator`). With the hooks off, a missing module is logged and reported; a broken one (any other import error) still fails startup.
- `/health` reports `"orchestrator": "real" | "missing"` (`app.api.eval.orchestrator_kind()`).
- **Seam (kept for tests):** the routes call `app.api.eval._orchestrator()`, which returns `load_orchestrator()` (the real module). Tests monkeypatch `_orchestrator` to inject an orchestrator; the plumbing tests use a test double, `tests.conftest.ECHO_ORCHESTRATOR`. Absence is simulated with `sys.modules["app.agent.orchestrator"] = None`.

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
    tms_state_unknown: bool = False,   # new in v1.3: the caller could not read the TMS shipment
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

**`remind_now` (new in v2.5; provided by C-09, called by B-11's C8.6).**
```python
def remind_now(session: Session, conv: Conversation, now: datetime, *, ignore_quiet_hours: bool) -> bool:
    """Send the C-07 reminder for this one conversation now, without waiting REMINDER_AFTER_MIN."""
```
- The caller holds `conversation_lock(conv.id)` and passes `conv` loaded fresh in `session`; `now` is timezone-aware. The function runs the same reminder step as `tick` (`_remind`): the `reminder` message, the `reminder` event (`message_id`, and `pending_dropped: true` when a `web` confirm-back is dropped), `reminder_sent_at = now`, and the `web` confirm-back drop (C3.2). It makes no TMS call and no LLM call. It **flushes and does not commit**; the caller commits when it returns truthy and rolls back otherwise.
- It returns **truthy when it sent the reminder** (or, as `_remind` does with no bookable day to name, made the `no_reply` handoff), and **falsy without changing anything** when the reminder does not apply: the conversation is not active, is taken over, is opted out, already has `reminder_sent_at`, is not the shipment's newest open conversation, or its last customer-visible message is not the agent's.
- `ignore_quiet_hours=True` skips only the 21:00–09:00 IST rule. Only C8.6 passes `True`, and only for demo conversations; `tick` keeps the rule.
- **Transition:** C8.6 looks it up with a lazy `getattr` on `app.agent.orchestrator` and answers 501 `not_available` while it is missing, so the two tasks merge in either order.

**`tick` rules (C-07, lead-approved, v2.3).** Orchestrator constants, not settings: **quiet hours**, no reminder is sent between 21:00 and 09:00 IST; **at most 1 reminder** per conversation. The no-reply handoff and its effect on state are in C3.2. `tick` commits per conversation and catches each conversation's errors itself; the scheduler job (C3.11) wraps it with error-id logging.

**`tms_state_unknown` (new in v1.3, B-fix4; silent-failure M2).** The eval start route passes `tms_state_unknown=True`, always together with `tms_shipment=None`, when its best-effort shipment read was skipped (rate budget, C2.3) or failed. It means the TMS opt-out flag and any TMS-only booking are **unknown**, not absent: the orchestrator must not treat the AWB as "not opted out in the TMS" or "no booking in the TMS". The local `OptOut` row and local ops are still authoritative for what they show; the outbox pre-check re-reads the shipment before any re-attempt write. `tms_shipment=None` without the flag (poller, demo, harness) keeps its old meaning ("not read by this caller").
- **Consumer: C-05a/b (orchestrator).** `start_conversation` must accept the keyword. **Transition:** the route passes the flag only to a `start_conversation` whose signature has `tms_state_unknown` or `**kwargs` (`app.api.eval.accepts_kw`), so nothing breaks in either merge order. Once the orchestrator accepts it, the check is a no-op.
- The orchestrator still greets (lead decision, v1.3; built in the conversation-side fix round), records `tms_state_unknown` on its `conversation_started` event (C3.5), and relies on the outbox pre-check to guard writes.

### C1.2 Who does what

| Concern | `start_conversation` | `handle_customer_message` | `tick` |
|---|---|---|---|
| Callers | eval start route (B-04); poller `on_new` (B-16, `channel="web"`, no key); demo (B-11); harness orchestrator mode (C-06) | eval message route (B-04); demo play-customer (B-11); harness (C-06) | scheduler job `tick` (registered by B-10 in v2.3, every `TICK_INTERVAL_S`, C3.11) |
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
- `shipment_lock(tenant: str, awb: str, timeout: float | None = None)` is a context manager with the same `LockBusy` behaviour. It is used only inside `outbox.execute`/`outbox.resume` and (v1.3.1) `outbox.cancel_unsent`, which the orchestrator calls while holding the conversation lock (same lock order).
- **Lock order:** conversation lock, then shipment lock. Nothing acquires a conversation lock while holding a shipment lock.
- **Auto-start (v2.2, B-16):** `app.ingest.autostart` also takes `shipment_lock(tenant, awb, timeout=WRITE_DEADLINE_S + 5)` around its final checks and the `start_conversation` call (C2.7). It holds no conversation lock and takes none inside, makes no TMS call under the lock (its shipment read happens before), and `start_conversation` takes no lock (above), so the lock order holds. While it is held, an `outbox.execute` on the same shipment waits (bounded by its own deadline), never the other way round. (The `app/locks.py` docstring, "used only inside outbox", predates this.)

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

**Retry job and conversations (B-05, built).** The retry job updates a conversation (C3.6) only **after** `resume` has returned and the shipment lock is released, inside `conversation_lock(id, timeout=0)` (`outbox.update_conversation`). If the conversation is busy, it skips it; every pass then reconciles ops that are `ok`, were updated in the last 24 h, and whose conversation `outcome` is still null, `handoff` or `no_reply` (`outbox.reconcile_conversations`). It sets only `outcome`, `outcome_json` and `resolved_at`; it never changes `state` or `context_json` itself and sends no message.

**Retry success hook (v1.3.1, R-04 N3).** After that, still under the same `conversation_lock(timeout=0)`, `update_conversation` calls `app.agent.orchestrator.apply_retry_success(session, conv, op)` **if that function exists** (lazy import, `getattr`; without it the step is skipped). `conv` and `op` are freshly read; `op.status` is `succeeded`/`verified`. It is called whatever the conversation's outcome (the hook decides what to record; it may change `state`/`context_json`). It **must not send a message**; it flushes and `update_conversation` commits. If it raises, its changes are rolled back (the outcome set before it stays committed), the error is logged with an error id and the pass continues. `update_conversation` returns `"updated"` when it set the outcome or the hook returned `True`.

**Changed in v1.3.2 (R-04 N3 follow-up): the hook runs exactly once per op, even when the conversation was busy or the hook raised.**
- **Marker.** A `retry_applied` event (C3.5) for the op in that conversation means the hook has run. The orchestrator's hook writes it; if a hook returns without writing one, `update_conversation` adds it (`"source": "outbox"`) in the same commit as the hook's changes. A hook that raises is rolled back with its marker, so it runs again on a later pass.
- **Retry-job successes are tagged.** While `outbox.resume` runs, the `writeback_succeeded`/`writeback_verified` event it writes carries `"via": "retry"`. Successes the orchestrator got itself through `execute` never carry it, so the hook is never called for them.
- **`reconcile_conversations`** (every retry pass) selects (1) as before: `ok` ops updated in the last 24 h whose conversation outcome is null/`handoff`/`no_reply` (sets the outcome, then the hook), and (2) **when `apply_retry_success` exists**: ops whose `via: "retry"` ok event is from the last 24 h and whose conversation has no `retry_applied` event for the op, **whatever the outcome is now** (the outcome is left alone; only the hook runs). Ops the same pass already handled in `_retry_one` wait for the next pass. Both go through `update_conversation`, so both use the lazy `getattr` lookup, `conversation_lock(timeout=0)`, rollback and error-id logging.
- Without the hook, branch (2) is skipped and the behaviour is the v1.3.1 one.

**Changed in v2.1 (R-06 F8, built): a failing hook is capped, and the marker is re-checked under the lock.**
- **Re-check.** Inside `_apply_hook`, under the conversation lock and on freshly read rows, the outbox checks for a `retry_applied` event for the op **before** calling the hook. If one exists (written by another pass or by the orchestrator since selection), the hook is not called.
- **Failure record.** When the hook raises, its changes are rolled back, and then a `retry_hook_failed` event `{op_id, error_id}` (C3.5) is committed **in a new transaction**, so it survives the rollback. `error_id` is the one in the log line.
- **Cap.** An op with `RETRY_HOOK_MAX_FAILURES` (3, a constant in `outbox.py`) such events in its conversation is no longer given to the hook: `_apply_hook` returns without calling it, and branch (2) of `reconcile_conversations` stops selecting it. The booking itself stands. The console shows these events under category `retry` as "conversation not updated" (C6.6), so ops can see that the conversation does not know about the booking.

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
   | `failed` or `unconfirmed` with `landed="no"` (nothing reached the TMS; v1.3) | `write_not_sent`, or the one-time retry offer of rule 14; **never** `write_unconfirmed` | yes (after the retry offer is used, or when it is not offered) |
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
    - **Exception (v1.3, lead decision):** after a result `unconfirmed` with `landed="no"` (nothing reached the TMS), the orchestrator may offer **one** retry (template `confirm_retry_reattempt`). A following "yes" re-runs `outbox.execute` with the same payload, hence the same Idempotency-Key (the existing op is re-sent as one more execution, R-01 N1; the shipment lock serialises it with the retry job). The offer is made once per conversation; a second not-sent result hands off with `write_not_sent`.
    - **Never-sent ops are never auto-retried (v1.3.1, lead decision, R-04 N1).** An op whose last result was `landed="no"` (except `opt_out`) gets no `next_retry_at` and the retry job never selects it (C3.4). Only the customer's own "yes" (re-running `execute` with the same payload, hence the same key) re-sends it. When the customer declines the confirm-back, proposes something different, sends STOP or is closed for abuse, the orchestrator calls `outbox.cancel_unsent(session, shipment, reason=...)` (C3.4), which marks those ops `rejected`. Ops that may have been sent (`landed="unknown"`) stay retryable even after STOP or abuse (lead decision: finishing a confirmed write under its own key keeps the TMS consistent).
15. **No flushed row stays uncommitted across an LLM call (new in v2.1, R-06 F5).** Before any call to the LLM (`app.llm`), the orchestrator commits its session, as it does before a TMS call (rule 8). A row that has been flushed (and so already holds its id) must never wait, uncommitted, while the turn waits on the model.
    - **Why:** on Postgres, ids are taken at flush time but become visible at commit. A `Message` or `TimelineEvent` flushed before a slow LLM call and committed after it shows up **below** ids the console stream (C7) has already sent. The stream's look-back (`SSE_LOOKBACK_S` = 60 s) only catches it if the commit lands within that window. Committing first keeps every visible gap short. It also keeps a write transaction from being held across network I/O.
    - **Applies to** `handle_customer_message`, `start_conversation`, `tick`, `apply_retry_success` and `on_hand_back` (C6.7). The latter two must not call the LLM at all (they run under the retry job or a console request).
    - **Status:** C-05b commits the inbound customer message before `understand()` (built). That satisfies the rule for the message turn; any later LLM call added to a turn must also follow it.
    - **Consumer:** the orchestrator (C-05b onwards). A test should show that a turn which calls the LLM has no pending flushed rows at the moment of the call (e.g. the LLM double asserts `not session.new and not session.dirty`, or that the row ids it saw are already committed).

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
| `get_pincode`, `pincode_serviceable` caching (B-05) | a parsed answer is cached per client (so per key) for `PINCODE_CACHE_TTL_S` (3600 s); failures are never cached; `stats["pincode_cache_hits"]` counts hits |
| `write(action, awb, payload, idempotency_key)` | `TmsResponse(status, body, headers, attempts, uncertain)` with `.replayed`. **Only `outbox` may call it** |
| `send(...)`, `request(...)` | transport; never called by agent code |

- **`TmsError`** has `status`, `body`, `retryable`, `code`, `tms_message`, `attempts` and `uncertain` (B-03), plus `deadline_exceeded: bool` (B-04). A deadline error keeps the last attempt's `status`/`body` (e.g. 429 or 500) and has `retryable=True`.
- **Deadlines:** every read method has `deadline: Deadline | None = None`, `write` has `deadline=`, and `send` has `deadline=`, `attempt_timeout_s=` and `reserve_s=` (B-04; see C2.3).
- **Rate budget (B-05, v1.3):** `send` also takes `headroom: int | None = None` (limiter slots the call must leave free; `None` = `TMS_WRITE_HEADROOM`), `wait: bool = True` (`False` = non-blocking: no slot outside the headroom raises `TmsError(budget_skipped=True)` at once and sends nothing), `max_retries: int | None` (per-call override) and `between_attempts: Callable[[int], None] | None` (called with the attempt count after an attempt whose outcome is unknown, before the next one; it may raise to end the call). `get_shipment(awb, deadline=None, *, headroom=None, wait=True, max_retries=None)`, `get_ndr(awb, deadline=None, *, headroom=None)` and `get_ndr_page(..., *, headroom=None, wait=True)` pass them through; `write(..., between_attempts=None)` always uses `headroom=0`.
- **`TmsError`** also has `shape: bool` (a 2xx body that failed an adapter shape check) and `budget_skipped: bool` (v1.3).
- **`RateLimiter`** (v1.3): `acquire(timeout=None, headroom=0)`, `try_acquire(headroom=0) -> bool` (non-blocking), `free() -> int`. A headroom never exceeds `max_calls - 1`, so a tiny test limiter still admits one call.
  - **v1.3.1 (R-04 N2):** `acquire(timeout=None, headroom=0, *, conditional=False)`: with `conditional=True` the headroom applies only while `write_waiters > 0`, else the call may use the whole window. `write_waiters: int` counts callers with headroom 0 (writes and the write path's reads) that are currently sleeping in `acquire` for a slot (a caller that gives up at once is never counted). `pause(seconds)` gives no slot to anyone (blocking or `try_acquire`) for `min(seconds, RATE_LIMIT_PAUSE_MAX_S = 60)`; a pause never shortens one in force; `paused_until` is on the limiter's clock.
  - `send(..., conditional_headroom: bool = False)` and `get_ndr(awb, deadline=None, *, headroom=None, conditional_headroom=False)` pass it through.

### C2.3 Deadlines and timeouts (B-04)
**`Deadline`.** `app.tms.client.Deadline(seconds: float)` provides `.remaining() -> float` (≥ 0) and `.expired -> bool`. It uses a monotonic clock.

**Rate headroom (B-05, v1.3; R-04 F2).** One limiter per key (28 slots per 60 s window) is shared by everything using the key. Priority is by headroom, not lanes:

| Traffic | Headroom (slots it must leave free) | Blocking? |
|---|---|---|
| Writes, and the write path's own reads: the re-attempt pre-check, the interim and final read-backs, `resume`'s read-back | 0 | yes (within the write deadline) |
| The start route's `get_ndr` (v1.3.1, R-04 N2b) | `TMS_WRITE_HEADROOM` = 8 **only while a write-path call is waiting** on the key's limiter (`RateLimiter.write_waiters > 0`), else 0 (the whole window) | yes (within the start deadline) |
| Every other read: the orchestrator's per-turn reads (pincode), the default for any read | `TMS_WRITE_HEADROOM` = 8 | yes (within its deadline) |
| Optional reads: polling pages, the start route's best-effort `get_shipment` | `TMS_OPTIONAL_HEADROOM` = 16 | **no**: skipped at once when the budget is not there |

So with 28 slots, reads stop at 20 used and optional reads at 12 used; writes always find the last 8 (the start's `get_ndr` may take them while no write is queued, v1.3.1). Measured with R-04's `probe6` (10 concurrent conversations on one key, each starting and then confirming a re-attempt): **8 of 10 book** (was 3 of 10); the other 2 get the honest "not sent" reply with an op that has `landed="no"`. Since v1.3.1 the retry job never books such an op (C3.4); the customer's "yes" to the one retry offer does. 10 starts (10 `get_ndr`) + 10 × (pre-check + write) = 30 > 28 requests, so 9 of 10 is the ceiling inside one window.

**Conditional start headroom (v1.3.1, lead decision, R-04 N2b).** A write that cannot get a slot within its deadline gives up at once (it never waits), so `write_waiters` is non-zero only while a write is really queued. Measured with `probe6` (mock, real limiter, all conversations at once): N=10: 0 starts 503, 8 bookings (before: 0 and 8); N=20: **0 starts 503** (before: 1) and **2–3 bookings** (before: 4), because the extra starts take slots the bookings would have used later in the same window. The trade-off is the lead's decision.

**Shared 429 pause (v1.3.1, R-04 N2a).** A 429 from the TMS calls `limiter.pause(Retry-After)` (capped at 60 s) on the key's shared limiter, so every thread using the key stops sending until then, not only the one that got it. The retry after a 429 waits for the pause in the limiter; if the pause reaches past the call's deadline (for writes, the read-back reserve), the call ends at once with `deadline_exceeded`, sending nothing more. A non-blocking optional read during a pause is `budget_skipped`.

**Limiter.** `RateLimiter.acquire(timeout: float | None = None, headroom: int = 0) -> float` (B-04; `headroom` v1.3). If no slot frees up within `timeout`, it raises **at once, without waiting**, `TmsError("rate-limit wait exceeds deadline", retryable=True, deadline_exceeded=True, attempts=0, uncertain=False)`, and **no request is sent**. The client always calls it with `timeout=deadline.remaining()`. Waiting for the limiter therefore counts against the deadline.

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
- If no attempt got a definitive answer, **one read-back (`get_shipment`) is always made before returning `unconfirmed`**, using the remaining time (≥ about 5 s). It retries at most `READBACK_MAX_RETRIES` = 2 times (v1.3), so a failing read path does not burn the key's budget.
- **Read back before re-sending (v1.3, R-04 F3).** After an attempt whose outcome is unknown (timeout, network error, 408, 5xx; not 429) and before the next re-send, the outbox reads the shipment once (no retries, at most one attempt timeout, never touching the read-back reserve). If the write is visible, the result is `verified` at once (`response {"verified_from": "interim_read"}`) and nothing is re-sent. A failing interim read switches interim reads off for the rest of that execution. Measured with R-04's `probe3` at the real 25/5/5 settings: a write that commits then hangs is `verified` in **5.0 s (was 20.0 s)**; when the read-back also fails the message still ends at the deadline (20.7 s, was 22.1 s), and a STOP in that state takes 20.7 s (was 23.9 s).

**Outcomes when time runs out:**

| What happened | Result | Op status |
|---|---|---|
| The read-back shows the write landed | `verified` | `verified` |
| The read-back shows it did not land, and the loop stopped because of the deadline or reserve | `unconfirmed` | stays `pending` |
| The read-back itself fails or times out | `unconfirmed` | stays `pending` |
| The re-attempt pre-check read runs out of time (e.g. 429 with a long Retry-After) | `unconfirmed`, nothing sent | `pending` (new op) or unchanged; it blocks a different slot (C3.4) |
| Retries were exhausted before the deadline (no deadline involved) | B-03's semantics apply: `failed` / `rejected` / `verified` (C3.4) | same |

**Consequence:** when only the write hangs (the mock's "commit then hang" mode), the result **must be `verified`**. B-04 AC10 tightens accordingly (see the change log).

**Start (lead decision, R-01 F3; budget rule v1.3).** The start route uses one `Deadline(START_DEADLINE_S = 20)`:
- `get_ndr` may use all of it (with the read headroom); 503 is returned only after it expires;
- `get_shipment` then runs best effort on whatever remains, **only if the key's budget allows** (optional headroom, non-blocking). It is skipped if nothing remains or the budget is not there; the orchestrator then gets `tms_state_unknown=True` (C1.1).

### C2.4 Where the eval key lives (D9, option A)
- **Stored:** `Conversation.tms_api_key`, which exists, on every `eval` conversation. It is not stored anywhere else: not on `Shipment`, `WritebackOp`, `TimelineEvent`, `Message` or `LLMCall`.
- **Never** in any HTTP response (hooks, console C6, demo), log line, exception message, timeline `detail`, SSE event or LLM prompt. Logs identify a tenant by its fingerprint only. Request bodies are never logged.
  - A database error must not carry it either: the engine is created with `hide_parameters=True` (new, added by B-06a in `db.py`), so `str()` of a SQLAlchemy error has no bound values. B-06a's test proves a DB error's `str()` lacks the key.
- **Used by:**
  - the hooks, for every turn of that conversation (customer-driven, no time limit);
  - the scheduled retry job (B-05), **capped**: it uses an organiser key only for ops created within the last **60 minutes**, and for at most **5** retry-job runs per op, through the same per-key limiter.
    - The window is setting `EVAL_KEY_RETRY_WINDOW_MIN`, default 60; the cap is setting `WRITEBACK_RETRY_MAX`, default 5 (B-05, built).
    - **How the cap counts (v1.3):** the op's unsuccessful outcomes, i.e. its `writeback_failed` and `writeback_unconfirmed` events (matched by Idempotency-Key). The op gives up once it has `1 + WRITEBACK_RETRY_MAX` of them: the first failure plus 5 retry-job runs. `executions` alone would not do: a run that stops at a failing pre-check never dispatches, so it never increments `executions`. No model change was needed.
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
- `WRITE_SUMMARY_KEYS` = `{awb, status, next_attempt, address, payment_mode, payment_link, opted_out}`; `is_write_summary(body)` is true when a body has all of them. **Changed in v1.3 (silent-failure H1):** a 2xx write whose summary does not show the write is **read back inside the same deadline**: `verified` if the read-back shows it, otherwise `unconfirmed` with `landed="unknown"` (the op keeps its status and is resumable). Either event carries `summary_mismatch: true` (R2-10).
- `write_landed(action, payload, shipment_or_summary)` and `existing_reattempt(shipment) -> {date, slot, count, source} | None` (C3.4 guard).
- `log_path(path)`: path template for logs, never the AWB or pincode.

### C2.7 Auto-start from ingest (B-16, v2.2; built)

Module `app.ingest.autostart`. Greets a fresh NDR of **our own tenant** (`key_fingerprint(TMS_API_KEY)`) without waiting for the customer, through the C1 `start_conversation` (`channel="web"`, no key). Eval tenants are never auto-started: they start through the hooks (C4.3).

**Switches.** `AUTOSTART_ENABLED` (default **false**). It is active (`app.main.autostart_active(cfg)`) only with the flag on, `TMS_API_KEY` set, **and** an ingest source for our tenant: `POLL_ENABLED` (C3.11) or the webhook (mounted with `WEBHOOK_SECRET`). On the host polling stays off (D1(e), C8), so until the webhook is registered (B-15) auto-start does nothing there even with the flag on. With it active the retry job is registered too (`retry_active`).

**Entry points** (one path for every ingest source):
- `AutoStarter(client, since, *, max_age_min, optional_headroom, read_deadline_s, lock_timeout_s, batch)`; `app.main.make_autostarter(cfg, since)` builds it on `get_client(TMS_API_KEY)` (the key's shared limiter).
- `AutoStarter.on_new(session, shipment) -> str`: the callback for an NDR `upsert_ndr` has just reported as new. The poll job passes it as `poll_once(on_new=...)` when auto-start is active, so a fresh NDR is greeted **in the cycle that ingests it**. **For B-15:** the webhook route may call it the same way after `upsert_ndr(...)` returned `is_new=True` and the session was committed (with `make_autostarter(cfg, started_at)`; `started_at` is in the poll/autostart job closures today, B-15 may move it to `app.state`). It commits the session and **never raises**.
- `AutoStarter.sweep(session) -> dict`: the scheduled `autostart` job (`AUTOSTART_INTERVAL_S`, 60 s), at most `AUTOSTART_BATCH` (5) start attempts per pass. It re-tries deferred starts and picks up our tenant's NDRs ingested without a callback (today's webhook route). Candidates: `tenant` = ours, `tms_status == "NDR"`, `attempted_at` in the window, not yet started, not demo.
- Helpers: `already_started(session, shipment)`, `marker(session, shipment, ndr_id=None)`, `has_conversation_for_ndr`, `is_demo_shipment` (the C8 marker).

**Order of checks for one NDR** (`on_new`):
1. Commit the caller's session.
2. **Window:** skip (`stale`, no marker) when `attempted_at` is before service start minus `CLOCK_SKEW_S` (120 s). Service start = when the jobs were registered; a restart moves it, so NDRs attempted while the service was down are not auto-started. Not our tenant: `stale` too.
3. **Demo shipment** (C8 marker): skip (`demo`, no marker); the demo route starts its own conversation.
4. **Already started** (below): `exists`.
5. **Too old:** `attempted_at` older than `AUTOSTART_MAX_AGE_MIN` (720): marker `expired`.
6. **Local opt-out** (`OptOut` row for `(tenant, awb)`, C3.7): marker `opted_out`, **no conversation and no TMS call**.
7. **TMS shipment read**, outside any lock: `get_shipment(awb, deadline=Deadline(TMS_READ_DEADLINE_S), headroom=TMS_OPTIONAL_HEADROOM, wait=False)`, an **optional read** in the C2.3 table (non-blocking; leaves 16 slots free). If it is skipped for budget or fails: `deferred`, **no marker, no conversation**; the sweep tries again. Auto-start **never greets with the TMS state unknown** (`tms_state_unknown` is never passed): an outbound first contact to a customer who may have opted out in the TMS is not made blind. (The eval start route keeps its own rule, C2.3.)
8. Under `shipment_lock(tenant, awb, timeout=WRITE_DEADLINE_S + 5)` (busy: `busy`, retried by the sweep), on freshly read rows (`populate_existing`):
   - the shipment's `ndr_id` changed meanwhile: `superseded` (the newer NDR has its own start);
   - already started: `exists`; local opt-out: marker `opted_out`;
   - TMS `status != "NDR"` and not opted out: marker `not_open` with `tms_status` (the NDR was resolved elsewhere; no proactive message);
   - otherwise `start_conversation(session, shipment, channel="web", tms_shipment=<read>, now=...)`. A TMS `opted_out: true` gives the C1.3 rule 12 result (a `CLOSED` conversation, outcome `opt_out`, **no message**, the `OptOut` row with `source="tms"`): marker `opted_out_tms`. Otherwise marker `started`. The marker is added and committed **in the same transaction** as the conversation.
   - `start_conversation` raising: rolled back, logged with an error id (type and frames only), marker `error`; **not retried automatically** (ops see it on the timeline).

**Idempotency (never twice per (tenant, AWB, ndr_id)).** An NDR counts as started when it has an `auto_start` marker with a final result (`started`, `opted_out_tms`, `opted_out`, `not_open`, `expired`, `error`) for its `ndr_id`, **or** any conversation on the shipment created at or after that NDR's `ndr_received` event (so a demo, console or eval start on the same tenant also counts). The final decision is made under the shipment lock, so concurrent poll, webhook and sweep calls for one NDR start one conversation (tested with 4 threads). A later failed attempt on the same AWB is a new `ndr_id` and gets its own start. No model change: the marker is a timeline event; the lock is process-local, which holds for the single instance (D2).

**Messages.** An auto-started conversation is `channel="web"`; its greeting is stored and shown in the console, with `delivered: false` (C6.5): there is no outbound customer channel yet.

**Budget.** One optional shipment read per started NDR, plus nothing else (`start_conversation` makes no TMS call). Writes, the write path's reads and the eval start route keep priority by construction (C2.3).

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

**Soft `unclear` handoff (lead decision, R-04 F1, v1.3).** A handoff with reason `unclear`, made while the conversation has **no op** and **nobody has taken over** (`agent_paused` false), is *soft*: a later actionable intent (a slot, an address, prepaid, not-ordered/RTO) may move the conversation back to `COLLECTING` and continue normally, through confirm-back as always. **Every handoff that is not soft (here or in the cases below) makes no writes** (the HANDOFF row above still applies to it: holding reply, only the retry job resumes ops, except the C1.3 rule 14 retry offer). Owner of the behaviour: the orchestrator (C-05a/b).
- **Soft by hand-back (v2.1, C-05b, built):** `on_hand_back` (C6.7.1) marks a `HANDOFF` soft with kind `"hand_back"` when the conversation has no op in `pending` or `failed`; it then resumes like a soft `unclear` handoff, behind a confirm-back. The `handoff_resumed` event says which (`reason`, C3.5).
- **Soft by `prepaid_disabled` (C-11, lead decision, v2.6.3):** a handoff with reason `prepaid_disabled` is soft under the same conditions as `unclear` (no op for the NDR, nobody has taken over). A later actionable intent (a slot, an address, not-ordered/RTO) moves the conversation back to `COLLECTING` and continues behind a confirm-back. A turn whose main intent is online payment does not resume it: holding reply, no write, no new event. If an op exists or someone has taken over, it is a plain `HANDOFF`.

**No-reply handoff (C-07, lead-approved, v2.3).** When `tick` hands a conversation off for no reply (`handoff` reason `no_reply`, C3.5):
- The handoff is **soft unless someone has taken over** (`agent_paused` false): the customer's next message restores the state the conversation had before the handoff (`handoff_resumed` with `reason: "no_reply"`) and the turn is handled from there, behind confirm-back as always. With a takeover in place it is a plain `HANDOFF`.
- **Reminders and the open confirm-back:** on `eval` conversations a reminder **keeps** the open confirm-back (the organisers' next message may still be the "yes"); on `web` it **drops** it (`reminder` event `pending_dropped: true`), so a later "yes" never confirms a question asked before the reminder.
- `last_agent_at` is set to the turn's `now` (also by `tick`, for the reminder and the handoff note).
- Quiet hours and the one-reminder cap: C1 (`tick` rules).

**Opt-out not confirmed (lead decision, v1.3).** A STOP whose `opt_out` write is not `ok` moves the conversation to `HANDOFF` (not `CLOSED`) with `outcome=opt_out` and a `handoff` event `opt_out_unconfirmed`. Silence is still enforced by the `OptOut` row (C3.7); the retry job resumes the op (and an H3 lock-timeout intent, C3.4). Because `opt_out` is not a reconcilable outcome, the retry job leaves the conversation as it is.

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
| `address` | `{"line1", "landmark"?, "pincode"}` from the orchestrator (no `city`; v2.1, C-05b). **v2.3:** a trailing `line1` segment (after the last comma) equal to the city, compared case-insensitively, is dropped by the orchestrator, so the city is not sent twice | The outbox fills `city` from `Shipment.address_city` before normalising, so `city` is always sent to the TMS (B-03). The pincode has been checked as serviceable beforehand (C-05b). **Known limitation:** a new pincode in another city keeps the shipment's old city until a pincode-to-city lookup exists (C-10) |
| `prepaid` | `{}` | The TMS sends the payment link (TMS `payment-mode {"mode":"prepaid"}`) |
| `rto` | `{"reason": <constant code>}` | The code comes from a fixed set chosen by the orchestrator, e.g. `CUSTOMER_NOT_ORDERED`, `CUSTOMER_REFUSED`; never customer text |
| `opt_out` | `{}` | TMS `POST /v1/shipments/{awb}/opt-out {}` |

**`WritebackOp.status`** (stored):

| Status | Meaning | Final? |
|---|---|---|
| `pending` | Intent recorded, outcome unknown: in flight, or **the D10 deadline was hit** (C2.3) | No: the retry job resumes it under the same key |
| `succeeded` | The TMS returned 2xx, including a 200 with `idempotent-replay: true` (`WritebackResult.replayed`) | Yes |
| `verified` | No 2xx seen, but a read shows the write landed: the read-back, or the re-attempt pre-check showing this exact booking | Yes |
| `rejected` | A definitive 4xx, and where B-03 F1a applies (any 409, or a 4xx after an uncertain attempt under this key) the read-back shows it did **not** land. Also set by B-03 on an existing op for this key when the TMS shows a *different* booking, and by `resume` when the re-attempt guard blocks the op (v1.3) | Yes. A corrected payload is a new op with a new key |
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
| 2xx whose write summary does not show the write (v1.3, H1) | read back: `verified` if landed, else `unconfirmed` (`landed="unknown"`, reason `summary_mismatch`) |
| 5xx, 408, network error, then the interim read shows the write (v1.3, F3) | `verified` (`verified_from: interim_read`), no re-send |
| 5xx, 408, 429, network error, retries exhausted | read back: `verified` if landed, else `failed` |
| deadline ran out (C2.3) | read back: `verified` if landed, else `unconfirmed` |
| 3xx | `failed` (redirect is never success; read back) |
| 401, 403, 404, or a 4xx without a TMS error code | `failed` (config/auth), never `rejected`, no read-back |
| 409 | read back: `verified` if landed, else `failed` (blocking) |
| other 4xx after an uncertain attempt under this key (this call or an earlier one) | read back: `verified` if landed, else `rejected` |
| other 4xx | `rejected` |
| read-back fails or returns garbage | `failed` (`unconfirmed` if the deadline was involved), never "not landed" |
| no request could be sent in this execution (no limiter slot or no time before the first attempt) (v1.3, M6) | `unconfirmed`; the dispatch increments are undone (`attempts`/`executions` count only what was sent); `landed="no"` unless an earlier execution sent the key, in which case the read-back runs as usual |
| any non-`TmsError` exception in `execute`/`resume`, including in the read-back or while recording the result (v1.3, H2) | session rolled back; `unconfirmed`, `landed="unknown"`; the op keeps its committed status (`pending` once dispatched), gets `next_retry_at`, and a `writeback_unconfirmed` event with reason `internal_error` and an `error_id` is added (best effort). Logged with the error id, type and frame summaries only (M1) |

**`WritebackResult`** (returned by `outbox.execute`/`outbox.resume`) has the fields `status`, `op_id`, `response`, `error`, `replayed` (B-03) and `landed` (B-03): on `failed`/`unconfirmed`, `"unknown"` (the write may have landed) or `"no"` (never sent, or a definitive not-landed); `None` otherwise. `.ok` is `status in {"succeeded", "verified"}`. Statuses:
- `succeeded`, `verified`, `rejected`, `failed`: as in the op table.
- `duplicate_blocked`: `op_id` is the **blocking** local op's id (`reattempt_already_booked`), or, for `tms_has_reattempt`, the id of this key's own op if one existed, else `None`. The **event** carries the blocking op under the detail key `existing_op` (C3.5).
- `unconfirmed` (B-04): the deadline expired (C2.3), or the shipment lock was not acquired in time (C1.2 step 3); also (v1.3) a 2xx summary the read-back could not confirm, and an internal error. The op, if any, keeps its status (`pending` for a new intent; an op that was `failed` stays `failed`) and stays resumable.
  - **Lock timeout `landed` (v1.3, M6):** `"unknown"` when an existing op for the key has `attempts > 0`, else `"no"`.
  - **Opt-out on a lock timeout (v1.3, silent-failure H3; exception to C1.2 step 3):** when the action is `opt_out` and no op exists for the key, a `pending` op is created (`attempts = executions = 0`, `next_retry_at = now + 30 s`) with a `writeback_requested` event, so the retry job sends the STOP to the TMS. The `writeback_unconfirmed` event then has `op_created: true` and the result carries the new `op_id`. `opt_out` has no slot to conflict with. Every other action still stores nothing on a lock timeout.

The orchestrator's reply for each status is in C1.3 rule 6.

**Re-attempt guard** (B-03 F1b, F1c; as implemented). It applies only to `action == "reattempt"`, for the shipment's current NDR:
1. **Local:** another re-attempt op for the same `(shipment, ndr_id)` with a different key that is `pending`, `failed`, `succeeded` or `verified`, or `rejected` with `attempts > 1`. Result: `duplicate_blocked`, event reason `reattempt_already_booked`, no TMS call.
2. **TMS pre-check:** `get_shipment` → `adapter.existing_reattempt(shipment)`, which returns `{date, slot, count, source}` or `None`. The booking counts when there is a `REATTEMPT_SCHEDULED` after the latest `DELIVERY_FAILED`, or a `next_attempt` not older than that failure.
   - The booking equals this payload's `(date, slot)` → **`verified`, no write** (`response {"verified_from": "pre_check"}`).
   - A different booking → **`duplicate_blocked`**, event reason `tms_has_reattempt`, `existing_op: null`, `tms_booking {date, slot, count, source}`. An existing op for this key becomes `rejected`.
   - **The pre-check read fails → no write (fail closed).** The op is created or kept with status **`failed`**, the result is `failed`, and the op blocks any different slot meanwhile and is resumable (since v1.3.1 only by the customer's "yes": nothing was sent, so it is marked not-sent and the retry job skips it; `cancel_unsent` releases it).
3. A new NDR on the same AWB (a later `DELIVERY_FAILED`) may book its own re-attempt.

**Resuming (B-05, built).** `outbox.resume(session, client, op, *, now=None, deadline=None, lock_timeout=None) -> WritebackResult` is the only way an existing op is retried in the background. Only the retry job calls it (C1.3 rule 14). It:
- uses **the op's own** `ndr_id`, `action`, stored payload and `idempotency_key`; it never recomputes them from `shipment.ndr_id`;
- takes the shipment lock (wait = `lock_timeout`, default the deadline's time left; the retry job passes `0`) and follows the C1.2 order, inside `deadline` (default `Deadline(WRITE_DEADLINE_S)`), including the re-attempt guard and the pre-check;
- on a busy lock returns `unconfirmed` with `error == outbox.LOCK_BUSY` and records nothing (the job skips the op);
- returns a final op (`succeeded`, `verified`, `rejected`) as it is, with no TMS call;
- never raises (H2).

Read-back only, never re-written:
- a `reattempt` op whose slot `app.agent.slots.check(date, slot, now)` no longer returns `"ok"`: `verified` if it landed; otherwise a give-up with reason `slot_expired`;
- any op except `opt_out` whose NDR was superseded (`shipment.ndr_id != op.ndr_id`; v1.3 widens this from `reattempt` to every NDR-scoped action): the same, with reason `superseded_ndr`;
- if that read-back fails, the op gives up at once with the same reason and `landed: "unknown"` in the event (ops follow up; a read-only op is not retried forever).

A `duplicate_blocked` result on `resume` (another booking for the NDR exists) marks the op `rejected` with no schedule.

**Giving up and scheduling** (B-05). `WritebackOp.next_retry_at` drives the retry job:
- `outbox` sets `next_retry_at = now + backoff` whenever an execution ends `failed` or `unconfirmed` (except, since v1.3.1, with `landed="no"` on any action but `opt_out`: null, see below), and clears it on any other result. **B-04 built this:** backoff = min(600, 30 × 2^(executions − 1)) seconds. A shipment-lock-timeout `unconfirmed` changes no op, so it never sets it (R-01 N2).
- The retry job (`outbox.retry_failed(session, *, now=None, client_for=None, limit=None, op_ids=None) -> dict`, scheduled by `app.main.register_jobs` every `RETRY_INTERVAL_S` = 30 s whenever the eval hooks or polling are on) selects these ops (`outbox.due_ops`), at most `RETRY_BATCH` = 10 per pass:
  - `failed` or `pending` with `next_retry_at <= now`;
  - `pending` with `next_retry_at` null and `updated_at` older than 2 × `WRITE_DEADLINE_S` (an op whose process died mid-write);
  - **never** an op marked not-sent (v1.3.1, below).

  Ops in flight are skipped this way, and again by the shipment lock at timeout 0.
- **Never auto-retry a write that never reached the TMS (v1.3.1, lead decision, R-04 N1).** When an execution ends `failed` or `unconfirmed` with `landed="no"` and the action is not `opt_out`, `next_retry_at` is set to null and `last_error` is prefixed with `outbox.NOT_SENT` (`"not_sent: "`; `outbox.is_unsent(op)` tests it). `due_ops` never selects such an op, and `_retry_one` skips one passed in anyway (counted `skipped`). The mark is cleared by a later execution whose result is `landed="unknown"` (that op is scheduled as usual). Only the customer's own "yes" re-sends a marked op (`execute` with the same payload, same key; C1.3 rule 14). This covers a re-attempt whose pre-check read failed, a write that found no limiter slot, a 401/403/404 or code-less 4xx that was not uncertain, and a not-landed read-back after a non-retryable error. **`opt_out` is exempt** (silent-failure H3: the customer's STOP must reach the TMS; it has no slot to double-book), including the H3 lock-timeout intent.
- **`outbox.cancel_unsent(session, shipment, *, reason: str) -> int | bool`** (new in v1.3.1, called by the orchestrator on decline, a new proposal, STOP and abuse). It commits the caller's session, then takes `shipment_lock(tenant, awb, timeout=CANCEL_LOCK_TIMEOUT_S = 2.0)`. Under the lock, every op with this `shipment_id`, the shipment's **current** `ndr_id`, status `pending` or `failed`, action other than `opt_out`, and the not-sent mark becomes `rejected` with `next_retry_at = null`, `last_error = reason`, and a `writeback_cancelled` event; it commits and returns the count (0 when there is none). Ops that may have been sent (`landed="unknown"`) are never touched. **Lock busy: returns `False`** and changes nothing (logged at warning). Since `0 == False`, callers test `result is False`. A cancelled op has `attempts <= 1` in practice, so it does not block a different re-attempt (re-attempt guard, local rule). A later "yes" to the same payload re-runs `execute` under the same key as before.
- Per op, in order: the D9 window for an `eval` conversation's op (`eval_key_window`) → the cap (`max_retries`, C2.4) → the client (the op's own key: `Conversation.tms_api_key` for `eval`, else `TMS_API_KEY`; none → skipped, not given up) → `resume(..., lock_timeout=0)` → on `ok`, the conversation update (C1.2). One op's exception never stops the pass. The pass returns counts `selected, ok, failed, gave_up, busy, skipped, errors, reconciled`. `client_for(op, shipment)` and `op_ids` are test seams.
- **Reconcile (v1.3.2).** `outbox.reconcile_conversations(session, now, *, op_ids=None, window_h=24.0, exclude=None) -> int` ends every pass. It catches conversations the job could not update at success time: soft outcome (as before), **and** retry-job successes (`"via": "retry"` on the ok event) whose `apply_retry_success` hook never ran (no `retry_applied` event for the op), whatever the outcome is now. `exclude` is the set of op ids handled earlier in the same pass. Details in C1.2 ("Retry success hook").
- **Give-up** (`outbox.give_up(session, op, reason, *, landed="unknown", error=None)`) means: status `failed`, `next_retry_at = null`, and a `writeback_gave_up` event with `reason` `max_retries`, `eval_key_window`, `slot_expired` or `superseded_ndr`.

**WritebackOp fields:**
- `attempts`: **write HTTP attempts only**, excluding read-backs and the pre-check read (B-03; accepted by the lead).
- `executions: int = 0`: runs of `execute`/`resume` that dispatched a write (incremented once per run, with `attempts`, before the HTTP write; a run that stops at the guard or pre-check does not count). The retry cap counts these. Added by B-06a; incremented by B-04; used by B-05.
- `next_retry_at: datetime | None`: as above. New, added by B-06a; used by B-05.

### C3.5 TimelineEvent types
`detail_json` is a JSON object. Consumers ignore unknown keys. **It never contains** an API key, a phone number or a customer name. An address appears only inside `payload` of address `confirm_back`/`writeback_*` events; the console masks it (C6).

| `type` | Written by | Required `detail` keys |
|---|---|---|
| `ndr_received` | ingest (exists) | `ndr_id`, `reason_code`, `courier_remark`, `attempt_no`, `source` (`poll`, `webhook`, `eval`, `demo`) |
| `auto_start` | ingest auto-start (B-16, v2.2) | `ndr_id`, `result` (`started`, `opted_out_tms`, `opted_out`, `not_open`, `expired`, `error`), `conversation_id` (str or null). Optional: `messages` (int, agent messages the start created), `tms_status` (on `not_open`), `error_id` (on `error`). One per (shipment, `ndr_id`); the C2.7 idempotency marker |
| `conversation_started` | orchestrator start | `channel`, `language`, `opted_out` (bool); `tms_state_unknown` (bool, v1.3, C1.1) |
| `intent` | orchestrator | `intent`, `language`, `source` (`rules`/`llm`), `message_id`; optional `address_note: true` (v2.1, C-05b); optional `llm` (v2.5, C-08): present when the LLM fallback was consulted for this message, `{"status", "call_id", "input_tokens", "output_tokens", "cost_inr"}`, where `status` is one of `ok`, `invalid`, `timeout`, `network`, `rate_limited`, `http_error`, `bad_response`, `error`, `capped`, `unsafe`, `call_id` is the `LLMCall` row id (int, or null when no request was made, e.g. `capped`), the token counts are ints (or null) and `cost_inr` a number (or null). Never the prompt, the reply or the customer text |
| `slot_checked` | orchestrator | `date`, `slot`, `result` (`app.agent.slots.check` value: `ok`, `past`, `too_far`, `sunday`, `bad_slot`, `slot_passed`), `alternative` (`{date, slot}` or null) |
| `pincode_checked` | orchestrator | `valid`, `serviceable` (bool or null), `error` (TMS error code or null); no pincode value |
| `confirm_back` | orchestrator | `action`, `payload`, `message_id` |
| `writeback_requested` | outbox | `action`, `payload`, `idempotency_key` |
| `writeback_succeeded`, `writeback_verified`, `writeback_rejected`, `writeback_failed` | outbox | `action`, `payload`, `idempotency_key`, `attempts`, `error`; optional `replayed: true` on `writeback_succeeded`, `summary_mismatch: true` on a 2xx whose summary lacks the write; `landed` (`unknown`/`no`) on `writeback_failed` (B-03); `via: "retry"` on `writeback_succeeded`/`writeback_verified` written by `outbox.resume` (v1.3.2) |
| `writeback_unconfirmed` | outbox (B-04) | the keys above + `deadline_s`, `reason` (`deadline`, `shipment_lock_timeout`; v1.3 adds `summary_mismatch` and `internal_error`), `op_id` (int or null), `landed` (on every reason since v1.3). Optional: `op_created: true` (opt-out lock timeout, C3.4), `error_id` (on `internal_error`), `summary_mismatch: true` |
| `writeback_blocked` | outbox | `action`, `payload`, `reason`, `existing_op` (op id or null). For `reattempt_already_booked`, also `existing_status`. For `tms_has_reattempt` (B-03), `existing_op` is null and `tms_booking {date, slot, count, source}` is added |
| `writeback_cancelled` | outbox `cancel_unsent` (v1.3.1) | `action`, `idempotency_key`, `op_id`, `reason` (the caller's, e.g. `declined`, `new_proposal`, `opt_out`, `abuse`), `landed: "no"` |
| `writeback_gave_up` | retry job (B-05, built) | `action`, `idempotency_key`, `op_id`, `executions`, `reason` (`max_retries`, `eval_key_window`, `slot_expired`, `superseded_ndr`), `landed` (`unknown`/`no`, v1.3) |
| `handoff` | orchestrator, `tick` | `reason`: `write_rejected`, `write_failed`, `write_unconfirmed`, `duplicate_blocked`, `slot_change_after_booking`, `tms_unavailable`, `no_reply`, `unclear`, `guard_blocked`, `other`; v1.3 adds `opt_out_unconfirmed`, `local_op_unreadable`, `local_booking_not_in_tms`, `booking_not_confirmed`; v2.1 adds `cancel_unconfirmed` (already emitted, was missing here) and lists `tms_unavailable` for a failed pincode read too; **v2.3 adds `address_unclear`** (after 2 refusals of the address line). **v2.6.1 (C-11) adds `prepaid_disabled`**: the brand has `prepaid_enabled: false` (`app/agent/brands.yaml`) and the customer asked for, or was confirming, online payment; nothing new is written; the handoff is soft when no op exists for the NDR and nobody has taken over (C3.2), and the event always carries `soft` (true or false). An online-payment write the customer had already confirmed when the brand was switched off is still finished by the retry job (C2.4), because it may already have landed. The **third identical re-ask of a confirm-back** hands off with reason `unclear` (soft when no op exists, C3.2). Optional (v1.3): `soft` (bool: a soft `unclear` or `prepaid_disabled` handoff, C3.2; **v2.3:** a `no_reply` handoff always carries `soft: true`, C3.2), `status` (the write result status), `op_id` (int or null); **v2.5 (C-07, built):** a `no_reply` handoff carries `message_id` (the handoff note's message id, or null when no note was sent, e.g. in quiet hours), which C6.5 uses for `delivered` |
| `handoff_resumed` | orchestrator (v1.3) | a soft handoff went back to `COLLECTING` (C3.2); `reason`: `unclear` or `hand_back` (v2.1, C-05b), or `no_reply` (v2.3, C-07: the previous state is restored), or `prepaid_disabled` (v2.6.3, C-11: the customer moved on from online payment) |
| `write_not_sent` | orchestrator (v1.3) | a write result with `landed="no"`: nothing reached the TMS (C1.3 rules 6, 14) |
| `context_corrupt` | orchestrator (v1.3) | `context_json` could not be parsed and was reset |
| `reminder` | `tick` (C-07) | `message_id`; optional `pending_dropped: true` (v2.3: a `web` reminder dropped the open confirm-back, C3.2) |
| `opt_out` | orchestrator | `source` (`customer`, `tms`), `op_id` (int or null) |
| `conversation_closed` | orchestrator | `reason` (`opt_out`, `abuse`) |
| `guard_blocked` | orchestrator (B-10 for ops text) | `reasons` (`PromiseVerdict.reasons`); for ops text also `source: "ops"` and `by` (v2, C6.5) |
| `ops_message` | console (B-10; v2) | `message_id`, `by`: who sent an `ops` message (C6.5); no model change |
| `tms_read_failed` | eval start route (B-04), orchestrator | `call` (`get_ndr`, `get_shipment`, `pincode`), `status` (int or null), `code` (TMS error code or null), `deadline_exceeded` (bool); optional `skipped: "rate_budget"` when the start's optional read was not made (v1.3) |
| `retry_applied` | orchestrator `apply_retry_success`, or the outbox when the hook wrote none (v1.3.2) | `action`, `op_id`, `recorded` (bool: the hook recorded the outcome); `source: "outbox"` when written by the outbox. The once-per-op marker of C1.2 |
| `retry_hook_failed` | outbox (v2.1, R-06 F8, built) | `op_id`, `error_id` (12 hex, first a letter a–f since v2.4, the one in the log). Written in its own commit after `apply_retry_success` raised. Three for one op stop the hook for it (C1.2) |
| `takeover`, `hand_back` | console (B-10) | `by` |
| `hand_back_applied` | orchestrator `on_hand_back` (v2.1, R-06 F1, C-05b built; C6.7.1) | `from_state`, `to_state` (C3.2 states), `pending_dropped` (bool). Never contains the pending payload |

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
- **Exist:** `DATABASE_URL`, `TMS_BASE_URL`, `TMS_API_KEY`, `TMS_RATE_LIMIT_PER_MIN` (30), `TMS_MAX_RETRIES`, `TMS_TIMEOUT_S`, `POLL_INTERVAL_S`, `ENABLE_EVAL_HOOKS` (false), `REMINDER_AFTER_MIN`, `TIMEZONE`, `OPS_CONTACT`, `LLM_PROVIDER`, `LLM_MODEL`, `GEMINI_API_KEY`, `CORS_ORIGINS` (default **changed in v2.4** from `"*"` to `""`, C6.0.2).
  - `OPS_CONTACT` exists in `config.py`; B-06a changes its default to `"Dellivery support"` (no phone number). It is the customer-facing support contact used by the abuse-close template. B-06a documents it as a host env var in `docs/DEPLOY.md`.
- **New, added by B-06a:** `POLL_ENABLED` (false), `WEBHOOK_SECRET` (""), `PHONE_HMAC_SECRET` ("").
- **New, added by B-08 (v2.4):** `CONSOLE_USER` (""), `CONSOLE_PASSWORD` (""), `AUTH_FAIL_MAX` (10), `AUTH_FAIL_WINDOW_S` (60), `AUTH_TRUSTED_PROXY_HOPS` (0; Render: 1), `ENABLE_API_DOCS` (false) (C6.0). Not a `Settings` field but read by uvicorn in the Dockerfile: `FORWARDED_ALLOW_IPS` (default `127.0.0.1`; Render: `*`).
- **New, added by B-04:**

  | Setting | Default | Covers |
  |---|---|---|
  | `WRITE_DEADLINE_S` | 25 | one `execute` |
  | `TMS_WRITE_ATTEMPT_TIMEOUT_S` | 5 | one write attempt |
  | `READBACK_RESERVE_S` | 5 | time kept for the read-back |
  | `TMS_READ_DEADLINE_S` | 8 | all reads of one message turn, or one read call by default |
  | `START_DEADLINE_S` | 20 | the start route's reads |

- **Added by B-10 (built, v2.3):**

  | Setting | Default | Covers |
  |---|---|---|
  | `CONSOLE_LOCK_WAIT_S` | 10 | takeover, hand-back, ops send: conversation-lock wait (C6.1) |
  | `SLA_FIRST_CONTACT_MIN` | 30 | first-contact SLA (C6.3.1) |
  | `SLA_RESOLVE_MIN` | 120 | resolve SLA (C6.3.1) |
  | `RTO_COST_INR` | 175 | COD + RTO cost at risk (C6.3.1), metrics assumptions |
  | `MESSAGE_COST_INR` | 0.0 | `cost.messaging_inr` per agent message (C6.8) |
  | `SSE_POLL_S` | 0.5 | stream poll interval (C7.1) |
  | `SSE_LOOKBACK_S` | 60 | look-back window (C7.1) |
  | `SSE_HEARTBEAT_S` | 15 | `: ping` interval (C7.1) |
  | `TICK_INTERVAL_S` | 60 | the scheduler's `tick` job (C3.11, C-07) |
  | `CSRF_TRUSTED_ORIGINS` | "" | extra origins for the console CSRF Origin check; local dev proxy only, empty in production (C6.1) |

- **Added by B-11 (built, v2.5):**

  | Setting | Default | Covers |
  |---|---|---|
  | `ENABLE_DEMO` | false | every `/api/demo/*` route (404 when false, C8); with `TMS_API_KEY` it also turns on the retry job and `tick` (C3.11) |
  | `DEMO_BUDGET_PER_MIN` | 20 (was 12, v2.5.2) | demo TMS requests per rolling 60 s, per process (C8) |
  | `DEMO_MIN_INTERVAL_S` | 20 | at most one demo create per this many seconds (C8.2) |
  | `FRONTEND_DIR` | "" | directory of the static export (`frontend/out`) FastAPI serves at `/`; empty = not served (tests, local API-only). The Docker image sets `/app/frontend/out` (C3.11) |

- **LLM (C-08, documented in v2.5):** `LLM_PROVIDER` (`none`; `gemini` turns the extraction fallback on, and only together with `GEMINI_API_KEY`), `LLM_MODEL` (default **`gemini-3.5-flash-lite`**; Google answers 404 for `gemini-2.5-flash-lite` on new keys), `LLM_TIMEOUT_S` (new, default **4.5** s; `app.llm.extract` clamps it at 5 s so the call stays inside the D10 turn budget), `GEMINI_API_KEY` (secret).
- **Added by B-16 (built, v2.2):** `AUTOSTART_ENABLED` (false), `AUTOSTART_MAX_AGE_MIN` (720), `AUTOSTART_INTERVAL_S` (60), `AUTOSTART_BATCH` (5). See C2.7.
- **Added by B-05 (built, v1.3):**

  | Setting | Default | Covers |
  |---|---|---|
  | `EVAL_KEY_RETRY_WINDOW_MIN` | 60 | D9 window for organiser keys in the retry job |
  | `WRITEBACK_RETRY_MAX` | 5 | retry-job runs per op before `max_retries` (C2.4) |
  | `RETRY_INTERVAL_S` | 30 | retry job interval |
  | `RETRY_BATCH` | 10 | ops per retry pass |
  | `TMS_WRITE_HEADROOM` | 8 | limiter slots only writes and the write path's reads may use (C2.3) |
  | `TMS_OPTIONAL_HEADROOM` | 16 | slots optional reads (polling, the start's shipment read) leave free |
  | `PINCODE_CACHE_TTL_S` | 3600 | pincode answer cache per key |
  | `POLL_MAX_PAGES` | 5 | feed pages per poll cycle |
  | `POLL_IDLE_INTERVAL_S` | 300 | once caught up, a poll cycle runs at most this often |
  | `CONVERSATION_LOCK_WAIT_S` | 60 | the message route's bounded wait for the conversation lock (C4.4) |

### C3.10 Requesting a model change
1. The requesting agent lists the change under "Requests" in its report: the table, the field, its type and default, who writes and who reads it, and why.
2. The lead routes it to backend-engineer, who changes `models.py` in the next task in the `models.py` sequence (PLAN §4), with a test, and updates this section.
3. Changes are additive where possible.
4. `create_all` never alters an existing table, so **any** model change needs the DB-reset step of `docs/DEPLOY.md` (B-06a) on the next deploy. Tests always use a fresh temp DB.
5. Other agents never edit `models.py`.

### C3.11 App, health and schema check (B-06a, extended by B-04; exist)
- `app.main.create_app(cfg: Settings | None = None) -> FastAPI` builds the app; `app.main.app = create_app()` is what uvicorn serves. Tests build their own app with a `Settings` object.
- `app.state.settings`: the `Settings` the app was built with. The eval flag gate reads `request.app.state.settings.enable_eval_hooks` per request.
- `app.state.scheduler`: the APScheduler `BackgroundScheduler`; jobs are registered at startup (`poll` only when `POLL_ENABLED` and `TMS_API_KEY`; `retry` when the eval hooks or polling are on, `app.main.retry_active`), and it starts only if it has jobs.
- **Demo (v2.5, B-11):** `app.main.demo_active(cfg)` = `ENABLE_DEMO` and `TMS_API_KEY` set. `retry_active(cfg)` = eval hooks, polling, auto-start **or `demo_active`**, so a demo-only deploy (hooks, polling and auto-start off) still resumes demo write-backs and sends reminders (`tick_active` = `retry_active`, unchanged). `ENABLE_DEMO` without the key turns nothing on (the demo routes answer 503 `demo_not_configured`).
- **Static frontend (v2.5, B-11).** When `FRONTEND_DIR` names a directory containing `index.html`, it is mounted at `/` with Starlette `StaticFiles(html=True)` **after** every API route and `/health`, so those always take precedence. The export uses `trailingSlash: true`: `/console/` serves `console/index.html`, `/console/?c=<id>` the same file (query parameters are for the client), `/console` redirects to `/console/`, and a missing file is the export's `404.html` with status 404. Paths under `/api/` and the exact path `/health` are never answered from the export: an unknown `/api/...` path stays 404 `{"detail":"Not Found"}` (with credentials; 401 without, C6.0). The mount sits inside `ConsoleAuthMiddleware` like everything else: **every page and asset needs Basic credentials, the customer chat page (`/chat/`) included** (C6.0 lists the static frontend as protected; the chat page calls `/api/demo/*`, which needs the same credentials anyway). The C6.0.3 security headers apply, `Permissions-Policy: microphone=(self)` included. When `FRONTEND_DIR` is empty or has no `index.html`, nothing is mounted (a warning is logged when it is set but unusable) and `/` is 404 with credentials.
- **Tick (v2.3, B-10):** a `tick` job (`max_instances=1`, `coalesce=True`, every `TICK_INTERVAL_S` = 60 s) runs `app.agent.orchestrator.tick(session)` in a `session_scope()`; an exception is logged with an error id, type and frames (C4.2) and the job carries on. It is registered whenever the scheduler runs, i.e. `app.main.tick_active(cfg)` = `retry_active(cfg)` (eval hooks, polling or auto-start): not gated on `POLL_ENABLED` alone, so eval and web conversations both get reminders. (B-11: if the demo can run with none of those on, extend `retry_active` for `ENABLE_DEMO`; demo writes need the retry job too.)
- **Polling (B-05):** the `poll` job keeps a `app.ingest.poller.PollState` cursor across cycles and calls `poll_once(session, client, *, state, max_pages=POLL_MAX_PAGES, headroom=TMS_OPTIONAL_HEADROOM)`: every request is `status=open`; catch-up from page 1 at most `max_pages` per cycle; once caught up, each cycle starts one page before the last page seen (fresh NDRs are appended to the last page; a feed that shrank moves the cursor back by its `total`); upserts dedupe by `ndr_id`; a page request that cannot leave the optional headroom free ends the cycle with no request (`skipped_budget`). Once caught up, a cycle runs at most every `POLL_IDLE_INTERVAL_S`. The client is `get_client(TMS_API_KEY)`, sharing the key's limiter.
- **Auto-start (B-16, v2.2):** with `app.main.autostart_active(cfg)` the poll job passes `on_new=AutoStarter.on_new` to `poll_once`, and an `autostart` job runs `AutoStarter.sweep` every `AUTOSTART_INTERVAL_S` (C2.7). `register_jobs(scheduler, cfg, started_at=None)` records the service start used by both. `poll_once` tallies string results of `on_new` in `stats["on_new"]`.
- **v2.5:** `/health` also has `"demo": bool` (`demo_active`) and `"frontend": bool` (the static export is mounted); `"llm"` reports the **effective** provider, `"gemini"` only when `app.llm.extract.enabled()` (provider `gemini` **and** `GEMINI_API_KEY` set), else `"none"` (was the raw `LLM_PROVIDER` value).
- `GET /health` → `{"ok": true, "eval_hooks": bool, "llm": str, "poll": bool, "autostart": bool (v2.2), "tick": bool (v2.3, `tick_active`), "orchestrator": "real" | "missing", "console_auth": bool (v2.4, C6.0), "webhook": bool (v2.4, mounted, C6.0.1), "commit": str (v2.4, R-00c F9)}`. `"commit"` is Render's built-in `RENDER_GIT_COMMIT` cut to 7 characters, or `"unknown"` when that variable is unset (local, tests); `.git` is never read at runtime. `"poll"` is true only when polling is active; **changed in v1.3:** `"orchestrator"` is `"missing"` (was `"stand-in"`) when the module does not exist, which can only happen with the hooks off (C1).
- Startup: `init_db()`, the PII log filter, `app.db.verify_schema()`, then the orchestrator check (C1; fails with the hooks on and no orchestrator). `app.db.missing_schema(bind=None) -> list[str]` returns the `table` or `table.column` names the models define but the database lacks (names only, never values); `verify_schema` logs each and raises `app.db.SchemaMismatch` (a `RuntimeError`), so a model change deployed without the DB reset fails startup and the host keeps the previous deploy (`docs/DEPLOY.md` section 6).
- The eval router is always mounted; its dependency answers 404 unless the flag is on (C4.2 option b). The webhook router is mounted only with a `WEBHOOK_SECRET` of at least 16 characters (`app.api.webhooks.webhook_enabled`; v2.4, C6.0.1). `autostart_active` counts the webhook as an ingest source by the same rule.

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
  - Only `type(e).__name__`, the route and the conversation id are logged, never `str(e)`. **Since v1.3 (M1)** the error line also has an `error_id` (12 lower-case hex characters, **the first always a letter a–f** since v2.4, e.g. `e3b0c44298fc`, so the PII log filter's 5-digit rule never masks it; `app.errlog.new_error_id`) and frame summaries (`file.py:line:function`, innermost 8, `app.errlog.describe`), never messages, arguments or locals. The outbox and the scheduler jobs log unexpected errors the same way.
  - Scheduler jobs (poll, retry, autostart, tick; B-06a, B-05, B-16, B-10) follow the same logging rule.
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
2. `ndr = client.get_ndr(awb, deadline=start_deadline, conditional_headroom=True)`. It may use the whole 20 s, including limiter waits and retries. Since v1.3.1 it keeps the write headroom only while a write is queued on the key (C2.3). **v2.3 (B-10 fix, hooks + chaos seed 31):** when a whole round of the client's retries failed on 5xx or network errors only (not 429, a 4xx, an unreadable 2xx, a deadline or a skipped request) and at least 1 s of the start deadline is left, the route makes **one more round** (`app.api.eval.START_NDR_ROUNDS` = 2). A burst of random 5xx is then not a 503; the extra requests happen only after a fully failed round.
3. `tms_shipment = client.get_shipment(awb, deadline=start_deadline, headroom=TMS_OPTIONAL_HEADROOM, wait=False)`, on whatever time remains. This read is best effort and optional (v1.3): if it fails, no time remains or the key's budget is not there, the start continues with `tms_shipment=None`, passes `tms_state_unknown=True` (C1.1), and a `tms_read_failed` event is added (`skipped: "rate_budget"` when skipped for budget).
4. In one `session_scope()`:
   - `upsert_ndr(s, tenant, ndr, source="eval")`, which is idempotent;
   - if `tms_shipment` is present, copy its `status` into `Shipment.tms_status`;
   - `start_conversation(s, shipment, channel="eval", tms_api_key=key, tms_shipment=tms_shipment[, tms_state_unknown=True])`.
   - **Simultaneous starts on a new AWB (v1.3, R-04 F7):** if the `Shipment` insert hits the (tenant, AWB) unique constraint because another start inserted it first, the scope rolls back and step 4 runs once more, finding that row. Both starts return 200.
5. Respond **200** `{"conversation_id": "<uuid4>", "messages": [{"text": ...}, ...]}`.

A start uses 2 TMS requests plus any retries, and makes no writes.

| Case | Status | Body |
|---|---|---|
| Success | 200 | `{"conversation_id", "messages"}` |
| Flag off | 404 | `{"detail":"Not Found"}` |
| Malformed body | 422 | `{"detail":"invalid_request"}` |
| The TMS has no NDR for this AWB under this key (`get_ndr` → 404) | 404 | `{"detail":"ndr_not_found"}` |
| The TMS rejects the key (401/403 on `get_ndr`) | 400 | `{"detail":"tms_key_rejected"}` |
| TMS unavailable on `get_ndr` (5xx, 429, network, until the 20 s start deadline runs out or the client's retries are exhausted, whichever is first; for 5xx/network, two rounds of retries since v2.3) | 503 | `{"detail":"tms_unavailable"}`, header `Retry-After: 5`. Nothing is persisted, so retrying the start is safe |
| **Changed in v1.3 (silent-failure M5):** a 2xx `get_ndr` body that fails the adapter's shape check (`TmsError.shape`) | 502 | `{"detail":"tms_error"}`, logged at error level (was 503) |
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
2. Acquire `conversation_lock(id, timeout=CONVERSATION_LOCK_WAIT_S)` (60 s; bounded since v1.3, L3). If it is not acquired in time: 503 (table below), nothing processed.
3. Open a `session_scope()`, load the conversation **in that session**, take `client_for_conversation(conv)`, call `handle_customer_message(...)`, commit.
4. Release the lock.
5. Respond **200** `{"messages": [{"text": ...}, ...]}`. The list may be empty.

| Case | Status | Body |
|---|---|---|
| Success, including terminal, paused and opted-out conversations | 200 | `{"messages": [...]}` |
| Flag off | 404 | `{"detail":"Not Found"}` |
| Unknown or non-eval id | 404 | `{"detail":"conversation_not_found"}` |
| Malformed body | 422 | `{"detail":"invalid_request"}` |
| **New in v1.3 (L3):** another message to this conversation still holds the lock after `CONVERSATION_LOCK_WAIT_S` | 503 | `{"detail":"conversation_busy"}`, header `Retry-After: 5`. The message was not processed or stored; resending it is safe. **v2.3:** only the acquisition of the conversation lock gives this; a shipment-lock wait inside the turn ends in an honest `unconfirmed` reply with 200 (C1.2 step 3), and any other exception inside the turn is 500 |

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
  - **waiting for the per-conversation lock**, which only happens when the organisers send concurrent messages to one conversation: each queued message adds the bound of the one ahead of it, up to `CONVERSATION_LOCK_WAIT_S` (60 s), after which it gets 503 `conversation_busy` (v1.3);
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
- **Resumable under the same key.** Only the retry job (B-05, within the D9 cap; built in v1.3) resumes the op, through `outbox.resume` (plus the one-time retry offer after a not-sent result, C1.3 rule 14). It uses the op's stored Idempotency-Key and `ndr_id` (C3.4), so a write that did land is replayed (200 + `idempotent-replay: true`) or verified, never booked twice.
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
| `app.agent.orchestrator.start_conversation`, `handle_customer_message`, `tick` | functions | C-05a (`tick` body C-07); seam `app.api.eval._orchestrator`, `load_orchestrator`, `orchestrator_kind` (B-04, B-05); the B-04 stand-in was deleted by B-05 |
| `start_conversation(..., tms_state_unknown=False)`; `app.api.eval.accepts_kw` | C1.1 keyword, transition check | B-fix4 (consumer C-05a/b) |
| `app.locks.conversation_lock`, `shipment_lock` (both with `timeout`), `LockBusy` | locks | B-04 (built; `outbox.shipment_lock` is gone) |
| `app.tms.client.get_client`, `client_for_conversation`, `set_client_builder`, `Deadline`; `RateLimiter.acquire(timeout=)`; `TmsError.deadline_exceeded`; `deadline=` on reads, `write` and `outbox.execute`; the httpx `Timeout` split | client | B-04 |
| `WritebackResult` status `unconfirmed`; event `writeback_unconfirmed`; the C1.2 execute order (shipment lock, `populate_existing`) | outbox | B-04 |
| `app/api/eval.py` routes (C4) with the scoped 422 rule and the flag gate; `/health` `"orchestrator"` key | API | B-04 |
| mock `HANG_WRITE_RATE`, `HANG_S`, `HANG_RELEASE` ("commit then hang"), `FORCE_429_RETRY_AFTER` | mock | B-04 |
| settings `WRITE_DEADLINE_S`, `TMS_WRITE_ATTEMPT_TIMEOUT_S`, `READBACK_RESERVE_S`, `TMS_READ_DEADLINE_S`, `START_DEADLINE_S` | config | B-04 |
| `UTCDateTime`, `ensure_utc`; `OptOut` (tenant, AWB) shape; `WritebackOp.executions`, `next_retry_at`; settings `POLL_ENABLED`, `WEBHOOK_SECRET`, `PHONE_HMAC_SECRET` | models, config | B-06a |
| `db.py`: engine `hide_parameters=True`, SQLite `connect_args` `timeout=30` | db | B-06a |
| `outbox.resume`, `retry_failed`, `due_ops`, `give_up`, `update_conversation`, `reconcile_conversations`, `LOCK_BUSY`, `WriteLanded`, `READBACK_MAX_RETRIES`; the `next_retry_at` scheduling and give-up rules; event `writeback_gave_up` | outbox, retry job | B-05 (built) |
| `RateLimiter.acquire(headroom=)`, `try_acquire`, `free`; `send(headroom=, wait=, max_retries=, between_attempts=)`; `TmsError.shape`, `budget_skipped`; pincode cache; `PollState`, `poll_once(state=, headroom=)`; `app.main.retry_active`, `check_orchestrator`; `app.errlog` | client, poller, app | B-05 / B-fix4 |
| `outbox.cancel_unsent`, `NOT_SENT`, `is_unsent`, `CANCEL_LOCK_TIMEOUT_S`; event `writeback_cancelled`; the `apply_retry_success` hook call in `update_conversation`; `RateLimiter.pause`, `paused_until`, `write_waiters`, `acquire(conditional=)`; `RATE_LIMIT_PAUSE_MAX_S`; `send`/`get_ndr(conditional_headroom=)` | outbox, client | R-04 N1–N3 fix round (v1.3.1); consumer of `cancel_unsent`, provider of `apply_retry_success(session, conv, op)`: the orchestrator |
| settings `EVAL_KEY_RETRY_WINDOW_MIN`, `WRITEBACK_RETRY_MAX`, `RETRY_INTERVAL_S`, `RETRY_BATCH`, `TMS_WRITE_HEADROOM`, `TMS_OPTIONAL_HEADROOM`, `PINCODE_CACHE_TTL_S`, `POLL_MAX_PAGES`, `POLL_IDLE_INTERVAL_S`, `CONVERSATION_LOCK_WAIT_S` | config | B-05 / B-fix4 |
| Event types `conversation_started`, `intent`, `slot_checked`, `pincode_checked`, `confirm_back`, `handoff`, `opt_out`, `conversation_closed`, `guard_blocked` | events | C-05a/b |
| Event type `reminder` | event | C-07 |
| Event type `tms_read_failed` | event | B-04, C-05a |
| Event types `takeover`, `hand_back`, `ops_message`; `guard_blocked` keys `source`, `by` | events | B-10 |
| `reconcile_conversations(..., exclude=)`, `outbox._RESUMING`, `VIA_RETRY`, `RETRY_APPLIED`; event `retry_applied` (outbox fallback), detail key `via` | outbox | R-04 N3 follow-up (v1.3.2, built) |
| `app/api/console.py` (C6, C7), `app.api.auth.console_user` (v2.1; was `require_console_user`), `app.api.views.mask_*` | API | B-10 (built, v2.3) |
| `app.metrics.compute`; `app.api.views.Masker`; `app.api.console.demo_marker`, `is_demo_conversation`, `poll_changes`, `Tail`, `start_at_current`, `_hand_back_hook` (test seam); `app.main.tick_active`, the `tick` job; setting `TICK_INTERVAL_S`; `/health` `"tick"` | API / app | B-10 (built, v2.3) |
| handoff reason `address_unclear`; `reminder.pending_dropped`; `handoff_resumed.reason` `no_reply`; `no_reply` handoff `soft: true` | events | C-07 / conversation side (v2.3) |
| `app.api.auth.ConsoleAuthMiddleware` (deny-by-default, C6.0, v2.1) | API | B-08 |
| `app/api/demo.py` (C8), `app.api.demo.is_demo_conversation` (v2.1), `app.writeback.chaos.lost_response_rate` (v2.1, outbox-side chaos) | API / outbox | B-11 |
| `app.writeback.chaos.set_lost_response_rate`, `applies`, `drop`; `app.ingest.service.is_demo_conversation`; `app.main.demo_active`; C8.6 route; event key `chaos_lost_response`; settings `FRONTEND_DIR`, `LLM_TIMEOUT_S`; `/health` `"demo"`, `"frontend"` | API / outbox / app | B-11 (built, v2.5) |
| `app.agent.orchestrator.remind_now(session, conv, now, *, ignore_quiet_hours) -> bool` (C1.1, v2.5) | orchestrator | C-09 (consumer: B-11's C8.6) |
| `app.agent.orchestrator.on_hand_back(session, conv, *, now=None) -> None` (C6.7.1, v2.1); event `hand_back_applied`; `handoff_resumed.reason`; `intent.address_note` | orchestrator | C-05b (built) |
| `outbox.RETRY_HOOK_FAILED`, `RETRY_HOOK_MAX_FAILURES`, `_hook_failures`; event `retry_hook_failed` (C1.2, v2.1) | outbox | R-06 F8 (built) |
| settings `CONSOLE_USER`, `CONSOLE_PASSWORD`, `ENABLE_API_DOCS`, `AUTH_FAIL_MAX`, `AUTH_FAIL_WINDOW_S`, `AUTH_TRUSTED_PROXY_HOPS` (B-08, built v2.4); `/health` `"webhook"` (B-08); `CONSOLE_LOCK_WAIT_S`, `SLA_FIRST_CONTACT_MIN`, `SLA_RESOLVE_MIN`, `RTO_COST_INR`, `MESSAGE_COST_INR`, `SSE_POLL_S`, `SSE_LOOKBACK_S` (60), `SSE_HEARTBEAT_S` (B-10); `ENABLE_DEMO`, `DEMO_MIN_INTERVAL_S`, `DEMO_BUDGET_PER_MIN` (B-11); `/health` `"console_auth"` (B-08) | config | as listed |
| `app.ingest.autostart` (`AutoStarter`, `on_new`, `sweep`, `already_started`, `marker`, `is_demo_shipment`, `CLOCK_SKEW_S`); `app.main.autostart_active`, `make_autostarter`, the `autostart` job; event `auto_start`; settings `AUTOSTART_ENABLED`, `AUTOSTART_MAX_AGE_MIN`, `AUTOSTART_INTERVAL_S`, `AUTOSTART_BATCH`; `/health` `"autostart"`; `poll_once` `stats["on_new"]` | ingest, app | B-16 (built, v2.2) |
| `TmsClient.stats` `server_errors`, `network_errors`, `last_error_at`, `last_error_status`; `RateLimiter.snapshot()`, `app.tms.client.health_snapshot()` (read-only, over the client cache), `STATS_SINCE`; C6.9 route | client, API | B-13 (built, v2.6) |

Names B-03 added (merged `16096bc`), relied on here (see also C2.6):
- **Client:** `TmsResponse` (`.replayed`); `TmsError.code`, `tms_message`, `attempts`, `uncertain`; `get_ndr_page`; `iter_ndr_pages(..., status=)`; `get_pincode`; `create_sandbox_ndr`.
- **Outbox:** `WritebackResult.replayed`, `WritebackResult.landed`; `writeback_blocked` reason `tms_has_reattempt` with `tms_booking`; `adapter.existing_reattempt` returning `{date, slot, count, source}`; `adapter.ShapeError`, `check_shipment`, `is_write_summary`, `WRITE_SUMMARY_KEYS`.
- **Mock:** `POST /v1/sandbox/ndr`, `FORCE_REPLAY_409` (error code `IDEMPOTENCY_CONFLICT`), `FAIL_READBACK`, `FAIL_NEXT_WRITES`, `GET|POST /v1/_debug/chaos`, `POST /v1/_debug/shipments/{awb}/delivery_failed`.

Existing names on `main` relied on here:
- **B-06a:** `create_app`, `app.state.settings`, `app.state.scheduler`, `/health` `"poll"`, `missing_schema`, `verify_schema`, `SchemaMismatch` (C3.11).
- **Backend:** `key_fingerprint`, `limiter_for`, `RateLimiter`, `TmsClient` (`get_ndr`, `get_shipment`, `pincode_serviceable`, `iter_ndr_pages`, `write`, the `sleep` parameter), `TmsError`, `outbox.execute`, `outbox.idempotency_key`, `WritebackResult`, `upsert_ndr`, `poll_once(on_new=)`, `add_event`, `session_scope`, `init_db`, `utcnow`, the models' fields, settings incl. `OPS_CONTACT`, and the mock's `RATE_LIMIT_PER_MIN`, `CHAOS_500_RATE`, `CHAOS_LOST_WRITE_RATE`, `/v1/sandbox/tenants`, `/v1/_debug/*`.
- **On `main` since `04961fc`:** C-02's `app.safety.pii.phone_hmac`, `mask_pii`, `install_log_filter` and `PiiLogFilter`; `app.safety.guard.check_promise` and `is_stop`. C-01's `app.agent.lang.LANGUAGES`, `UNDETERMINED`, `detect_language`; `app.agent.slots.check`, `format_date_slot`, `to_ist`, `ist_today`.

---

## C6 Console API (B-09; built by B-10, TMS health by B-13)

Router `app/api/console.py` (built by B-10, v2.3), prefix `/api/console`. Consumers: F-02 (inbox, thread, trace, API client), F-03 (takeover, composer, metrics), F-05 (TMS health, COD + RTO cost at risk sort). Status: **v2.1 applies the R-06 findings; v2.3: built as written** (C6.1–C6.8, C7); details the text left open are fixed in C6.10. C6.9 is still 404 (B-13).

### C6.0 Auth (D5 = option A, decided by the user)
**Changed in v2.1 (R-06 F3): auth is enforced by structure, not per route.**
- **One deny-by-default ASGI middleware** (`app.api.auth.ConsoleAuthMiddleware`, new, added by B-08) wraps the whole app, the static frontend mount included. Every request needs valid HTTP Basic credentials **except** this allowlist, which is the only one:
  - `GET` (and `HEAD`) `/health`, exact path;
  - every path under `/api/eval/` (C4; the routes are still 404 when `ENABLE_EVAL_HOOKS` is off);
  - every path under `/api/webhooks/tms/` (gated by `WEBHOOK_SECRET`), **only while the webhook router is mounted**; with it unmounted, that prefix is not allowlisted.
- Everything else is covered: `/api/console/*` (this section), the SSE stream (C7), `/api/demo/*` (C8), the static frontend (`/` and every page or asset), unknown paths (an unknown `/api/console/x` is 401, never a 404 that reveals the route map), and the API docs.
- **API docs:** the app is created with `docs_url=None, redoc_url=None, openapi_url=None` unless `ENABLE_API_DOCS` (new setting, default false, added by B-08) is true. Production leaves it false. When it is true, the docs are behind the middleware like everything else.
- Routes never declare auth themselves. The middleware puts the user name in `request.state.console_user`; routes read it with `Depends(app.api.auth.console_user)` (new, added by B-10 as a reader of that state). If the state is missing, that dependency returns 401 as a second line of defence.
- Credentials come from env: `CONSOLE_USER` and `CONSOLE_PASSWORD` (new settings, added by B-08). They are compared with `secrets.compare_digest` on both parts. They are never logged or echoed, and never written to the DB.
- **Fail closed:** if `CONSOLE_USER` is empty, or `CONSOLE_PASSWORD` is empty or **shorter than 12 characters**, auth counts as not configured, and every protected path returns **503** `{"detail":"console_auth_not_configured"}` (no `WWW-Authenticate`). The routes are never left open by accident.
- **401s are rate-limited per client IP:** after `AUTH_FAIL_MAX` (new setting, default 10) failed attempts from one IP within 60 s, further requests from it to protected paths get **429** `{"detail":"too_many_auth_failures"}` with `Retry-After` (seconds left in the window). **Changed in v2.5.1 (R-05 M2, flagged):** the credentials are checked **first**; a correct `user:password` is let through even while its IP is over the limit, so a shared proxy hop (a wrong `AUTH_TRUSTED_PROXY_HOPS`) can never lock the ops user or the judges out. Passwords are at least 12 characters, so guessing stays infeasible. A blocked IP gets 429 for missing, malformed and wrong credentials, and those are not counted again while it is blocked (its window ends on time). The counter is in memory, per process (D2). The IP is the socket peer as uvicorn reports it; on Render, uvicorn runs with `--proxy-headers --forwarded-allow-ips` set to the host's proxy, so a client cannot choose its IP with a forged `X-Forwarded-For`.
  - **Changed in v2.4 (B-08, flagged): which IP.** The limiter does not use uvicorn's `scope["client"]` (with `--forwarded-allow-ips "*"`, which Render needs because its proxy addresses are not published, uvicorn picks the **leftmost** `X-Forwarded-For` entry, which the client chooses). It uses `app.api.auth.client_ip(scope, AUTH_TRUSTED_PROXY_HOPS)`: with `0` (default, no proxy) the socket peer; with `N >= 1` the N-th `X-Forwarded-For` entry **from the right**, the address our N-th trusted proxy saw connecting; with fewer entries than `N`, the socket peer. Render: `AUTH_TRUSTED_PROXY_HOPS=1`. Entries left of it are never trusted, so a forged header cannot pick another bucket. uvicorn still runs with `--proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS}"` (Render: `*`) for the **scheme** only (C6.1 Origin check, HSTS).
  - **Clarified in v2.4 (B-08, flagged): what counts as a failure.** A request that presents an `Authorization` header with wrong or malformed Basic credentials (or another scheme) counts. A request with **no** `Authorization` header gets the same 401 but is **not** counted: it is the browser's first request before its login prompt, not a guess, and counting it would let ordinary page loads use up the ops user's budget. With the limit reached, every protected request from that IP **without the right credentials** is 429 until the oldest failure leaves the 60 s window (`AUTH_FAIL_WINDOW_S`; v2.5.1: the right password is no longer refused). The counter keeps at most 10 000 IPs.
  - **Hop-count diagnostic (v2.5.1, R-05 M2).** Once per process, on the first request that carries `X-Forwarded-For` (any path, open ones included), the middleware logs at INFO `auth xff_shape entries=<n> trusted_hops=<AUTH_TRUSTED_PROXY_HOPS> chosen_equals_other=<True|False>`: how many entries the header had, and whether the entry the limiter picks equals any other entry. No address is ever logged. How to read it: docs/DEPLOY.md §5.
- Missing or wrong credentials: **401** `{"detail":"unauthorized"}` with `WWW-Authenticate: Basic realm="dellivery-console", charset="UTF-8"`.
- **As built (v2.4, B-08).** `app.api.auth.ConsoleAuthMiddleware(app, settings, webhook_mounted)` is **pure ASGI** (never `BaseHTTPMiddleware`, which would buffer the C7 stream; tested), the innermost middleware. Details:
  - The allow-list applies only to **canonical** paths: a path with `.`/`..` segments, `//`, a backslash or NUL is never allow-listed (so `/api/eval/../../index.html` cannot reach a static mount without credentials). `POST /health` is protected (only `GET`/`HEAD` are open).
  - The middleware first **removes** any `console_user` from the request state, then sets it only after a successful check; nothing a client sends can pre-set it.
  - Credentials: the header value is at most 2 048 bytes; the decoded `user:password` is split at the **first** colon (the password may contain colons; UTF-8). Both parts are SHA-256 hashed, then compared with `secrets.compare_digest`, both always evaluated.
  - The auth rejections (401/429/503) carry `Cache-Control: no-store` and the C6.0.3 headers.
  - `tests/test_api_security.py::test_every_route_is_protected_or_explicitly_allow_listed` builds the app with the hooks, the webhook and the docs on, calls **every route** without credentials and requires each to be either 401 from the middleware or on an explicit list (`GET|HEAD /health`, `POST /api/eval/conversations`, `POST /api/eval/conversations/{conversation_id}/messages`, `POST /api/webhooks/tms/ndr`, `POST /api/webhooks/tms/{secret}/ndr`). A new open route fails it until it is added there on purpose (B-14/C9 voice callbacks, if ever built, extend this list; they never weaken it).
  - Eval hooks (C4) never depend on the console variables: with them unset the hooks still work and only protected paths are 503.
- **Browser flow:** the static pages are behind the same Basic auth, so the browser prompts once per origin and then sends the credentials on every same-origin request, `fetch` and `EventSource` included. The frontend has **no login form** and stores no credentials. `fetch` uses `credentials: "same-origin"` (the default).
- **The authenticated user name is the ops identity.** It is used as `taken_over_by`, the `by` of `takeover`/`hand_back`/`guard_blocked` events, and the author of ops messages (see C6.5). The user name is an ops label, never customer PII.
- `/health` gains `"console_auth": bool` (true when auth is configured by the rule above; additive change to C3.11, B-08) and, in v2.4, `"webhook": bool` (C6.0.1).
- Who builds it: B-08 (the middleware and its tests, card AC5; **built in v2.4**). B-10 builds the routes with `Depends(app.api.auth.console_user)`. **As built (v2.3):** `console_user` returns `request.state.console_user` and answers 401 `unauthorized` (with `WWW-Authenticate`) when it is missing (second line of defence). `tests/test_api_console.py::test_every_console_route_depends_on_console_user` checks that every `/api/console` route depends on it.
- **B-08 acceptance criteria added by R-06 (for the planner to copy into PLAN):** with auth configured and no credentials, each of `/docs`, `/openapi.json`, `/`, one static asset (e.g. a file under `/_next/`) and an unknown `/api/console/x` returns 401; with `ENABLE_API_DOCS` false, `/docs` and `/openapi.json` with valid credentials return 404; a 9-character `CONSOLE_PASSWORD` gives 503 `console_auth_not_configured`; `GET /health`, `/api/eval/*` and (when mounted) `/api/webhooks/tms/*` need no credentials, and `/api/webhooks/tms/*` needs them when the router is not mounted; the 11th failed attempt from one IP within 60 s gets 429 `too_many_auth_failures`.

### C6.0.1 Webhook secret (B-08, v2.4)
The TMS registers a webhook by URL only (`POST /v1/webhooks {"url"}`, HANDOFF §5; no signing), so the secret travels in the URL. Router `app.api.webhooks`, prefix `/api/webhooks/tms`, mounted only when `webhook_enabled(cfg)`: `WEBHOOK_SECRET` set and **at least 16 characters** (shorter counts as unset, logged as a warning at startup; fail closed). Generate it URL-safe, e.g. `secrets.token_urlsafe(32)`.
- `POST /api/webhooks/tms/{secret}/ndr` (the form B-15 registers), or `POST /api/webhooks/tms/ndr` with header `X-Webhook-Secret: <secret>`.
- The secret is compared in constant time (SHA-256 + `compare_digest`) **before the body is read**. Missing or wrong: **404** `{"detail":"Not Found"}`, the same as an unknown route; nothing is parsed or stored.
- With the right secret: body at most 256 KiB (else 413 `payload_too_large`); not JSON, neither an object nor `{"data": {...}}`, or (v2.6.5) an object that is not an NDR (no `awb`, `ndr_id` or readable `attempted_at`, or a field of the wrong shape): 422 `{"detail":"invalid_payload"}` (input never echoed); otherwise `upsert_ndr(..., source="webhook")` for the tenant `key_fingerprint(TMS_API_KEY or "default")` and **200** `{"ok": true, "awb": str, "new": bool}`; an exception is 500 `{"detail":"internal_error","error_id"}`, logged by type and frames only.
- The secret never appears in logs: `app.api.webhooks.WebhookSecretRedactor` is installed on the root and uvicorn handlers (with the PII filter) and turns `/api/webhooks/tms/<secret>/...` into `/api/webhooks/tms/[REDACTED]/...` in access lines. Render's own request log is outside our control (see the B-08 report). The whole prefix is allow-listed in C6.0 only while the router is mounted; unmounted, it needs console credentials like any path.
- Out of scope here: registration (B-15) and calling `AutoStarter.on_new` from the route (C2.7; the `autostart` sweep picks webhook-ingested NDRs up meanwhile).

### C6.0.2 CORS (B-08, v2.4)
`CORS_ORIGINS` default is **empty**: no `CORSMiddleware` at all, so a foreign origin never gets `Access-Control-Allow-Origin` (the console, its API and the static export are one origin, D2). When set, it is a comma-separated list of exact origins; a `*` entry is **dropped** (warning logged), never honoured. `allow_credentials` is always **false**, methods `GET`, `POST`, headers `Content-Type`, `X-Console`. CORS sits outside the auth middleware, so a preflight is answered without credentials; it grants nothing by itself (the actual request still needs Basic credentials and passes C6.1 CSRF). Production leaves it empty.

### C6.0.3 Security headers (B-08, v2.4)
`app.api.auth.SecurityHeadersMiddleware` (pure ASGI, outermost) adds to every HTTP response, unless the route already set the header: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Content-Security-Policy: frame-ancestors 'none'; base-uri 'self'; object-src 'none'` (no `script-src`, so the static export's inline scripts keep working), `Cross-Origin-Opener-Policy: same-origin`, `Permissions-Policy: microphone=(self), camera=(), geolocation=()` (R-00c F12: the microphone stays allowed for our own origin, never `microphone=()`); `Strict-Transport-Security: max-age=31536000` when the scheme is `https` (via the proxy headers); and `Cache-Control: no-store` on `/api/*` responses that set none (the C7 stream keeps its own `Cache-Control`). The browser voice (F-06) keeps the microphone through `microphone=(self)`.

### C6.1 Common rules
- **JSON:** UTF-8, `Content-Type: application/json`. Datetimes are ISO 8601 **UTC with `Z`** (e.g. `"2026-12-23T04:15:00Z"`). The frontend converts them to IST for display. Dates without a time (slots) are IST calendar dates `"YYYY-MM-DD"` (C3.4).
- **Never in any response:** `tms_api_key` (C2.4), any `Authorization` value or credential, a full 10-digit phone number, a full address line or landmark, a full pincode, `context_json` (orchestrator-private, C3.6) or raw `response_json`. Responses are built from explicit view functions, never by dumping model rows.
- **Masking (one helper, `app.api.views.mask_*`, new, added by B-10):**
  - phone: `"••••••" + last 4 digits`, e.g. `"••••••0000"`;
  - `line1`, `landmark`, `courier_remark`, every message `text`, `last_error`, and every free-text string inside event `detail`: `app.safety.pii.mask_pii(text, known).text`, where `known` comes from the shipment (name, phone, line1, pincode). The result has tokens like `[ADDR_1]`, `[HOUSE_1]`, `[PIN_1]`, `[PHONE_1]`, `[NAME_1]`, `[NUM_1]`;
  - pincode fields: the first 3 digits + `"***"`, e.g. `"560***"`;
  - customer name: initials only (`"D. C."`);
  - city, brand, AWB, reason code, amounts, slots, dates, idempotency keys and op ids are shown as they are.
- **Tenant:** `tenant` is the key fingerprint (C2.1, 12 hex characters), never a key. Eval conversations are one tenant per organiser key.
- **Read-only eval conversations:** a conversation with `channel == "eval"` (organiser traffic) can be viewed, but takeover, hand-back and ops send return **409** `eval_conversation_read_only`. A takeover would silence the organisers' hook replies (C1.3 rule 9).
- **Locks:** takeover, hand-back and ops send take `conversation_lock(id, timeout=CONSOLE_LOCK_WAIT_S)` (new setting, default 10 s, added by B-10), then load the conversation fresh in their session. If the lock is still busy, they return 503 `conversation_busy` with `Retry-After: 5` and change nothing. Reads take no lock.
- **Cursor:** every list response carries `"cursor"`, the C7 stream position at the time of the read. The client opens the stream with `?after=<cursor>` so it misses nothing between the read and the stream.
- **CSRF (new in v2.1, R-06 F4).** Every state-changing route, i.e. every non-`GET`/`HEAD` route under `/api/console/` and `/api/demo/` (takeover, hand-back, ops send, demo create, play-customer, chaos), returns **403** `{"detail":"csrf_rejected"}` and changes nothing when any of these holds:
  - the `Sec-Fetch-Site` header is present and is not `same-origin`;
  - the `Origin` header is present and does not equal the request's own origin (scheme, host and port the server was reached on, as seen through the proxy headers of C6.0);
  - `Content-Type` is not `application/json` (parameters such as `; charset=utf-8` are allowed);
  - the header `X-Console: 1` is missing.

  **Origin behind a proxy (v2.3, F-02 request).** "The request's own origin" is `request.url` as uvicorn sees it: the scheme comes from `X-Forwarded-Proto` (uvicorn `--proxy-headers`, trusted only from `--forwarded-allow-ips`), the host and port from the `Host` header the proxy forwards. Production (one origin, Render's proxy keeps `Host`) is strict: no other origin is ever accepted. A **local dev proxy that rewrites `Host`** (e.g. the Next dev server on `:3000` forwarding `/api` to uvicorn on `:8000`) makes the browser's `Origin: http://localhost:3000` differ from the request's origin. For that case only, the setting `CSRF_TRUSTED_ORIGINS` (new, comma-separated, default empty, added by B-10) lists extra origins the check accepts, compared by scheme, host and port (default ports filled in), e.g. `CSRF_TRUSTED_ORIGINS=http://localhost:3000`. Production leaves it empty. `Sec-Fetch-Site` is unaffected (the page and its `fetch` share the dev origin, so the browser sends `same-origin`), and the `Content-Type` and `X-Console` checks always apply.

  So takeover and hand-back now take the JSON body `{}`, not an empty body. The check runs after auth (401/429/503 first) and, for `/api/demo/*`, after the `ENABLE_DEMO` 404, before the body is read. The custom header and the JSON content type cannot be sent cross-origin without a CORS preflight, and `CORS_ORIGINS` stays empty in production (one origin, D2), so no preflight is granted. The frontend's API client sends `X-Console: 1` and `Content-Type: application/json` on every non-GET request (F-02/F-03). B-10 (console) and B-11 (demo) each test all four rejections plus one accepted request.

### C6.2 Errors
Every error body is `{"detail": "<code>"}`, plus the extra keys listed. Input is never echoed: the console router overrides FastAPI's 422 body, as C4.2 does for the eval routes.

| Status | `detail` | Extra keys | When |
|---|---|---|---|
| 400 | `invalid_filter` | `param` | an unknown filter value, sort key or cursor |
| 401 | `unauthorized` | — | Basic credentials missing or wrong (header `WWW-Authenticate`); also any unknown path without credentials (C6.0) |
| 403 | `csrf_rejected` | — | a state-changing request failed a C6.1 CSRF check (`Sec-Fetch-Site`, `Origin`, `Content-Type`, `X-Console`) |
| 404 | `conversation_not_found` | — | unknown id, or not a uuid |
| 404 | `Not Found` | — | an unknown route, **with** valid credentials (without them it is 401) |
| 409 | `eval_conversation_read_only` | — | takeover, hand-back or send on an `eval` conversation |
| 409 | `conversation_closed` | — | takeover or send on a `CLOSED` conversation |
| 409 | `opted_out` | — | ops send when an `OptOut` row exists for (tenant, AWB) (C3.7, F14) |
| 409 | `not_taken_over` | — | ops send or hand-back while `agent_paused` is false |
| 409 | `taken_over_by_other` | `taken_over_by` | takeover, hand-back or send while another user holds the takeover |
| 422 | `invalid_request` | — | body not a JSON object, missing or empty `text`, `text` over 2,000 characters |
| 422 | `promise_blocked` | `reasons` (list of strings) | the promise guard blocked ops text (F14, C6.5) |
| 429 | `too_many_auth_failures` | — | more than `AUTH_FAIL_MAX` failed logins from this IP in 60 s (C6.0); header `Retry-After` |
| 500 | `internal_error` | `error_id` (12 hex, first a letter a–f, C4.2) | unexpected exception; logged as C4.2 (type, frames, error id; never the body) |
| 503 | `conversation_busy` | — | conversation lock not acquired in `CONSOLE_LOCK_WAIT_S`; header `Retry-After: 5` |
| 503 | `console_auth_not_configured` | — | `CONSOLE_USER` is empty, or `CONSOLE_PASSWORD` is empty or shorter than 12 characters (C6.0) |

Example:
```json
{"detail": "promise_blocked", "reasons": ["discount"]}
```

### C6.3 Inbox: `GET /api/console/conversations`
**Auth:** Basic. **Query parameters** (all optional; list-valued ones take comma-separated values; an unknown value is 400 `invalid_filter`):

| Param | Values | Meaning |
|---|---|---|
| `state` | C3.2 states | `state IN (...)` |
| `outcome` | C3.2 outcomes, plus `none` for null | `outcome IN (...)` |
| `reason` | reason codes (`CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `CUSTOMER_REFUSED`, `COD_NOT_READY`) | `reason_code IN (...)` |
| `language` | `en`, `hi`, `hinglish`, `ta` | `Conversation.language IN (...)` |
| `brand` | brand names | `brand IN (...)` |
| `channel` | `eval`, `web` | `channel IN (...)` |
| `tenant` | fingerprints | `Shipment.tenant IN (...)` |
| `needs_human` | `true`, `false` | `state == "HANDOFF" and not agent_paused` |
| `taken_over` | `true`, `false` | `agent_paused` |
| `sla_breach` | `true`, `false` | `sla.breached` (C6.3.1) |
| `awb` | prefix, 1–64 of `[A-Za-z0-9_-]` | `awb` starts with it |
| `sort` | `last_activity` (default), `created_at`, `cod_and_rto_cost_at_risk_inr`, `sla_due` | see below |
| `order` | `desc` (default), `asc` | |
| `page` | ≥ 1, default 1 | |
| `per_page` | 1–100, default 50 | |

- `last_activity_at` = the latest of `created_at`, `last_customer_at`, `last_agent_at` and the newest ops message.
- `sla_due` sorts by the earliest pending SLA due time; conversations with no pending SLA come last.
- Ties are broken by `id`, so pages are stable.
- SLA fields and `cod_and_rto_cost_at_risk_inr` are computed in Python (C3.1: no SQL datetime arithmetic). B-10 may filter and sort in Python after a SQL pre-filter on the plain columns; volumes are small (single instance, D2).

**Response 200:**
```json
{
  "items": [
    {
      "id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b",
      "awb": "DLVSAMPLE100042",
      "brand": "UrbanKurta",
      "reason_code": "CUSTOMER_NOT_REACHABLE",
      "channel": "web",
      "tenant": "a1b2c3d4e5f6",
      "state": "HANDOFF",
      "outcome": "handoff",
      "language": "hinglish",
      "agent_paused": false,
      "taken_over_by": null,
      "needs_human": true,
      "opted_out": false,
      "customer_initials": "D. C.",
      "cod_amount": 1499,
      "cod_and_rto_cost_at_risk_inr": 1674,
      "last_message": {"role": "agent", "text": "Abhi confirm nahi ho paya. Hamari team aapse sampark karegi.", "created_at": "2026-12-23T04:20:05Z"},
      "writeback": {"latest_action": "reattempt", "latest_status": "pending", "unresolved_ops": 1},
      "created_at": "2026-12-23T04:15:00Z",
      "first_contact_at": "2026-12-23T04:15:01Z",
      "last_customer_at": "2026-12-23T04:19:40Z",
      "resolved_at": null,
      "last_activity_at": "2026-12-23T04:20:05Z",
      "sla": {
        "first_contact": "met",
        "first_contact_due_at": "2026-12-23T04:40:00Z",
        "resolve": "pending",
        "resolve_due_at": "2026-12-23T06:15:01Z",
        "breached": false
      }
    }
  ],
  "page": 1,
  "per_page": 50,
  "total": 1,
  "next_page": null,
  "counts": {"open": 1, "needs_human": 1, "taken_over": 0, "sla_breached": 0},
  "cursor": "m120-e340"
}
```
- `last_message`: the newest message of any role, text masked and cut to 140 characters (`…` appended when cut); `null` when the conversation has none.
- `writeback`: the newest op of the conversation (`latest_action`, `latest_status` = `WritebackOp.status`), and `unresolved_ops`, the number of its ops in `pending` or `failed`. With no op, all three are `null`/`null`/`0`. **The UI shows only `succeeded`/`verified` as done; `pending`, `failed` and an `unconfirmed` result show as "not confirmed".**
- `counts` ignore every filter except `channel` and `tenant`: `open` = state not `CLOSED`/`RESOLVED`, `needs_human`, `taken_over`, `sla_breached`.
- `next_page` is `page + 1` or `null` (same convention as the TMS feed).

#### C6.3.1 SLA and COD + RTO cost at risk (definitions)
From `docs/discovery.md` §4 and the brief:
- **First contact** (target 30 min, `SLA_FIRST_CONTACT_MIN` = 30, new setting): due at `Shipment.attempted_at + 30 min`. `met` if `first_contact_at <= due`, `breached` if `first_contact_at > due` or (`first_contact_at` null and now > due), else `pending`.
- **Resolve** (target 2 h, `SLA_RESOLVE_MIN` = 120, new setting): due at `first_contact_at + 120 min`. `met` if `resolved_at <= due`; `breached` if `resolved_at > due`, or `resolved_at` null, state not `CLOSED` and now > due; `pending` otherwise; `n/a` when `first_contact_at` is null or the conversation is `CLOSED` without `resolved_at`.
- `breached` = either one is `breached`.
- **Caveat for sandbox data:** organiser and sandbox NDRs may carry an `attempted_at` far in the past, which makes their first-contact SLA breached from the start. That is reported as it is; the console does not hide it.
- **COD + RTO cost at risk** (`cod_and_rto_cost_at_risk_inr`, integer rupees; **renamed in v2.1** from `inr_at_risk`, R-06 F7). While the shipment is unresolved (`outcome` null, `handoff` or `no_reply`), it is `Shipment.cod_amount + RTO_COST_INR`; otherwise `0`.
  - Meaning: if this shipment goes RTO, the brand does not collect `cod_amount` (0 for prepaid orders) and pays roughly `RTO_COST_INR` in reverse logistics. It is an upper bound on what this one shipment can cost, used to sort the inbox. It is **not** a forecast, not revenue saved and not a loss that has happened.
  - `RTO_COST_INR` (new setting, default **175**, the midpoint of the brief's ₹150–200 per RTO).
  - **The sort `sort=cod_and_rto_cost_at_risk_inr` is built (B-10, v2.3; not deferred to B-13)**, with `order` and the `id` tie-break as for every sort. B-13 adds nothing to it. The UI labels it "COD + RTO cost at risk", never "₹ saved".
  - **Worked examples (v2.6, tested by B-13), `RTO_COST_INR` = 175:**

    | `cod_amount` | `outcome` | `cod_and_rto_cost_at_risk_inr` |
    |---|---|---|
    | 2499 | `null` | 2674 |
    | 1499 | `"handoff"` | 1674 |
    | 899 | `"no_reply"` | 1074 |
    | 0 (nothing to collect) | `null` | 175 |
    | 1499 | `"reattempt"`, `"address_update"`, `"prepaid"`, `"rto"`, `"opt_out"` or `"closed"` | 0 |
  - Inputs: `cod_amount` comes from the TMS NDR feed; 175 is the midpoint of the ₹150–200 two-way freight per RTO in `docs/discovery.md` §2. `outcome` is the only thing that decides "unresolved"; `state` is not looked at.
  - **Paging:** `GET /api/console/conversations?sort=cod_and_rto_cost_at_risk_inr&order=desc&page=1&per_page=50`. Rows with equal rupees are ordered by `id` ascending in both orders, on SQLite and Postgres alike (sorted in Python), so walking `next_page` returns every conversation once while the data does not change.

### C6.4 Conversation detail: `GET /api/console/conversations/{id}`
**Auth:** Basic. **Errors:** 404 `conversation_not_found`.

**Response 200:** every inbox item field (C6.3), plus:
```json
{
  "id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b",
  "awb": "DLVSAMPLE100042",
  "brand": "UrbanKurta",
  "reason_code": "CUSTOMER_NOT_REACHABLE",
  "channel": "web",
  "tenant": "a1b2c3d4e5f6",
  "state": "HANDOFF",
  "outcome": "handoff",
  "outcome_detail": {},
  "language": "hinglish",
  "agent_paused": false,
  "taken_over_by": null,
  "needs_human": true,
  "opted_out": false,
  "customer_initials": "D. C.",
  "cod_amount": 1499,
  "cod_and_rto_cost_at_risk_inr": 1674,
  "last_message": {"role": "agent", "text": "Abhi confirm nahi ho paya. Hamari team aapse sampark karegi.", "created_at": "2026-12-23T04:20:05Z"},
  "writeback": {"latest_action": "reattempt", "latest_status": "pending", "unresolved_ops": 1},
  "created_at": "2026-12-23T04:15:00Z",
  "first_contact_at": "2026-12-23T04:15:01Z",
  "last_customer_at": "2026-12-23T04:19:40Z",
  "resolved_at": null,
  "last_activity_at": "2026-12-23T04:20:05Z",
  "reminder_sent_at": null,
  "sla": {"first_contact": "met", "first_contact_due_at": "2026-12-23T04:40:00Z", "resolve": "pending", "resolve_due_at": "2026-12-23T06:15:01Z", "breached": false},
  "shipment": {
    "awb": "DLVSAMPLE100042",
    "ndr_id": "NDR-000042",
    "brand": "UrbanKurta",
    "reason_code": "CUSTOMER_NOT_REACHABLE",
    "courier_remark": "Phone switched off, no answer at door",
    "attempt_no": 1,
    "attempted_at": "2026-12-23T03:40:00Z",
    "payment_mode": "COD",
    "cod_amount": 1499,
    "tms_status": "NDR",
    "preferred_language": "hi",
    "customer": {"initials": "D. C.", "phone": "••••••0000"},
    "address": {"line1": "[HOUSE_1], [ADDR_1]", "city": "Bengaluru", "pincode": "560***"},
    "items": [{"sku": "UK-KRT-M", "name": "Cotton kurta", "qty": 1}]
  },
  "ops": [
    {
      "id": 17,
      "action": "reattempt",
      "payload": {"date": "2026-12-24", "slot": "morning"},
      "status": "pending",
      "not_sent": false,
      "attempts": 2,
      "executions": 1,
      "idempotency_key": "ndr-3f9a0c2b7d1e4a5b6c7d8e9f0a1b2c3d4e5f60718293a4b5c6d7e8f9a0b1c2d3",
      "next_retry_at": "2026-12-23T04:20:35Z",
      "last_error": "write outcome unknown at the deadline",
      "created_at": "2026-12-23T04:19:41Z",
      "updated_at": "2026-12-23T04:20:05Z"
    }
  ],
  "other_conversations": [],
  "cursor": "m120-e340"
}
```
- `outcome_detail`: `outcome_json` (C3.6) with address payloads masked like `ops[].payload`.
- `ops`: every `WritebackOp` of this conversation, oldest first. `payload` is the stored payload; for `address`, `line1`/`landmark` are masked and `pincode` is cut (C6.1). `not_sent` = `outbox.is_unsent(op)` (C3.4); `last_error` has the `not_sent: ` prefix removed and is masked and cut to 200 characters. **`response_json` is never returned.**
- `other_conversations`: ids, `state` and `created_at` of the other conversations on the same shipment (repeat starts, C4.3): `[{"id", "state", "created_at"}]`.
- `shipment.items` come from `items_json`; on a parse error the list is `[]`.

### C6.5 Messages
#### `GET /api/console/conversations/{id}/messages`
**Auth:** Basic. **Query:** `after_id` (int, default 0), `limit` (1–500, default 200). **Errors:** 404, 400 `invalid_filter`.

**Response 200:**
```json
{
  "items": [
    {"id": 118, "role": "agent", "text": "Namaste! Aapka UrbanKurta order deliver nahi ho paya. Kab deliver karein?", "language": "hinglish", "created_at": "2026-12-23T04:15:01Z", "author": null, "delivered": true},
    {"id": 119, "role": "customer", "text": "kal subah", "language": "hinglish", "created_at": "2026-12-23T04:19:40Z", "author": null, "delivered": true},
    {"id": 120, "role": "ops", "text": "Hamari team aapka message dekh rahi hai.", "language": null, "created_at": "2026-12-23T04:25:00Z", "author": "ops", "delivered": true}
  ],
  "next_after_id": null,
  "cursor": "m120-e340"
}
```
- Every role (C3.3) is returned, `system` included. Order is by `id`. Text is masked (C6.1).
- `author`: for `ops` messages, the user who held the takeover when the message was stored (`taken_over_by`; B-10 reads it from the `ops_message` event, see below); `null` for other roles.
- `next_after_id` is the last id when more rows exist, else `null`.
- **`delivered` (bool; new in v2.3, F-02 request, additive):** whether the message reached the other side. Every C6.5 message item has it: this list, the ops-send response's `message`, the C7 `message` event and C8 message items.
  - `customer`: always `true` (inbound).
  - `system`: always `false` (never shown).
  - `web` conversation, `agent` or `ops`: `true` only on a **demo conversation** (C8 marker; the demo chat page shows the thread), else `false`. For example, an auto-started greeting (C2.7) is stored but reaches nobody.
  - `eval` conversation, `agent`: `true`, except messages created by `tick`, which the hooks cannot push (C4.7). They are recognised by the `message_id` of a `reminder` event, or of a `handoff` event with reason `no_reply` (C3.5; `message_id` on that event is built by C-07, v2.5). `ops` on `eval`: `false` (cannot be created, C6.1).

#### `POST /api/console/conversations/{id}/messages` (ops composer)
**Auth:** Basic, plus the CSRF checks of C6.1. **Request:** `{"text": "<1–2000 characters, not only whitespace>"}`.

Checks, in this order, under the conversation lock (C6.1):
1. 404 if unknown; 409 `eval_conversation_read_only` for `channel == "eval"`.
2. 409 `conversation_closed` when `state == "CLOSED"`.
3. 409 `not_taken_over` unless `agent_paused`; 409 `taken_over_by_other` when `taken_over_by` is another user. **An ops message is only sent during a takeover**, so the agent and a human never reply at the same time.
4. **409 `opted_out`** when an `OptOut` row exists for (shipment tenant, AWB) (C3.7). Nothing is stored: no message and no event (F14).
5. **Promise guard (F14): block, not warn.** If `app.safety.guard.check_promise(text).blocked`: 422 `promise_blocked` with `reasons`; **no message is stored**, and a `guard_blocked` event is added with `{"reasons": [...], "source": "ops", "by": <user>}` (C3.5; `source`/`by` are new optional keys). The ops user rewrites the text. There is no override: no discounts, refunds or free delivery, ever (HANDOFF §3).
6. Store `Message(role="ops", text=text, language=None)`, set the conversation's `last_agent_at` to the message's `created_at` (v2.5.1, R-05 M1: silence is measured from the latest message we sent, ops ones included), and an `ops_message` event `{"message_id", "by"}` (new event type, C3.5 addition by B-10; it records the author without a model change). Commit.

**Response 201:**
```json
{"message": {"id": 120, "role": "ops", "text": "Hamari team aapka message dekh rahi hai.", "language": null, "created_at": "2026-12-23T04:25:00Z", "author": "ops", "delivered": true}, "delivered": true, "warnings": []}
```
- **`delivered` (changed in v2.1, R-06 F2):** `true` only for a **demo-sourced** `web` conversation (its shipment carries the demo marker of C8: the earliest `ndr_received` event has `source: "demo"`), because only the demo chat page shows the thread to a "customer". For every other `web` conversation (e.g. one auto-started by the poller, B-16) the message is stored and visible in the console but reaches nobody, so `delivered` is `false` and the console says so next to the message. `eval` conversations never get here (step 1).
- **`warnings` (new in v2.1, R-06 F9; a warning, never a block):** a list of strings, usually empty. B-10 adds `"booking_claim_without_confirmed_op"` when the text looks like it claims a booking or a change was made (B-10 keeps a short keyword list in en/hi/hinglish, e.g. "booked", "confirmed", "scheduled", "ho gaya", "book kar diya"; v2.5.1, R-05 L3: also "ho jayega", "pakka", "guarantee", "guaranteed", "हो जाएगा", "पक्का", "गारंटी") **and** the conversation has no op in `succeeded` or `verified`. The message is still stored and sent; the console shows the warning so the ops user can follow up. The promise guard (step 5) is unchanged and still blocks.
- **Ops text never reaches the TMS.** A write-back needs the agent (hand back) or a later console action that goes through `outbox.execute` (none in v2).

### C6.6 Decision trace: `GET /api/console/conversations/{id}/timeline`
**Auth:** Basic. **Query:** `after_id` (int, default 0), `limit` (1–500, default 500). **Errors:** 404.

Returns the `TimelineEvent` rows with this `conversation_id`, plus the rows of the same shipment with `conversation_id` null (e.g. `ndr_received`), in `id` order.

**Response 200:**
```json
{
  "items": [
    {"id": 331, "type": "ndr_received", "category": "ingest", "conversation_id": null, "created_at": "2026-12-23T04:15:00Z", "detail": {"ndr_id": "NDR-000042", "reason_code": "CUSTOMER_NOT_REACHABLE", "courier_remark": "Phone switched off, no answer at door", "attempt_no": 1, "source": "demo"}},
    {"id": 332, "type": "conversation_started", "category": "conversation", "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "created_at": "2026-12-23T04:15:01Z", "detail": {"channel": "web", "language": "hinglish", "opted_out": false, "tms_state_unknown": false}},
    {"id": 333, "type": "intent", "category": "understanding", "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "created_at": "2026-12-23T04:19:40Z", "detail": {"intent": "reschedule", "language": "hinglish", "source": "rules", "message_id": 119}},
    {"id": 334, "type": "slot_checked", "category": "slot", "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "created_at": "2026-12-23T04:19:40Z", "detail": {"date": "2026-12-24", "slot": "morning", "result": "ok", "alternative": null}},
    {"id": 335, "type": "confirm_back", "category": "confirm", "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "created_at": "2026-12-23T04:19:40Z", "detail": {"action": "reattempt", "payload": {"date": "2026-12-24", "slot": "morning"}, "message_id": 120}},
    {"id": 336, "type": "writeback_requested", "category": "writeback", "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "created_at": "2026-12-23T04:19:41Z", "detail": {"action": "reattempt", "payload": {"date": "2026-12-24", "slot": "morning"}, "idempotency_key": "ndr-3f9a0c2b7d1e4a5b6c7d8e9f0a1b2c3d4e5f60718293a4b5c6d7e8f9a0b1c2d3"}},
    {"id": 337, "type": "writeback_unconfirmed", "category": "writeback", "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "created_at": "2026-12-23T04:20:05Z", "detail": {"action": "reattempt", "payload": {"date": "2026-12-24", "slot": "morning"}, "idempotency_key": "ndr-3f9a0c2b7d1e4a5b6c7d8e9f0a1b2c3d4e5f60718293a4b5c6d7e8f9a0b1c2d3", "attempts": 2, "error": "write outcome unknown at the deadline", "deadline_s": 25.0, "reason": "deadline", "op_id": 17, "landed": "unknown"}},
    {"id": 338, "type": "handoff", "category": "handoff", "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "created_at": "2026-12-23T04:20:05Z", "detail": {"reason": "write_unconfirmed", "status": "unconfirmed", "op_id": 17}},
    {"id": 340, "type": "writeback_succeeded", "category": "writeback", "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "created_at": "2026-12-23T04:20:36Z", "detail": {"action": "reattempt", "payload": {"date": "2026-12-24", "slot": "morning"}, "idempotency_key": "ndr-3f9a0c2b7d1e4a5b6c7d8e9f0a1b2c3d4e5f60718293a4b5c6d7e8f9a0b1c2d3", "attempts": 3, "error": null, "replayed": true, "via": "retry"}}
  ],
  "next_after_id": null,
  "cursor": "m120-e340"
}
```
- `type` and `detail` keys are exactly C3.5. **Consumers ignore unknown types and keys**, and render an unknown type generically (type name + `category: "other"`).
- `detail` is masked: free-text strings via `mask_pii`; inside `payload` of address events, `line1`/`landmark` masked and `pincode` cut (C6.1). Keys, codes, ids, dates, slots, counts and the idempotency key are left as they are.
- `category` (computed by B-10, for UI grouping and icons):

  | `category` | Types |
  |---|---|
  | `ingest` | `ndr_received`, `auto_start` (v2.2) |
  | `conversation` | `conversation_started`, `conversation_closed`, `context_corrupt`, `reminder` |
  | `understanding` | `intent` |
  | `slot` | `slot_checked`, `pincode_checked` |
  | `confirm` | `confirm_back` |
  | `writeback` | every `writeback_*`, `write_not_sent` |
  | `retry` | `retry_applied`, `retry_hook_failed` (v2.1; label "conversation not updated": the booking stands but the conversation's state does not know about it, C1.2) |
  | `handoff` | `handoff`, `handoff_resumed` |
  | `safety` | `guard_blocked`, `opt_out` |
  | `ops` | `takeover`, `hand_back`, `hand_back_applied` (v2.1), `ops_message` |
  | `tms` | `tms_read_failed` |
  | `other` | anything else |
- **Rendering the write-back chain (F-02 AC1):** group `writeback_*` events by `idempotency_key`; show the key (shortened, full on hover), `attempts`, the status sequence, `replayed`, `landed` and `via: "retry"` ("resumed by the retry job"). `writeback_blocked` shows `reason` and `tms_booking` (`{date, slot, count, source}`). Only `writeback_succeeded`/`writeback_verified` render as done; `writeback_unconfirmed` and `writeback_failed` render as "not confirmed yet".
- The UI merges this list with C6.5 messages by `created_at`, then by kind (message before event at equal times), then by `id` (C3.5: messages are not mirrored as events).

### C6.7 Takeover and hand-back
#### `POST /api/console/conversations/{id}/takeover`
**Auth:** Basic, plus the CSRF checks of C6.1. **Request:** `{}` (JSON; changed in v2.1, an empty body is 403 `csrf_rejected`).
- 409 `eval_conversation_read_only`; 409 `conversation_closed` for `CLOSED`; 409 `taken_over_by_other` when someone else holds it.
- Already taken over by this user: 200, no change, no event (idempotent).
- Otherwise: `agent_paused = true`, `taken_over_by = <user>`, a `takeover` event `{"by": <user>}`, commit.
- Effect (C1.3 rule 9): customer messages are stored and get no agent reply; a STOP still opts out, with no acknowledgement. `tick` sends no reminder while paused (C-07).
- **Takeover changes nothing else** (v2.1): not `state`, not `context_json`, not any op. A pending confirm-back stays as it is until hand-back.

**Response 200** (also for hand-back):
```json
{"id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "state": "HANDOFF", "agent_paused": true, "taken_over_by": "ops", "needs_human": false}
```

#### `POST /api/console/conversations/{id}/hand-back`
**Auth:** Basic, plus the CSRF checks of C6.1. **Request:** `{}` (JSON).
- 409 `eval_conversation_read_only`; 409 `not_taken_over` when not paused; 409 `taken_over_by_other`.
- Otherwise, all under the conversation lock (C6.1) and in one transaction:
  1. `agent_paused = false`, `taken_over_by = null`, a `hand_back` event `{"by": <user>}`;
  2. **the hand-back hook (new in v2.1, R-06 F1)**: `app.agent.orchestrator.on_hand_back(session, conv, now=now)`, looked up lazily with `getattr` like `apply_retry_success` (C1.2); without it the step is skipped. The route clears `agent_paused`/`taken_over_by` itself (step 1); the hook never touches them;
  3. commit.
- Allowed on `CLOSED` too (the hook leaves a `CLOSED` conversation untouched), so a takeover can always be released.
- **If the hook raises:** the whole hand-back is rolled back (the conversation stays taken over by this user, unchanged), the error is logged with an error id (C4.2), and the route returns 500 `internal_error` with `error_id`. The ops user can retry. This keeps the agent from resuming with a confirm-back that was never cleared.

**C6.7.1 `on_hand_back` (orchestrator-owned; new in v2.1, R-06 F1; built by C-05b)**
```python
def on_hand_back(session: Session, conv: Conversation, *, now: datetime | None = None) -> None:
    """Called by the console's hand-back route, under the conversation lock, on a freshly
    loaded `conv`. Flushes only; the route commits."""
```
- **Why:** while ops held the conversation, the customer and the ops user may have agreed something else. A confirm-back from before the takeover must not be completed by the customer's next "yes".
- It:
  - drops `ctx["pending"]` (the pending action and payload in `context_json`);
  - moves `AWAITING_CONFIRMATION` → `COLLECTING`, so the next actionable customer turn re-runs the confirm-back (C1.3 rule 4) with a fresh slot check;
  - marks a `HANDOFF` soft (kind `"hand_back"`, C3.2) when no op of the conversation is still `pending` or `failed`; the next actionable turn then resumes behind a confirm-back (`handoff_resumed` with `reason: "hand_back"`). A `HANDOFF` with an unresolved op stays a plain `HANDOFF` (the retry job owns that op, C1.3 rule 14);
  - leaves `CLOSED` untouched, and never changes the outcome or any op.
- It **sends no message**, makes **no TMS call** and **no LLM call** (C1.3 rule 15). It flushes only; the route commits.
- It writes a `hand_back_applied` event (C3.5) `{from_state, to_state, pending_dropped}`.
- Takeover (above) calls nothing in the orchestrator.
- **Transition:** until B-10 lands, nothing calls it. B-10's tests inject a hook double through the same lazy lookup and one test uses the real function.

### C6.8 Metrics: `GET /api/console/metrics`
**Auth:** Basic. **Query:** `since`, `until` (ISO 8601 with offset; default: all time, up to now), `channel` (`eval`, `web`; default both), `tenant`. The window applies to `Conversation.created_at` (and to `Shipment.created_at` for `ndrs_ingested`). Errors: 400 `invalid_filter`.

Definitions follow `docs/discovery.md` §4. Every duration is computed in Python from aware datetimes (C3.1).

| Key | Definition |
|---|---|
| `funnel.ndrs_ingested` | `Shipment` rows created in the window (tenant filter applies; channel does not) |
| `funnel.conversations` | conversations started |
| `funnel.contacted` | `first_contact_at` not null |
| `funnel.replied` | `last_customer_at` not null |
| `funnel.outcome_collected` | outcome in `reattempt`, `address_update`, `prepaid`, `rto` (set only after an `ok` write, C3.2) |
| `funnel.rescued` | outcome in `reattempt`, `address_update`, `prepaid` ("rescued", discovery §4) |
| `outcomes` | count per outcome value, `none` for null |
| `rto_requested_rate` | conversations with outcome `rto` ÷ `funnel.conversations`; `null` when 0. **Renamed in v2.1** from `rto_rate` (R-06 F7): it counts customers who asked to return the order, not shipments that actually went RTO (that needs the TMS final status per AWB). It is **not** compared with the RTO baseline or target |
| `reattempt_success` | always `null` with `reattempt_success_note`: it needs delivery results, which the sandbox does not produce |
| `median_time_to_resolve_s` | median of `resolved_at − first_contact_at` over conversations with an outcome in `funnel.outcome_collected` and both times set; `null` if none |
| `first_contact_within_30m` | share of conversations with `first_contact_at − Shipment.attempted_at ≤ 30 min`. Denominator: conversations with a first contact, plus those without one whose due time has passed; `null` if 0. Measured from the failed delivery attempt, so it includes the time before we heard of the NDR |
| `first_contact_from_ingest_within_30m` | new in v2.1 (R-06 F7): the same, measured from `Shipment.created_at` (when we ingested the NDR) instead of `attempted_at`. This is the part of the latency we control; sandbox NDRs with an old `attempted_at` do not distort it. Same denominator rule, with due = `Shipment.created_at + 30 min` |
| `reply_rate` | `replied ÷ contacted`; `null` if 0 |
| `handoffs` | conversations with `state == "HANDOFF"`; `handoff_reasons`: count per `handoff` event `reason` |
| `cost.llm_inr` | sum of `LLMCall.cost_inr` for the window's conversations |
| `cost.messaging_inr` | agent messages × `MESSAGE_COST_INR` (new setting, default 0.0: web chat; set it to the WhatsApp utility rate for a real deployment) |
| `cost.inr_per_rescue` | `(llm_inr + messaging_inr) ÷ funnel.rescued`; `null` if none rescued |
| `writeback.ops` | count of ops per `status` (ops of the window's conversations) |
| `writeback.blocked_duplicates` | `writeback_blocked` events (both reasons) for the window's conversations |
| `writeback.duplicate_reattempt_ndrs` | NDRs `(shipment_id, ndr_id)` with more than one `succeeded`/`verified` `reattempt` op. **Must be 0**; this is the local double-booking check |
| `writeback.resumed_ok` | `writeback_succeeded`/`verified` events with `via: "retry"` |

**Response 200:**
```json
{
  "window": {"since": null, "until": "2026-12-23T06:00:00Z", "channel": null, "tenant": null},
  "funnel": {"ndrs_ingested": 40, "conversations": 38, "contacted": 37, "replied": 30, "outcome_collected": 24, "rescued": 21},
  "outcomes": {"reattempt": 12, "address_update": 5, "prepaid": 4, "rto": 3, "opt_out": 2, "closed": 1, "handoff": 4, "no_reply": 2, "none": 5},
  "rto_requested_rate": 0.079,
  "reattempt_success": null,
  "reattempt_success_note": "needs delivery results from the TMS; not available in the sandbox",
  "median_time_to_resolve_s": 312.0,
  "first_contact_within_30m": 0.973,
  "first_contact_from_ingest_within_30m": 1.0,
  "reply_rate": 0.811,
  "handoffs": 4,
  "handoff_reasons": {"write_unconfirmed": 2, "unclear": 1, "duplicate_blocked": 1},
  "cost": {"llm_inr": 1.84, "messaging_inr": 0.0, "inr_per_rescue": 0.088},
  "writeback": {"ops": {"pending": 1, "succeeded": 20, "verified": 3, "rejected": 1, "failed": 0}, "blocked_duplicates": 1, "duplicate_reattempt_ndrs": 0, "resumed_ok": 2},
  "targets": {"reattempt_success": 0.70, "median_time_to_resolve_s": 7200, "first_contact_within_30m": 0.95, "first_contact_from_ingest_within_30m": 0.95, "inr_per_rescue": 10, "duplicate_reattempt_ndrs": 0},
  "assumptions": {"rto_cost_inr": 175, "message_cost_inr": 0.0, "rescued": "reattempt, address_update or prepaid written to the TMS", "rto_requested_rate": "customers who chose RTO / conversations started; not the actual RTO rate"}
}
```
Ratios are floats from 0 to 1 (3 decimals); money is rupees (2 decimals, integer for estimates); `targets` restate discovery §4 so the UI shows target vs actual (F-03 AC2).

**Removed in v2.1 (R-06 F7, breaking for F-03):** `rto_rate` (now `rto_requested_rate`), `rto_cost_avoided_inr` (dropped: it assumed every rescue avoids one RTO, which the sandbox cannot show), and the `targets` keys `rto_rate`/`rto_rate_baseline` (the RTO baseline is not compared with a requested-RTO share). `inr_at_risk` is now `cod_and_rto_cost_at_risk_inr` (C6.3.1). The metrics page shows no RTO-reduction or money-saved claim.

### C6.9 TMS health: `GET /api/console/tms-health` (B-13, built v2.6)
**Auth:** Basic (C6.0). No query parameters, no body, no CSRF check (GET, changes nothing). It reads process memory only: no TMS call and no database query. One entry per TMS key this process has used since it started. **Never a key**, a customer field, an AWB, a path or an error text.

**Response 200:**
```json
{
  "tenants": [
    {
      "tenant": "a1b2c3d4e5f6",
      "role": "ours",
      "requests": 212,
      "retries": 9,
      "rate_limited": 1,
      "server_errors": 7,
      "network_errors": 1,
      "replays": 3,
      "budget_skips": 4,
      "pincode_cache_hits": 11,
      "last_error_at": "2026-12-23T05:58:10Z",
      "last_error_status": 500,
      "limiter": {"capacity": 28, "free": 19, "paused_until": null, "write_waiters": 0}
    },
    {
      "tenant": "0f9e8d7c6b5a",
      "role": "eval",
      "requests": 3,
      "retries": 0,
      "rate_limited": 0,
      "server_errors": 0,
      "network_errors": 0,
      "replays": 0,
      "budget_skips": 0,
      "pincode_cache_hits": 0,
      "last_error_at": null,
      "last_error_status": null,
      "limiter": {"capacity": 28, "free": 25, "paused_until": null, "write_waiters": 0}
    }
  ],
  "since": "2026-12-23T04:00:00Z",
  "generated_at": "2026-12-23T06:00:00Z"
}
```
Before the first TMS call of the process (e.g. right after a deploy):
```json
{"tenants": [], "since": "2026-12-23T04:00:00Z", "generated_at": "2026-12-23T04:00:05Z"}
```

| Field | Type | Meaning |
|---|---|---|
| `tenant` | string | key fingerprint, 12 hex (C2.1): a one-way hash, it cannot be used as a key |
| `role` | `"ours"`, `"eval"` | `ours`: the fingerprint of `TMS_API_KEY` (poller, webhook, demo). `eval`: any other key (organiser keys) |
| `requests` | int | HTTP requests sent, every retry included |
| `retries` | int | requests repeated after a lost, 408, 429 or 5xx answer |
| `rate_limited` | int | **429** answers |
| `server_errors` | int | **5xx** answers |
| `network_errors` | int | requests with no usable answer: timeouts, dropped connections (**new in v2.6**) |
| `replays` | int | writes answered from the TMS's idempotency store |
| `budget_skips` | int | optional reads not sent, to keep slots for writes (C2.3) |
| `pincode_cache_hits` | int | pincode checks answered from our cache |
| `last_error_at` | UTC datetime or `null` | when the last failed request failed; `null` if none has |
| `last_error_status` | int or `null` | its HTTP status; `null` with a non-null `last_error_at` means a network error |
| `limiter.capacity` | int | requests we allow ourselves per rolling 60 s (`TMS_RATE_LIMIT_PER_MIN` − 2) |
| `limiter.free` | int | of those, unused in the current window (0 to `capacity`) |
| `limiter.paused_until` | UTC datetime or `null` | set while a 429's `Retry-After` pauses this key |
| `limiter.write_waiters` | int | writes waiting for a slot right now |
| `since` | UTC datetime | when counting started (process start). A restart or deploy resets every counter (**new in v2.6**) |
| `generated_at` | UTC datetime | when this answer was built |

- **What sets `last_error_*`:** a network error, 408, 429, 5xx, a redirect, 401 or 403. Other 4xx (404, 409, 422) are the TMS's real answers to a request, not health problems, and set nothing.
- An error in `last_error_*` may have been recovered by a retry: it is the last failed *request*, not a failed action. The UI must not read it as "the TMS is down".
- **Order:** `ours` first, then by `tenant` ascending.
- **Rejected keys:** a 401/403 drops the client from the cache (C2.2), but its counters stay listed (`last_error_status` 401 or 403) and continue if the key is used again. At most the 20 most recently rejected keys are kept.
- **Errors:** 401 `unauthorized`, 429 `too_many_auth_failures`, 500 `internal_error` + `error_id`, 503 `console_auth_not_configured` (C6.2).
- There is no stream event for it; F-05 polls (every 15 s or slower is plenty).

### C6.10 As built (B-10, v2.3): details the text left open
Additive clarifications; no published field, status code or event changed.
- **Validation order on POST routes:** auth (401) → CSRF (403) → id (404 for a non-uuid or unknown id) → body (422 `invalid_request`; takeover/hand-back need a JSON object, e.g. `{}`) → conversation lock (503) → the C6.5/C6.7 checks in the listed order on the freshly loaded row. Takeover checks, in order: `eval_conversation_read_only`, `conversation_closed`, `taken_over_by_other`, then "already mine" → 200 with no change.
- **`taken_over_by_other`** means `agent_paused` is true and `taken_over_by` names a different user. A paused row with `taken_over_by` null counts as nobody's (takeover takes it; send and hand-back accept it).
- **Ops text** is stored stripped of leading/trailing whitespace. `delivered` uses `app.api.demo.is_demo_conversation` when that module exists (B-11), else `app.api.console.demo_marker`, the same C8 rule.
- **`warnings`**: the booking-claim keyword list (en, hinglish, Devanagari: "booked", "confirmed", "scheduled", "updated", "changed", "arranged", "ho gaya", "kar diya", "book kar diya", "बुक", "हो गया", "कर दिया", "कन्फर्म", …) is skipped when "not", "nahi", "never" or "नहीं" (plus at most one word) comes right before the keyword, e.g. "not confirmed yet".
- **Masking:** text is masked with the shipment's known PII **and** every address the conversation confirmed or wrote (address ops and `confirm_back` payloads), so a new address echoed in a message is masked too. **v2.5.1 (R-05 L2):** also the address in the conversation's context (the partial `address` slot and a pending address confirm-back's payload; the context itself is still never returned). And a message with `role: "customer"` (in C6.5 and the C6.3 `last_message` preview) is masked from the start of the clause (after the last `,` `;` `:` `!` `?` `.` `।` or newline before it) that holds its **first address cue** to the end, replaced by the single token `[ADDR]`: e.g. `"Haan ji. My new address is Flat 12, Shanti Apartments, ..."` → `"Haan ji. [ADDR]"`. Cues (en / hinglish / hi / ta, whole words): address, pin(code), landmark, near, opp(osite), behind, beside, nagar, colony, sector, apartment(s), society, residency, enclave, building, tower, block, wing, floor, flat, house, plot, lane, gali, street, st, road, rd, marg, cross, layout, extension, phase, mohalla, chowk, "ke paas/samne/peeche", and the Devanagari and Tamil equivalents (`app.api.views._ADDRESS_CUE`). A customer message with no cue is only `mask_pii`-masked as before. Agent, ops and system text are not tail-masked. In event `detail`, string values are masked except under these keys, which carry codes, ids, dates and labels: `action`, `by`, `call`, `category`, `channel`, `code`, `conversation_id`, `date`, `error_id`, `existing_status`, `from_state`, `idempotency_key`, `intent`, `kind`, `landed`, `language`, `ndr_id`, `reason`, `reason_code`, `reasons`, `result`, `skipped`, `slot`, `source`, `status`, `to_state`, `tms_status`, `type`, `verified_from`, `via`. Numbers and booleans are left as they are. In our own error strings (`error`, `last_error`), numbers of 1–4 digits (HTTP statuses, counts) are put back after masking. `shipment.items` carry only `sku`, `name`, `qty`. `customer_initials` is `null` for an empty name; `shipment.address.line1`/`city` are `null` when empty.
- **SLA:** `resolve_due_at` is `null` while `first_contact_at` is null; otherwise it is given even when `resolve` is `n/a` (a `CLOSED` conversation without `resolved_at`).
- **Inbox:** `counts` and the filters are computed in Python over the `channel`/`tenant` pre-filter. `sort=sla_due` puts conversations with no pending SLA last, whatever the `order`. A `page` past the end returns `items: []` and `next_page: null`. `brand` accepts any comma-separated names (up to 128 characters each); `tenant` takes lower-case hex.
- **Metrics:** `since`/`until` must carry an offset (`Z` or `±hh:mm`); a naive value is 400 `invalid_filter`. The window is inclusive at both ends. `outcomes` always lists every C3.2 outcome plus `none` (0 when absent); `writeback.ops` always lists the five op statuses. `cost.inr_per_rescue` has 3 decimals (as in the example; `llm_inr`/`messaging_inr` have 2). `median_time_to_resolve_s` has 1 decimal. `duplicate_reattempt_ndrs` checks every NDR the window's re-attempt ops touch and counts **all** that NDR's `succeeded`/`verified` re-attempt ops, including those of other conversations or with no conversation. `handoff_reasons` uses `"other"` for a handoff event without a reason.
- **Stream scope (C7):** with `conversation_id`, `timeline` events include the shipment's events with `conversation_id: null` (e.g. `ndr_received`), as in C6.6. An unknown or non-uuid `conversation_id` is 404 `conversation_not_found` on `/stream` and `/changes`. After each poll's rows comes one `conversation` snapshot per touched conversation, carrying the cursor after that poll. Rows above the cursor are read at most 500 per kind per poll (on `/changes`, `limit` per kind); `more` is true (and the stream polls again at once) when more remain. Look-back rows at or below the cursor are always included (at most 2,000 per kind). An error inside the stream ends it (logged with an error id); the browser reconnects with `Last-Event-ID`.
- **Stream without a cursor:** rows already visible in the look-back at connect time are marked as sent on that connection, so nothing is replayed; a lower id that commits later is still delivered.

---

### C6.11 Current user: `GET /api/console/me` (B-08, v2.4; additive, F-03 request)
- **Auth:** C6.0, like every console route (401 / 429 / 503 from the middleware; `Depends(console_user)`). No CSRF check (GET, changes nothing).
- **Request:** no parameters, no body.
- **Response 200:**
```json
{"user": "ops"}
```
- `user` is the authenticated HTTP Basic user name (`CONSOLE_USER`), exactly the name takeover and hand-back record as `taken_over_by` / event `by`, and ops send records as the message author (C6.0, C6.5). An ops label, never customer PII; never a password or other credential.
- **Errors:** 401 `unauthorized` (with `WWW-Authenticate`), 429 `too_many_auth_failures`, 503 `console_auth_not_configured` (C6.2). No other status.
- Consumer: F-03 (shows who is signed in; compares with `taken_over_by` to label "taken over by you").

## C7 Live updates: SSE and polling fallback (B-09; built by B-10)

### C7.1 Stream: `GET /api/console/stream`
**Auth:** Basic (same-origin `EventSource` sends the browser's cached credentials; C6.0). **Response:** `200 text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`.

**Query:**
- `conversation_id` (optional): with it, the stream sends `message`, `timeline` and `conversation` events for that conversation. Without it (the inbox), it sends only `conversation` events, for every conversation.
- `after` (optional): a cursor from a C6 response or an earlier event. The `Last-Event-ID` header, which the browser sends on reconnect, wins over `after`. With neither, the stream starts at the current position (nothing is replayed).

**Cursor:** `"m<last Message.id>-e<last TimelineEvent.id>"`, e.g. `"m120-e340"`. It is opaque to the client: the client stores it and sends it back, and never parses it. A malformed cursor is 400 `invalid_filter`.

**Events** (the SSE `event:` field; `data:` is one JSON line; `id:` is the cursor after this event):

| `event` | `data` | Sent when |
|---|---|---|
| `message` | a C6.5 message item plus `"conversation_id"` | a new `Message` row |
| `timeline` | a C6.6 timeline item | a new `TimelineEvent` row |
| `conversation` | a C6.3 inbox item | after any new message or event of that conversation (state, outcome, takeover and write-back changes always come with an event or a message) |

```text
id: m121-e340
event: message
data: {"id": 121, "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "role": "customer", "text": "haan sahi hai", "language": "hinglish", "created_at": "2026-12-23T04:26:00Z", "author": null, "delivered": true}
```
The `data` line of each event is valid JSON, e.g.:
```json
{"id": 121, "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "role": "customer", "text": "haan sahi hai", "language": "hinglish", "created_at": "2026-12-23T04:26:00Z", "author": null, "delivered": true}
```

**Delivery rules:**
- The server tails new rows by id (single instance, D2) every `SSE_POLL_S` (new setting, default 0.5 s), so a new message reaches the client within **2 s** (B-10 AC5).
- **No gaps:** a row whose id is lower than the cursor but which commits later (concurrent transactions; on Postgres ids are taken at flush, C1.3 rule 15) is still delivered. On every poll the server re-reads the rows created in the last `SSE_LOOKBACK_S` (**60 s**, changed in v2.1 from 5 s, R-06 F5), as well as those above the cursor, and remembers which `(kind, id)` it has sent on this connection.
- **Duplicates are possible, and clients dedupe (changed in v2.1).** On a reconnect (`Last-Event-ID` or `after`) the server has no memory of the old connection, so it re-sends the look-back rows **at or below the cursor**, i.e. every row created in the last `SSE_LOOKBACK_S`. `/changes` (C7.2) does the same on every call. **Clients must dedupe by `(kind, id)`** (`kind` = `message` or `timeline`; `conversation` events are snapshots, the newest wins). Within one connection, a row is never sent twice.
- A row that commits more than `SSE_LOOKBACK_S` after its id was taken can be missed by a live stream; C1.3 rule 15 is what keeps that from happening, and the console's list reads (C6) always show it.
- Heartbeat: a comment line `: ping` every `SSE_HEARTBEAT_S` (default 15 s), so proxies keep the connection open.
- `retry: 3000` is sent first (the browser reconnects after 3 s).
- Every payload is masked exactly as in C6. `tms_api_key` never appears.
- **Never compressed (v2.3, F-02 request):** compression buffers SSE. The app adds no compression middleware. If one is ever added it must exclude `text/event-stream`; Starlette's `GZipMiddleware` (0.46) already does, and `tests/test_api_console.py` runs the live stream test with it added and `Accept-Encoding: gzip`, checking that the response has no `Content-Encoding`. A reverse proxy in front must not compress it either (`X-Accel-Buffering: no` is sent for nginx-style proxies).

**B-10 implementation notes (v2.1, R-06 F5).**
- The stream is an **async generator** that waits with `await asyncio.sleep(SSE_POLL_S)`, never `time.sleep`.
- Each poll opens a **short-lived** DB session inside `starlette.concurrency.run_in_threadpool` (read, build the masked payloads, close), and returns plain dicts. **The stream never holds a pooled DB connection or a threadpool token between polls or for the life of the stream**: with the default pool (5 + 10 overflow on Postgres) and 40 threadpool tokens, a handful of open consoles would otherwise starve the eval hooks.
- The per-connection "sent" set only needs to hold `(kind, id)` pairs from the look-back window; prune older ones.
- The generator stops when the client disconnects (`await request.is_disconnected()` each loop).

**B-10 acceptance criterion added by R-06 (for the planner to copy into PLAN):** a test streams a row with a higher id, then commits a row with a **lower** id (a transaction opened before and committed after), and shows the lower row is delivered on the same connection within `SSE_LOOKBACK_S`, exactly once; and that after a reconnect with the last cursor, look-back rows at or below it are re-sent (so the client's `(kind, id)` dedupe is exercised).

### C7.2 Polling fallback: `GET /api/console/changes`
For browsers or proxies where SSE fails (F-02 AC2: after 2 failed reconnects within 30 s, poll every 3 s).

**Auth:** Basic. **Query:** `after` (required cursor), `conversation_id` (optional; same scope rules as C7.1), `limit` (1–500, default 200).

**Response 200:**
```json
{
  "items": [
    {"event": "message", "id": "m121-e340", "data": {"id": 121, "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "role": "customer", "text": "haan sahi hai", "language": "hinglish", "created_at": "2026-12-23T04:26:00Z", "author": null, "delivered": true}}
  ],
  "cursor": "m121-e340",
  "more": false
}
```
The `items` carry the same events as the stream, in the same order. When `more` is true, the client calls again at once with the new `cursor`. A row committed late is covered by the same look-back rule. The server cannot dedupe across calls: every call re-sends the look-back rows at or below `after` (v2.1), and the client dedupes by `(kind, id)` as for the stream.

---

## C8 Demo: play-customer, live sandbox NDRs, chaos (B-09; built by B-11)

Router `app/api/demo.py` (new, added by B-11), prefix `/api/demo`. **Auth:** Basic (C6.0). **Flag:** `ENABLE_DEMO` (new setting, default false). With it off, every `/api/demo/*` route is 404 `{"detail":"Not Found"}`, checked before the body is read (as in C4.2).

**D1(c), decided: the demo uses the real sandbox with our `TMS_API_KEY`, paced.** The **demo tenant** is `key_fingerprint(TMS_API_KEY)`. If the key is empty, demo routes return 503 `{"detail":"demo_not_configured"}`. No model change is needed.

**The demo marker (v2.1, R-06 F2).** A shipment was **created by the demo** when its **earliest** `ndr_received` event (lowest id for that `shipment_id`) has `source: "demo"`; C8.2 records it. A **demo conversation** is a `channel == "web"` conversation whose shipment carries the marker. One helper decides it, `app.api.demo.is_demo_conversation(session, conv) -> bool` (new, added by B-11), and C6.5 (`delivered`), C8.3, C8.4 and C8.5 all use it.
- **Scoping by tenant is not enough.** The organisers may run the eval with the same key as `TMS_API_KEY` (not verified; assume they might), and then their shipments, our poller's and the demo's all share one tenant. The marker is what separates them. An `eval` conversation is never a demo conversation, even on a demo-created shipment.

**Where the key lives and what it may do (D1(c) option (i), decided; amends D1(e)).**
- `TMS_API_KEY` is set as a Render env var (the user sets it). On the host it is used **only** by the demo tenant: the C8 endpoints and the retry job resuming ops of demo conversations (C3.4 `_default_client`: a non-`eval` op uses `TMS_API_KEY`). The eval hooks never use it (each organiser key is its own tenant, C2.1).
- **Coexistence with D1(e):** D1(e) said the host does not need our key. It is now amended to "the key is on the host **for the demo only**". `POLL_ENABLED` stays **false**, so the poll job is not registered (C3.11: it needs `POLL_ENABLED` *and* the key), B-16 auto-start stays off with it, and the webhook stays unmounted until `WEBHOOK_SECRET` is set (D1(d), B-15). Setting the key alone starts no background TMS traffic: the retry job only touches ops that already exist.
- **Only fresh sandbox NDRs.** The demo creates its shipments with `POST /v1/sandbox/ndr` (`client.create_sandbox_ndr`) and drives only conversations it created (C8.3 scope). It never reads the feed, never starts a conversation on a seeded or organiser shipment, and never writes to an AWB it did not create. That matches the approved live-write scope (writes only on fresh NDRs from `POST /v1/sandbox/ndr`).
- **Own budget (v2.1, R-06 F6).** Demo TMS traffic has its own budget on top of the shared limiter: at most `DEMO_BUDGET_PER_MIN` (default **20** since v2.5.2, was 12) requests per rolling 60 s, per process. Each demo route reserves its worst case **before** it calls `get_client`; if the reservation does not fit, it returns **429** `{"detail":"demo_rate_limited"}` with `Retry-After` (seconds until it fits) and makes no TMS call. Reservations: `POST /api/demo/ndrs` = 2 (create + read); `POST /api/demo/conversations/{id}/messages` = 4 (one write path: pre-check, two attempts, read-back; a read turn uses fewer); slot options, config and chaos = 0. A reservation is charged in full even if the turn used less (simple and conservative). 20 fits one create and four customer turns in a minute, enough for an address correction with its confirmation (12 made the "yes" wait), and stays under D1(c)'s 25/min. It leaves at least 8 of the key's 28 slots per minute for everything else; `ENABLE_DEMO=false` during the organisers' evaluation frees them all. The retry job's resumes of demo ops are not counted here; they use the shared limiter as before.
- **Paced within the 30/min limit.** Every demo call goes through `get_client(TMS_API_KEY)`, so it shares that key's one limiter (28 per 60 s, C2.3) with the retry job: creates and reads keep the read headroom (8 slots stay free for writes), writes go through `outbox.execute` as always. On top of that, creates are limited to one per `DEMO_MIN_INTERVAL_S` (C8.2). Worst case per demo conversation: 2 requests to create, at most 1 pincode read per turn, and per write 1 pre-check + attempts + read-back. That is well under 28/min at one create every 20 s.
- **The key never leaves the server:** it is never in a response, an SSE event, the static frontend bundle, a log line or the DB (`Conversation.tms_api_key` stays null for `web` conversations). The browser only talks to `/api/demo/*`.
- **Runbook (v2.1, R-06 F6): set `ENABLE_DEMO=false` on the host for the organisers' evaluation window**, and back to true only after it. This removes every demo request from our key's budget while they test; nothing else changes. (To be copied into `docs/DEPLOY.md` by B-08/B-11.)
- **CSRF:** the `POST` routes below also pass the C6.1 checks (403 `csrf_rejected`).
- **B-11 acceptance criterion added by R-06 (for the planner to copy into PLAN):** B-11's isolation tests run with the eval key **equal to** `TMS_API_KEY` (one tenant, one shared `TmsClient`). With chaos at 1.0: an eval conversation on that key books once with no injected loss; C8.3/C8.4 return 404 for it and for a `web` conversation the poller started on the same tenant; ops send on that poller conversation returns `delivered: false`; the demo budget's 429 does not block the eval hook.

### C8.0 As built (B-11, v2.5): details the text left open
Additive; no published field or status code changed.
- **Validation order, every demo route:** auth (C6.0: 401/429/503 from the middleware) → `ENABLE_DEMO` (404 `{"detail":"Not Found"}`, before the body is read) → CSRF on `POST` (403 `csrf_rejected`, C6.1) → `TMS_API_KEY` empty: 503 `demo_not_configured` (**every** demo route, `config`, `slot-options` and `chaos` included) → conversation id (404 `conversation_not_found` for a non-uuid, unknown or non-demo id) → body (422 `invalid_request`) → pacing and budget (429 `demo_rate_limited`) → the work.
- **Bodies:** every `POST` takes a JSON object (`Content-Type: application/json`, C6.1); C8.5 and C8.6 accept `{}` plus their own keys. Unknown keys are ignored; input is never echoed.
- **C8.2:** `reason_code` and `language` must be exactly one of the `config` values; `customer_name` is stripped, 1–40 characters, letters (any script) and spaces only, at least one letter; missing or `null` means `"Demo Customer"`. The pacing interval is checked first, then the budget; a create that passes both is charged (interval and 2 budget units) even if the sandbox call then fails. Any `TmsError` from the create or the read (including 401/403) is 503 `tms_unavailable` with `Retry-After: 5`; nothing is stored. `messages` are the conversation's agent messages after the start, as C6.5 items (masked like every C6.5 item, `delivered: true`).
- **C8.3:** `text` must be a string with at least one non-space character (else 422); it is cut to 4,000 characters. The reply list holds the `agent` messages this turn stored (ids above the conversation's last message id before the turn), as C6.5 items.
- **Budget 429:** `Retry-After` is the whole seconds (at least 1) until the reservation fits. The budget and the create interval are in memory, per process, and reset on restart.
- **Who may be driven:** `is_demo_conversation(session, conv)` is `conv.channel == "web"` and the shipment's earliest `ndr_received` event has `source: "demo"`. One rule, in `app.ingest.service.is_demo_conversation`, re-exported as `app.api.demo.is_demo_conversation` (the name C6.5 and C8 use) and used by the outbox chaos check too.

### C8.1 `GET /api/demo/config`
```json
{"enabled": true, "reason_codes": ["CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "CUSTOMER_REFUSED", "COD_NOT_READY"], "languages": ["en", "hi", "hinglish", "ta"], "min_interval_s": 20, "budget_per_min": 20, "chaos": {"lost_response_rate": 0.0}}
```

### C8.2 Create a demo NDR: `POST /api/demo/ndrs`
**Request:** `{"reason_code": <one of config.reason_codes>, "language": <one of config.languages>, "customer_name": "<optional, 1–40 letters and spaces; default \"Demo Customer\">"}`. Use made-up names only.

Flow: reserve 2 from the demo budget (above) → `client = get_client(TMS_API_KEY)` → `client.create_sandbox_ndr(reason_code, language, customer_name)` (1 sandbox call: it creates a fresh NDR, never a write on an existing shipment) → `client.get_ndr(awb)` → `upsert_ndr(s, tenant, ndr, source="demo")` → `start_conversation(s, shipment, channel="web", tms_shipment=None)`. That is 2 requests on our key's shared limiter (C2.3), with default read headroom so writes keep their slots.
- **Recording the marker (v2.1):** `upsert_ndr(..., source="demo")` writes the `ndr_received` event with `source: "demo"`. The route requires that **no `Shipment` row existed** for (demo tenant, AWB) before the upsert (`upsert_ndr` returns a new row). If one did, the route returns 503 `tms_unavailable`, starts no conversation, and logs it; it never marks someone else's shipment as a demo shipment. **One exception (v2.6.4):** with the webhook registered (B-15) the TMS may deliver the new NDR before this request stores it. When the webhook's `ndr_received` for the same `ndr_id` is the row's only timeline event and it has no conversation, `app.ingest.service.claim_for_demo` takes the row over: fields refreshed from `get_ndr`, that event's `source` becomes `"demo"` with `via: "webhook"`. A lost insert race is retried once.

**Pacing:** at most one create every `DEMO_MIN_INTERVAL_S` (new setting, default 20 s) per process; an earlier call gets 429 `{"detail":"demo_rate_limited"}` with `Retry-After`. That keeps the demo well inside 30 requests/min and leaves room for the poller and the retry job.

**Response 201:**
```json
{"conversation_id": "0b7e9d4c-2a1f-4c3e-9d8b-7a6f5e4d3c2b", "awb": "DLVSAMPLE100777", "language": "hi", "messages": [{"id": 501, "role": "agent", "text": "नमस्ते! आपका ऑर्डर डिलीवर नहीं हो पाया। हम दोबारा कब आएं?", "language": "hi", "created_at": "2026-12-23T05:00:01Z", "author": null, "delivered": true}]}
```

| Status | `detail` | When |
|---|---|---|
| 422 | `invalid_request` | bad reason code, language or name |
| 429 | `demo_rate_limited` | inside the pacing interval, or the demo budget (`DEMO_BUDGET_PER_MIN`) is used up (header `Retry-After`) |
| 503 | `tms_unavailable` | the sandbox call failed or the rate budget is not there (header `Retry-After: 5`); nothing persisted |
| 503 | `demo_not_configured` | `TMS_API_KEY` empty |

### C8.3 Play the customer: `POST /api/demo/conversations/{id}/messages`
**Request:** `{"text": "<string; truncated to 4,000 characters>"}`. Same path as the eval message hook (C4.4): conversation lock (`CONVERSATION_LOCK_WAIT_S`), `client_for_conversation`, `handle_customer_message`, D10 bounds.
- **Only demo conversations** (`is_demo_conversation`: `channel == "web"` and the demo marker; changed in v2.1, R-06 F2). Any other id is 404 `conversation_not_found`: every `eval` conversation, and every `web` conversation on a shipment the demo did not create, even in the demo tenant.
- Reserves 4 from the demo budget before `client_for_conversation` (429 `demo_rate_limited` otherwise).
- While taken over, the reply list is empty (C1.3 rule 9); the ops reply arrives through C7.

**Response 200** (C6.5 message items for the agent replies of this turn; may be empty):
```json
{"messages": [{"id": 503, "role": "agent", "text": "गुरु, 24 दिसंबर, सुबह। सही है?", "language": "hi", "created_at": "2026-12-23T05:00:40Z", "author": null, "delivered": true}]}
```
Errors: 404 `conversation_not_found`, 422 `invalid_request`, 429 `demo_rate_limited`, 503 `conversation_busy` (`Retry-After: 5`).

The chat page reads earlier messages and ops messages through C6.5 and C7 (the same Basic credentials).

### C8.4 Slot chips: `GET /api/demo/conversations/{id}/slot-options`
Every bookable `(date, slot)` at request time (`app.agent.slots.valid_options(now)`), labelled in the conversation's language (`format_date_slot`). `text` is what the chip sends as the customer message (the same label); the NLU parses it like typed text.
```json
{"language": "hi", "options": [{"date": "2026-12-24", "slot": "morning", "label": "गुरु, 24 दिसंबर, सुबह", "text": "गुरु, 24 दिसंबर, सुबह"}, {"date": "2026-12-24", "slot": "afternoon", "label": "गुरु, 24 दिसंबर, दोपहर", "text": "गुरु, 24 दिसंबर, दोपहर"}]}
```
Same 404 rule as C8.3 (demo conversations only); no TMS call, so no budget. (The labels above are illustrative; the real strings are whatever `format_date_slot` returns.)

### C8.5 Chaos: `GET /api/demo/chaos`, `POST /api/demo/chaos`
**Request (POST):** `{"lost_response_rate": <number 0.0–1.0>}`. **Response (both):**
```json
{"lost_response_rate": 0.5, "scope": "demo_conversations"}
```
- **Effect (B-11):** the response of a write **that succeeded** at the TMS is dropped with this probability, so the outbox has to recover by a same-key retry (replay → `succeeded`, `replayed: true`) or a read-back (`verified`). It never creates a second booking.
- **Where it is injected (changed in v2.1, R-06 F2): at the outbox call site, never inside the shared `TmsClient`.** `outbox` (in `_dispatch`, right after `client.write` returns a 2xx) discards that response and continues exactly as for a lost response (the uncertain path: read back, then re-send under the same Idempotency-Key). It does so only when the op's `conversation_id` is a **demo conversation** (the marker above, resolved once per `execute` from the DB; off in `resume`, v2.6.2). The `TmsClient` is shared by every user of the key, eval conversations included when the organisers use our key, so chaos in the client would leak into the eval. The chaos rate lives in process memory, read through one function (`app.writeback.chaos.lost_response_rate()`, new, added by B-11; outbox-side, backend-owned).
- **Scope:** only writes of demo conversations. **Eval conversations are never affected, whatever key they use**: B-11 AC1 (R-07) proves it with the eval key equal to `TMS_API_KEY` (above).
- The setting is in memory: it resets to 0 on restart and is not persisted.
- Errors: 422 `invalid_request` (not a number, a boolean, NaN, or outside 0.0–1.0).
- **As built (v2.5).** `app.writeback.chaos.lost_response_rate() -> float`, `set_lost_response_rate(rate: float) -> float`, `applies(session, conversation_id) -> bool` (rate above 0 **and** a demo conversation; the DB is read only when the rate is above 0) and `drop() -> bool` (one draw). `outbox._dispatch` resolves `applies` once per execution (one `execute`; never in a `resume` by the retry job, v2.6.2, R-08 L3), for the executing conversation **and** the op's own one; both must be demo conversations (v2.5.2, R-07 F3: an eval conversation can re-use a demo op under the same key). On a draw, the first 2xx of that execution is discarded (at most one injected loss per execution), the op's `attempts` counts it, and the outbox continues as for a lost response: one interim read-back (no retries, at most one write-attempt timeout); if the write is visible, `verified` (`response {"verified_from": "interim_read"}`); otherwise one re-send under the **same** Idempotency-Key, whose replayed 2xx is `succeeded` with `replayed: true`. If those fail, the normal uncertain path follows (final read-back, `failed`/`unconfirmed`). The resulting `writeback_*` event carries `chaos_lost_response: true` (new optional key) so the decision trace can show it. Without TMS errors that is at most 4 requests per write (pre-check, write, read, re-send), inside C8.3's reservation of 4.

### C8.6 Non-responder follow-up: `POST /api/demo/conversations/{id}/remind` (B-11, v2.5)
The demo panel's "Non-responder follow-up" action (R-00c F8/N3). It runs the **real** C-07 reminder for one demo conversation through the server, so the reminder text, event and state change are the ones a silent customer would get; the frontend never renders a reminder template itself.
- **Auth:** Basic (C6.0) plus the C6.1 CSRF checks. **Flag:** `ENABLE_DEMO` (404 when off). **Request:** `{}`.
- **Only demo conversations** (`is_demo_conversation`); any other id is 404 `conversation_not_found`, eval conversations included.
- **Flow:** `conversation_lock(id, CONSOLE_LOCK_WAIT_S)` (503 `conversation_busy` with `Retry-After: 5` when busy) → load the conversation fresh → 409 `reminder_already_sent` if `reminder_sent_at` is set → `app.agent.orchestrator.remind_now(session, conv, now, ignore_quiet_hours=True)` (C1.1; quiet hours are bypassed **for demo conversations only**) → commit when it returns truthy, roll back otherwise.
- **Effects** (all from the orchestrator, C-07 rules): one `reminder` agent message in the conversation's language (template `reminder`, naming the first and last bookable dates), a `reminder` event `{message_id}` plus `pending_dropped: true` when an open confirm-back was dropped (web rule, C3.2: a later "yes" no longer confirms it), `reminder_sent_at = now`. No TMS call, no LLM call, no budget charge. With no bookable day to name nothing is sent: 409 `reminder_not_sent` (corrected v2.5.2; the `no_reply` handoff stays the scheduled `tick`'s job, C3.2).
- **Response 200:** the agent messages the call stored, as C6.5 items, and the marker:
```json
{"messages": [{"id": 512, "role": "agent", "text": "Reminder: we can deliver your order between Thu 24 Dec and Sat 26 Dec. Which day suits you?", "language": "en", "created_at": "2026-12-23T05:10:00Z", "author": null, "delivered": true}], "reminder_sent_at": "2026-12-23T05:10:00Z"}
```
  (The text above is illustrative; the real one is the `reminder` template's.) The same message also reaches the chat page through C6.5 and C7, like any agent message.
- **Errors:**

| Status | `detail` | When |
|---|---|---|
| 403 | `csrf_rejected` | a C6.1 CSRF check failed |
| 404 | `Not Found` | `ENABLE_DEMO` is false |
| 404 | `conversation_not_found` | unknown or non-uuid id, or not a demo conversation |
| 409 | `reminder_already_sent` | the conversation already had its reminder (at most 1, C1 `tick` rules); a second call always gets this |
| 409 | `reminder_not_sent` | `remind_now` declined: the conversation is closed, resolved or taken over, opted out, not the shipment's newest open conversation, or the customer spoke last; nothing changed |
| 422 | `invalid_request` | body not a JSON object |
| 501 | `not_available` | the orchestrator has no `remind_now` yet (C-09 not merged); nothing changed |
| 503 | `conversation_busy` | the conversation lock was not acquired in `CONSOLE_LOCK_WAIT_S` (`Retry-After: 5`) |
| 503 | `demo_not_configured` | `TMS_API_KEY` empty |
| 500 | `internal_error` (+ `error_id`) | unexpected exception (C6.2), rolled back |

- **Consumer:** F-04 AC5 (the demo-panel button calls this route, then shows the returned message in the chat; F-06 adds voice on top). Voice and text both come from the server.

---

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
- **v1.3 (Tue 22 Dec 2026, B-fix4 + B-05; additive except where marked).** Pending gate R-05.
  - **Silent-failure fixes (C3.4, C2.6, C3.5):** H1 a 2xx whose summary lacks the write is read back (`verified` or `unconfirmed`, reason `summary_mismatch`); H2 nothing escapes `execute`/`resume` (`unconfirmed`, `landed="unknown"`, reason `internal_error`, `error_id`); H3 an `opt_out` lock timeout stores a `pending` intent for the retry job (**exception to C1.2 step 3 / R-01 N2, which still hold for every other action**); M1 error ids and frame summaries in 500 and outbox logs (C4.2); M2 the `tms_state_unknown` start keyword (C1.1, transition via `accepts_kw`); M6 lock-timeout `landed`, dispatch undo when nothing was sent; L2 explicit error in `ensure_op`.
  - **R-04 fixes:** F2 rate headroom for writes and a conditional start shipment read (C2.3; probe6: 8/10 book, was 3/10); F3 read back before each re-send (C2.3; probe3: 5.0 s, was 20.0 s); F7 simultaneous starts on a new AWB both 200 (C4.3); F1 soft `unclear` handoff (C3.2, lead decision; behaviour owned by the orchestrator).
  - **Breaking (status codes, flagged in place):** C4.3 an unparseable 2xx `get_ndr` body is 502 `tms_error` (was 503 `tms_unavailable`); C4.4 adds 503 `conversation_busy` after the bounded 60 s lock wait (was an unbounded wait). `/health` `"orchestrator"` reports `"missing"` instead of `"stand-in"` (C3.11). Consumers: B-07 live smoke, I-01, the console (if it reads `/health`).
  - **Conversation-side fix round (lead decisions, recorded here):** C1.3 rule 6 (`landed="no"` → `write_not_sent`, never `write_unconfirmed`), rule 14 exception (one retry offer, `confirm_retry_reattempt`, same key), C1.1 `tms_state_unknown` (the orchestrator still greets), C3.2 (unconfirmed opt-out → `HANDOFF`, `outcome=opt_out`; soft `unclear`), C3.5 (events `handoff_resumed`, `write_not_sent`, `context_corrupt`; handoff reasons `opt_out_unconfirmed`, `local_op_unreadable`, `local_booking_not_in_tms`, `booking_not_confirmed`; handoff keys `soft`, `status`, `op_id`; `conversation_started.tms_state_unknown`), C3.6 TMS-only booking `outcome_json` `{"action": "reattempt", "op_id": null, "payload": ..., "source": "tms"}` (unchanged from v1.2). Detail payloads for the new events are the orchestrator's; consumers ignore unknown keys.
  - **B-05 built:** `outbox.resume` with read-back-only rules (superseded NDR widened to every action except `opt_out`), the scheduled retry job (selection, D9 window, cap counted by failure events, lock timeout 0, conversation update and reconcile), polling with `status=open`, a cursor and optional headroom, the pincode cache, ten settings (C3.9), and the stand-in deleted (C1; startup fails with the hooks on and no orchestrator).
- **v1.3.1 (Tue 22 Dec 2026, R-04 N1–N3 fix round; lead decisions).** Pending gate R-05.
  - **Breaking (retry rule, C3.4, C1.3 rule 14):** an execution that ends `failed`/`unconfirmed` with `landed="no"` (except `opt_out`) is never retried by the retry job: no `next_retry_at`, `last_error` prefixed `not_sent: `, excluded by `due_ops`. Only the customer's "yes" re-sends it. Before, it was scheduled like any failure. Consumers: the orchestrator (rule 14 offer, `write_not_sent` copy), ops (such ops now stay `pending`/`failed` with no schedule until cancelled or re-confirmed).
  - **Additive:** `outbox.cancel_unsent(session, shipment, *, reason)` (C3.4; `False` when the shipment lock stays busy for 2 s), event `writeback_cancelled` (C3.5); `update_conversation` calls `app.agent.orchestrator.apply_retry_success(session, conv, op)` when it exists (C1.2); `RateLimiter.pause` / `write_waiters` / `acquire(conditional=)`, `send`/`get_ndr(conditional_headroom=)` (C2.2).
  - **Behaviour (C2.3, C4.3):** a 429 pauses the key's shared limiter until Retry-After (≤ 60 s); the start's `get_ndr` keeps the 8-slot write headroom only while a write is queued. probe6: N=10 0 starts 503 / 8 bookings (unchanged); N=20 0 starts 503 / 2–3 bookings (was 1 / 4).
- **v1.3.2 (Wed 23 Dec 2026, R-04 N3 follow-up; additive, flagged in C1.2).** `apply_retry_success` now runs once per op even when the conversation was busy at success time and its outcome became firm meanwhile, or when the hook raised: `outbox.resume` tags its ok event `via: "retry"`, the hook's run is marked by a `retry_applied` event (the outbox writes one if the hook did not), and `reconcile_conversations` also selects retry-job successes without that marker, whatever the outcome (C1.2, C3.4, C3.5). Without the hook nothing changes. Consumers: the orchestrator (its hook already writes `retry_applied`; no change needed), the console (renders `via`).
- **v2.0 (Wed 23 Dec 2026, B-09; additive).** C6 console API (auth per D5 option A, decided, with `CONSOLE_USER`/`CONSOLE_PASSWORD`; masking; inbox filters, sort and pagination; detail; messages and the ops composer with F14 409/422; decision-trace timeline with categories; takeover/hand-back; metrics with definitions and targets; TMS health for B-13), C7 SSE (`Last-Event-ID`, cursor, look-back, heartbeat) and polling fallback, C8 demo (D1(c) option (i): `TMS_API_KEY` on the host for the demo only, fresh `POST /v1/sandbox/ndr` NDRs only, paced on the shared limiter; `POLL_ENABLED` stays false, D1(e) amended; play-customer; slot chips; chaos scoped to the demo tenant). C3.5 gains `ops_message` and the `guard_blocked` keys `source`/`by`; C3.11 `/health` gains `console_auth` (B-08). No model change needed; new settings listed in the index. C1–C5 otherwise unchanged. For gate R-06.
- **v2.1 (Wed 23 Dec 2026, R-06 fixes to C6–C8 + C-05b catch-up; lead decisions). Breaking changes are flagged.**
  - **F1 hand-back (C6.7, C6.7.1, C3.2, C3.5):** the hand-back route calls the orchestrator's `on_hand_back(session, conv, *, now=None) -> None` (lazy `getattr`, under the conversation lock, same transaction; a raising hook rolls the hand-back back, 500). It drops `pending`, moves `AWAITING_CONFIRMATION` → `COLLECTING`, marks a `HANDOFF` with no unresolved op soft (`"hand_back"`), leaves `CLOSED` alone. Takeover changes nothing else. New event `hand_back_applied {from_state, to_state, pending_dropped}`. Built by C-05b.
  - **F2 demo scope (C8, C6.5):** demo conversations are identified by the shipment's earliest `ndr_received` having `source: "demo"` (`is_demo_conversation`), not by tenant. C8.3/C8.4 serve only those; C8.2 refuses to mark an existing shipment. **Breaking (C6.5):** `delivered` is `true` only for demo conversations, `false` for other `web` conversations. C8.5 chaos moves from the shared `TmsClient` to the outbox call site, keyed on the marker (`scope: "demo_conversations"`). B-11 AC: isolation tests run with the eval key equal to `TMS_API_KEY`.
  - **F3 auth (C6.0, C6.2):** one deny-by-default ASGI middleware; allowlist only `GET /health`, `/api/eval/`, `/api/webhooks/tms/` when mounted. API docs off unless `ENABLE_API_DOCS`. `CONSOLE_PASSWORD` under 12 characters = not configured (503). 401s rate-limited per IP (`AUTH_FAIL_MAX`, 429 `too_many_auth_failures`). `require_console_user` is replaced by `console_user` (reads the middleware's state). B-08 AC list added.
  - **F4 CSRF (C6.1, C6.2):** state-changing console and demo routes check `Sec-Fetch-Site`, `Origin`, `Content-Type: application/json` and `X-Console: 1`; 403 `csrf_rejected`. **Breaking:** takeover and hand-back need the JSON body `{}`. Consumers: F-02/F-03 API client.
  - **F5 SSE (C7, C1.3 rule 15):** `SSE_LOOKBACK_S` 5 → 60 s; look-back rows at or below the cursor are re-sent on reconnect and on every `/changes` call, and clients dedupe by `(kind, id)` (**breaking for clients that relied on "no duplicates on reconnect"**). New C1.3 rule 15: no flushed row stays uncommitted across an LLM call (C-05b already commits the inbound message before `understand()`). B-10 implementation notes (async generator, short-lived sessions in `run_in_threadpool`, no held connection) and an AC for a late lower id.
  - **F6 demo budget (C8):** `DEMO_BUDGET_PER_MIN` = 12 per rolling 60 s, reserved before `get_client` (create 2, message 4), 429 `demo_rate_limited`. Runbook: `ENABLE_DEMO=false` during the organisers' eval window.
  - **F7 metrics (C6.3, C6.3.1, C6.8), breaking for F-02/F-03/F-05:** `rto_rate` → `rto_requested_rate`, removed from targets with `rto_rate_baseline`; `rto_cost_avoided_inr` dropped; `inr_at_risk` → `cod_and_rto_cost_at_risk_inr` (field and sort key) with a stated meaning; new `first_contact_from_ingest_within_30m` (from `Shipment.created_at`).
  - **F8 outbox (C1.2, C3.5), built with tests:** the `retry_applied` marker is re-checked in `_apply_hook` under the lock before the hook runs; a raising hook leaves a `retry_hook_failed {op_id, error_id}` event in its own commit; 3 of them stop the hook for that op (shown in C6.6 category `retry`, "conversation not updated").
  - **F9 (C6.5):** example ops text is neutral; ops send returns `warnings` (`booking_claim_without_confirmed_op`), a warning, never a block.
  - **C-05b catch-up (lead-approved):** `handoff_resumed.reason` (`unclear`/`hand_back`), `intent.address_note`, handoff reason `cancel_unconfirmed` listed (and `tms_unavailable` for a failed pincode read); C3.4 address payload from the orchestrator is `{line1, landmark?, pincode}`, the outbox fills `city` from `Shipment.address_city` (known limitation until C-10: a new pincode in another city keeps the old city).
- **v2.2 (Wed 23 Dec 2026, B-16; additive).** New C2.7: auto-start conversations for fresh NDRs of our own tenant, behind `AUTOSTART_ENABLED` (default off) and only with an ingest source (polling or the webhook). One entry point for poll and webhook (`AutoStarter.on_new`) plus a scheduled `sweep`. Skips NDRs attempted before service start (120 s skew allowance), demo shipments, NDRs older than `AUTOSTART_MAX_AGE_MIN`; local opt-out checked before any TMS call; the TMS shipment read is an optional read (C2.3) and a skipped/failed read defers the start instead of greeting blind. At most one start per (tenant, AWB, ndr_id): `auto_start` marker event plus conversation-after-NDR check, decided under the shipment lock. C1.2 lock note (auto-start takes the shipment lock; order unchanged), C3.5 event `auto_start`, C3.9 settings, C3.11 `autostart` job and `/health` `"autostart"`, C6.6 category `ingest` gains `auto_start`. No model change. Consumers: B-10 (category, timeline rendering), B-11 (demo NDRs are skipped through the C8 marker), B-15 (webhook may call `on_new`), C-07 (the auto-started greeting sets `first_contact_at`; reminders apply as for any `web` conversation).
- **v2.3 (Tue 22 Dec 2026, B-10 + C-07 wiring + conversation-side additions; additive).**
  - **B-10 built C6.1–C6.8 and C7** as written (C6.9 stays 404 for B-13). New C6.10 records the details the text left open (validation order, masking key list, SLA `resolve_due_at`, metrics rounding and window, stream scope and paging). `console_user` is 401 without the middleware's state (fail closed until B-08). Settings `CONSOLE_LOCK_WAIT_S`, `SLA_FIRST_CONTACT_MIN`, `SLA_RESOLVE_MIN`, `RTO_COST_INR`, `MESSAGE_COST_INR`, `SSE_POLL_S`, `SSE_LOOKBACK_S`, `SSE_HEARTBEAT_S` listed in C3.9.
  - **Tick job (lead request):** `tick` is registered with the scheduler whenever it runs (`tick_active` = `retry_active`), every `TICK_INTERVAL_S` (60 s), with `max_instances=1`, `coalesce=True` and error-id logging; `/health` `"tick"` (C3.9, C3.11, C1.2 table).
  - **Conversation side (lead-approved):** C3.2 no-reply handoff (soft unless taken over; eval reminders keep the confirm-back, web reminders drop it; `last_agent_at` = the turn's `now`); C1 quiet hours 21:00–09:00 IST and at most 1 reminder (orchestrator constants); C3.5 handoff reason `address_unclear`, third identical re-ask → `unclear` (soft if no op), `no_reply` handoffs carry `soft: true`, `reminder.pending_dropped`, `handoff_resumed.reason` `no_reply`; C3.4 the orchestrator drops a trailing `line1` segment equal to the city. The template-driven `visit_time_info` reply needs no contract change.
  - **F-02 requests (additive):** C6.5 message items gain `delivered` (bool; rule in C6.5); C6.3.1 the `cod_and_rto_cost_at_risk_inr` sort is built by B-10 (not deferred); C6.1 the Origin check behind a proxy, with `CSRF_TRUSTED_ORIGINS` for a local dev proxy (empty in production); C7.1 the stream is never compressed.
  - **Eval hooks fix (lead-reported, hooks + chaos seed 31):** the 503 was the start's `tms_unavailable` after one all-500 retry round on `GET /v1/ndr` in a few ms; the start now makes one more round (C4.3). Also, only the conversation-lock acquisition of the message route is `conversation_busy`; anything raised inside a turn is a 500, and shipment-lock waits stay honest `unconfirmed` replies (C4.4).
- **v2.4 (Tue 22 Dec 2026, B-08: auth and safety middleware).**
  - **C6.0 built:** `ConsoleAuthMiddleware` (pure ASGI, deny by default, canonical-path allow-list, constant-time compare, 503 fail-closed under 12 characters, `WWW-Authenticate` on 401, per-IP failure limit) and the every-route allow-list test. **Flagged change:** the limiter's IP is `client_ip(scope, AUTH_TRUSTED_PROXY_HOPS)` (N-th `X-Forwarded-For` entry from the right; Render 1), not uvicorn's `scope["client"]`, because Render needs `--forwarded-allow-ips "*"` and uvicorn then picks the client-chosen leftmost entry. **Flagged clarification:** requests without any `Authorization` header are 401 but not counted. New settings `AUTH_FAIL_WINDOW_S`, `AUTH_TRUSTED_PROXY_HOPS`.
  - **C6.0.1 webhook:** secret in the path (`/api/webhooks/tms/{secret}/ndr`) or `X-Webhook-Secret` on `/api/webhooks/tms/ndr`; at least 16 characters to mount; checked before the body is read; 404 otherwise; redacted from logs. **Breaking for nobody yet** (B-15 registers it): the bare `/api/webhooks/tms/ndr` without the header is now 404.
  - **C6.0.2 CORS:** default empty (was `"*"`); `*` ignored; credentials never allowed. **C6.0.3** security headers, with `Permissions-Policy: microphone=(self)` (R-00c F12).
  - **C6.11 (additive, F-03 request):** `GET /api/console/me` → `{"user"}`, behind auth.
  - **C3.11:** `/health` gains `"console_auth"`, `"webhook"`, `"commit"` (R-00c F9). **C4.2:** error ids start with a letter a–f (still 12 hex characters), so the PII log filter no longer turns `52817b92a4b0` into `[NUM]b92a4b0`.
  - Deploy: the Dockerfile runs uvicorn with `--proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"`; `render.yaml` presets `FORWARDED_ALLOW_IPS=*`, `AUTH_TRUSTED_PROXY_HOPS=1` and lists `CONSOLE_USER`, `CONSOLE_PASSWORD`, `WEBHOOK_SECRET` by name.
- **v2.5 (Wed 23 Dec 2026, B-11: demo endpoints, static serving; additive).**
  - **C8 built** (`app/api/demo.py`, `app/writeback/chaos.py`). New C8.0 records what the text left open: validation order, `demo_not_configured` on every demo route, body rules, budget `Retry-After`, the one demo rule (`app.ingest.service.is_demo_conversation`, re-exported by `app.api.demo`). C8.5 as built: one injected loss per execution at most, interim read-back then same-key re-send, event key `chaos_lost_response: true`.
  - **New C8.6** `POST /api/demo/conversations/{id}/remind` (R-00c N3, consumer F-04 AC5): the real C-07 reminder for one demo conversation, quiet hours bypassed for demo only, 409 `reminder_already_sent` on a second call, 409 `reminder_not_sent`, 501 `not_available` until the orchestrator has `remind_now`.
  - **New C1.1 hook** `remind_now(session, conv, now, *, ignore_quiet_hours) -> bool`, provided by **C-09** (flushes, never commits; falsy = nothing changed). Looked up lazily, so B-11 and C-09 merge in either order.
  - **C3.11:** `demo_active`; `retry_active` (and so `tick_active`) also covers `ENABLE_DEMO` with `TMS_API_KEY`; the static export is served from `FRONTEND_DIR` behind C6.0 auth (the chat page included), `/api/*` and `/health` take precedence; `/health` gains `"demo"`, `"frontend"`, and `"llm"` is now the effective provider (`"gemini"` only with a key; **behaviour change for readers of `"llm"`**: `"gemini"` without `GEMINI_API_KEY` now reads `"none"`).
  - **C3.5 (C-08, C-07 follow-ups):** `intent.llm` `{status, call_id, input_tokens, output_tokens, cost_inr}`; `handoff.message_id` on `no_reply`. C6.5's note on it updated.
  - **C3.9:** `ENABLE_DEMO`, `DEMO_BUDGET_PER_MIN`, `DEMO_MIN_INTERVAL_S` (built), `FRONTEND_DIR`, `LLM_TIMEOUT_S` (4.5, clamped at 5); `LLM_MODEL` default `gemini-3.5-flash-lite`.
- v2.5.1 (Tue 22 Dec 2026, R-05 backend fixes; flagged behaviour changes, no field added or removed):
  - **C6.0 (M2, flagged):** credentials are checked before the auth-failure limiter; the right password is never refused for its IP's failures; while blocked, failures are refused with 429 and not counted again. One-time `auth xff_shape` INFO diagnostic (entry count and a boolean, never an address). `HEAD /health` is 200 (L1; was 405 although C6.0 listed it as open).
  - **C6.5 (M1):** an ops send sets `last_agent_at` to the send time. **(L3)** `booking_claim_without_confirmed_op` also fires on "ho jayega", "pakka", "guarantee(d)" and the Hindi forms (warn-only).
  - **C6.10 masking (L2, flagged for F-0x):** the context's partial/pending address is a known address; customer messages are masked from the clause holding the first address cue to the end, as `[ADDR]`.
- v2.5.2 (Wed 23 Dec 2026, R-07 backend fixes; flagged, no field changed). C8: `DEMO_BUDGET_PER_MIN` default 20 (was 12). C8.5: chaos applies only when the executing conversation and the conversation that owns the op are both demo conversations. C8.6: no bookable day is 409 `reminder_not_sent`. C3.11: cache headers for the static export.
- v2.6 (Wed 23 Dec 2026, B-13: TMS health; additive, no published field renamed or removed).
  - **C6.9 built.** Added to the v2.1 shape: `since`, `tenants[].network_errors`. Clarified: the exact meaning of each counter, which errors set `last_error_*`, the order, the empty answer, and that a rejected key's counters stay listed (20 at most). The route no longer returns 404.
  - **C6.3.1:** worked examples, the input sources and the paging rule for `cod_and_rto_cost_at_risk_inr`. The sort, value and formula are B-10's, unchanged.
  - **C5 index:** the names B-13 added to `app.tms.client`.
- v2.6.1 (Wed 23 Dec 2026, C-11; additive). C3.5: handoff reason `prepaid_disabled`.
- v2.6.2 (Wed 23 Dec 2026, R-08 backend fixes; flagged, no field changed). C8.5: no chaos in `resume`. C3.5: `prepaid_disabled` wording.
- v2.6.3 (Wed 23 Dec 2026, C-11 follow-up; additive). C3.2 soft `prepaid_disabled`; C3.5 `soft` and `handoff_resumed.reason`.
- v2.6.4 (Wed 23 Dec 2026, B-15 follow-up; additive). C8.2: the demo takes over the row its own webhook stored first; `ndr_received` gains the optional key `via: "webhook"` there.
- v2.6.5 (Wed 23 Dec 2026; flagged). C6.0.1: a webhook event that is not an NDR is 422 `invalid_payload` (was 500); a lost insert race is retried once and answers 200. C8.2: the store step holds `shipment_lock(tenant, awb)`; busy is 503 `tms_unavailable`. Promise guard: new reasons `amount_return`, `cancel_fee`.
