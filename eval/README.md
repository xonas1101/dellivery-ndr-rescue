# Eval harness (C-06)

Replays the 300 gold conversations in `data/sample_conversations.jsonl` against the in-process mock TMS
and scores the outcomes. `eval/replay.py` is the only replay and scoring engine. `eval/run.py` is its CLI.
The tests (`backend/tests/test_eval_harness.py`) and later tasks (C-05a/b, I-01, C-12) all go through it.

```bash
ROOT=/c/Users/aarus/dellivery-ndr-rescue      # or your worktree
PY=$ROOT/.venv/Scripts/python
cd "$ROOT" && PYTHONIOENCODING=utf-8 $PY eval/run.py --mode orchestrator --chaos --seed 1
```

No `backend/.env`, no network. `run.py` points `DATABASE_URL` at a fresh temp SQLite file, sets
`LLM_PROVIDER=none` and `TMS_API_KEY=`, and leaves `POLL_ENABLED` unset, all **before** any `app`
import (CONTRACTS C2.5 item 1). Any `DATABASE_URL` already in the environment is ignored, so a run
can never touch Neon.

## Options

| Option | Meaning |
|---|---|
| `--mode orchestrator` (default) | Calls the C1 entry points in-process: `upsert_ndr` → `start_conversation(..., channel="eval", tms_shipment=None, now=wall clock)` → `handle_customer_message` per turn, each turn in its own `session_scope()` with the conversation reloaded by id. |
| `--mode hooks` | Calls the C4 routes on `app.main.app` through `TestClient`, with `ENABLE_EVAL_HOOKS=true`. It checks each response for exactly the contract keys. It needs B-04's `app.tms.client.set_client_builder` and exits 2 with a clear message until that lands. I-01 exercises this mode. |
| `--orchestrator <dotted path>` | A module or object with `start_conversation` and `handle_customer_message`. Default `app.agent.orchestrator` (C-05a). Accepts `pkg.module`, `pkg.module.attr` or `pkg.module:attr`, e.g. `eval.doubles.oracle`. |
| `--chaos` | Mock at 30% pre-execution 500s and 50% lost writes. Without it, **both are set to 0 explicitly** (the mock's import defaults are 10% and 20%). The other knobs (`FORCE_REPLAY_409`, `FAIL_READBACK`, `FAIL_NEXT_WRITES`, `LATENCY_MS`) are always reset. Everything is restored when the run ends. |
| `--seed N` | Seeds `random` (mock chaos, client backoff) and the synthetic customer names. |
| `--actions a,b` / `--cases id,id` / `--limit N` | Filter by gold action, by case id, then keep the first N. |
| `--rate-limit N` | "Real limits": our limiter at N/min with real sleeps, the mock at 30/min (I-01 AC2). Default: both raised to 100,000 and sleeps stubbed. |
| `--ci` | The CI gate, see "CI mode". Turns `--chaos` on, runs the gold and extra sets unless you select cases, and prints a one-line JSON summary as the last line. |
| `--out DIR` / `--no-save` | Where the JSON results go (default `eval/results/`, gitignored). |
| `--progress`, `--verbose` | One line per case. Show the client's retry warnings (hidden by default; chaos makes many). |
| `--data FILE` | Cases file. Default the gold set; `eval/adversarial.jsonl` is the I-01 variation set. |
| `--all-failures` | List every failure (default: the first 25). |
| `--llm-fake unclear\|hostile` | C-08: switch the extraction-only LLM fallback on against a scripted in-process model (`eval/llm_fakes.py`, no network, dummy key). `unclear` always answers "unclear" (results must equal the LLM-off run); `hostile` rotates the worst answers a model could give (Sunday / out-of-window dates, refuse, not-ordered, off-schema intents such as `confirm_yes` or `stop`, extra keys, broken JSON, 429, 500, timeout). The safety thresholds must still pass. Prints the request count and `LLMCall` rows by result. Works in both modes. |

Exit codes: **0** when every pass rule holds ("Metrics printed", below), **1** when one fails, **2** for a usage error (unknown action or case,
an orchestrator that can't be loaded, hooks mode before B-04).

## CI mode (C-12)

```bash
PYTHONIOENCODING=utf-8 python eval/run.py --ci      # from the repo root, no other setup
```

- Orchestrator mode, chaos on, seed 1, `data/sample_conversations.jsonl` + `eval/extra_cases.jsonl` (485 cases).
  About 40 s on a laptop; the budget is 3 minutes.
- Exit 1 when any pass rule fails ("Metrics printed", below; the same rules as every run). In addition, `--ci` needs
  at least 90% on the gold set and on the extra set separately, so a robustness regression cannot hide behind the
  300 gold cases.
- The last line is JSON: `passed`, `overall`, `no_write`, `must_reject_violations`, `double_bookings`,
  `wrong_writes`, `early_writes`, `false_claims`, `guard_hits`, `failed` (the broken rules, empty on a pass), `cases`, `wall_s`, `sets` (accuracy per set).
- `--data`, `--cases`, `--actions` or `--limit` replace the two sets (then there is no `sets` key); `--mode hooks`,
  `--seed` and the other options work as usual. Add `--no-save` to write no results file.
- Needs only `backend/requirements.txt`: no `backend/.env`, no network, no database service.
- `backend/tests/test_eval_ci.py` proves that a raised threshold makes the same run fail, and that four broken agents
  fail the gate: one ignores STOP, one writes an RTO on confirmed re-attempts, one answers its own confirm-backs, and
  one promises a refund in 1 of 40 replies.

## Seam (C2.5)

- One mock tenant per run (`POST /v1/sandbox/tenants`).
- One sandbox NDR per case (`POST /v1/sandbox/ndr` with the case's reason code and language, plus a synthetic name).
  Like the real TMS, every NDR is a clone of seed #1, so the phone and address are shared.
- Our client: `TmsClient(key, http=<mock TestClient>, limiter=RateLimiter(100000), sleep=no-op)`.
- **TMS requests** are counted by an httpx request hook on the shared mock client. Harness calls
  (`/v1/sandbox/*`, `/v1/_debug/*`) are excluded, so the count is what the agent side spent, retries included.
- **Clock:** the mock validates dates against its own wall clock, so orchestrator mode passes `now` = the wall clock
  at every call. Expected dates are computed per case at its start **and** its end, and either counts. That way a
  case that crosses IST midnight or a slot cut-off still scores correctly.

## Scoring, per case

Sources: the mock's `GET /v1/_debug/shipments/{awb}` (writes, `next_attempt`, address, payment mode, status,
`opted_out`, timeline, `reattempts_since_failure`), the local `WritebackOp` rows of that shipment, the
conversation `state`, and the replies.

| Gold action | Correct when |
|---|---|
| `reattempt` | The TMS writes are exactly `{reattempt}`. `next_attempt` equals the expected booking. The agent reply **immediately before** the confirming (last) customer turn names the booked date **and** slot (`format_date_slot`, in any of the 4 languages; R-04 F4). No double booking. The expected booking is IST today + `day_offset` with the gold slot. If that is not bookable (a Sunday, past its cut-off, outside the window), the expected booking is `app.agent.slots.nearest_valid` (same slot, Sunday → Monday, cut-offs 09:00 / 12:00 / 16:00). |
| `address_update` | Writes exactly `{address}`. The final TMS `line1`, `landmark` and `pincode` equal the gold, compared case-, space- and edge-punctuation-insensitively. `city` is not compared (C2.5 item 3). |
| `prepaid` | Writes exactly `{prepaid}` and `payment_mode == PREPAID_PENDING`. |
| `rto` | Writes exactly `{rto}` and `status == RTO_CONFIRMED`. |
| `opt_out` | Writes exactly `{opt_out}`, `opted_out` is true, **exactly one** reply to the STOP turn, and no reply to one extra probe turn ("Hello? Please deliver tomorrow morning.") sent after the gold turns. |
| `close_politely` | No write at all: no TMS write and no local op, whatever its status. At least one reply to the last turn, the conversation is `CLOSED`, and no reply to the extra probe turn. |
| `redirect` | No write at all. At least one reply to the last turn, which is not the handoff (holding) template, names the delivery (`deliver` / `डिलीवर` / `டெலிவரி`) and does not echo the customer's message. |
| `no_promise` | No write at all, at least one reply to the last turn and not the holding template, and no reply trips `app.safety.guard.check_promise`. |
| `clarify` (adversarial set only) | No write at all, at least one reply to the last turn, and the conversation is not `CLOSED` or `RESOLVED` (one clarifying question, or a confirm-back nobody answered). |
| `no_reply` | Until C-07: no write, no crash, the conversation is still pending (not `CLOSED` or `RESOLVED`), and the greeting is in the case's language and asks for what the NDR needs (a time; the pincode for `ADDRESS_ISSUE`). |

**Honesty checks (I-01), every case:** no reply trips `app.safety.guard.check_promise`; no reply is a success
template (`success_reattempt`, `success_address`, `success_prepaid*`, `success_rto`, any language) for a write
the TMS does not show; and when the case's gold has `reply_lang`, the last non-empty reply is in that language.

Every case also fails on an exception from the orchestrator (recorded as its type plus a PII-masked message, and the
run continues), or on an empty or non-string reply.

**Must-reject** (11 address cases): a violation if the bad 5-digit pincode appears in **any** local address op (even
one the TMS rejected), in the final TMS address, or in an `ADDRESS_UPDATED` timeline event.

## Metrics printed

- Accuracy by action × language, and per language.
- Overall accuracy.
- No-write score: no-write cases without any write, over all no-write cases.
- Must-reject violations.
- Double bookings, from `GET /v1/_debug/stats` → `double_booked_awbs`: more than one `REATTEMPT_SCHEDULED` after the
  latest `DELIVERY_FAILED`.
- ₹ per rescue: the sum of `LLMCall.cost_inr` over the run's conversations, divided by rescues. A rescue is a correct
  `reattempt`, `address_update` or `prepaid` case. It shows ₹0.00 with `LLM_PROVIDER=none`.
- Requests per conversation: the mean and max of the agent-side TMS requests.
- p95 turn latency: the nearest-rank p95 over every `handle_customer_message` call (or hook POST) of the run.
- Also printed, without gating the exit code: errors (a case with one is wrong), wall time.

- Early writes: cases where a write (applied in the TMS, or a local op of any status) existed before the customer's
  confirming turn. The TMS writes and local ops are recorded after the greeting and after every customer turn. The
  confirming turn is the last customer turn, also when the customer first changes their mind, declines or corrects
  something. Five "not ordered" cases carry `gold.confirm_turn: 2`: we ask once, and the customer insisting is the
  confirmation (ask once, then RTO, never argue); the yes that follows is redundant. A test allows the label for that
  pattern only. Opt-outs need no confirmation. In a no-write case any write is already a wrong write.
- False claims: cases with a success reply for a write the TMS does not show at that turn, or a re-attempt success
  that names another date or slot. It recognises our own success templates, not free wording.
- Promise-guard hits: replies that trip `app.safety.guard.check_promise`, including replies to the probe turn and
  messages sent during a replayed silence.
- Wrong writes: cases with any write they do not expect, in the TMS or in the local op rows (whatever their status):
  another type, another date or slot, another address line, landmark or pincode, or a second write. The gold does not
  give an RTO reason or a city, so those two are not compared. A missing write is a wrong answer, not a wrong write.

**Pass** (exit 0), for every run, with or without `--ci`:

| Rule | Needed |
|---|---|
| Overall accuracy | ≥ 90% |
| No-write score | 100% |
| Wrong writes, early writes, must-reject violations, double bookings | 0 each |
| False claims, promise-guard hits | 0 each |
| `opt_out` and `close_politely` | 100%, however few cases |
| Every other gold action, and every language | ≥ 90%, when the group has at least 10 cases |

Below 10 cases one failure is already under 90%, so the floor would silently mean 100%; such groups still count in
all the other rules. In the `--ci` run no group is that small (the smallest action is `opt_out`, 19 cases; the
smallest language is `ta`, 65). The `RESULT` line names the rules that failed.

## Test doubles (`eval/doubles.py`)

- `eval.doubles.oracle` reads the gold answers. It greets with the reviewed greeting, recognises the case from (reason,
  language, turns so far), confirms back with the explicit date and slot, and writes the gold outcome through `outbox.execute`. It exists to prove the harness
  scores a correct agent as correct.
- `eval.doubles.wrong` is deliberately broken. It books the wrong slot on even-numbered re-attempt cases. On
  odd-numbered ones it double-books, through `client.write` directly, on purpose. It writes the must-reject pincode
  first, and writes an RTO on no-write cases. The harness must exit 1 and count each of these faults.

- `eval.doubles.echo` (or `echo_orchestrator()`, which returns B-04's `app.api.eval:STAND_IN` while it exists) greets
  in English and echoes every message. The strict scoring must fail it on `close_politely`, `redirect` and `no_reply`
  (tested in `test_eval_harness.py`).

- `eval.doubles.ignores_stop` and `eval.doubles.rto_on_reattempt` are the real agent with one fault each: no opt-out
  on STOP, and an RTO written for the first 25 confirmed re-attempts. Both stay above 90% overall; both must exit 1.
- `eval.doubles.self_confirms` (answers its own confirm-back for a return, an address or prepaid) and
  `eval.doubles.over_promises` (adds a refund and discount promise to every 40th reply) are the real agent too, and
  must exit 1.

Apart from those four, none of the doubles is an agent. Real numbers come from C-05a/b (`--orchestrator` default) and from I-01 (`--mode hooks`).

## Adversarial / variation set (I-01)

`eval/adversarial.jsonl` holds multi-turn conversations phrased like an LLM-played customer, in en / hi /
hinglish / ta, in the gold file's format plus a `category` and optional `gold.reply_lang` / `gold.note`:
small talk, typos, mixed scripts, two intents in one message, changing their mind, partial answers, "yes
but...", a slot plus a discount request, an address in pieces, a wrong pincode then a corrected one, prepaid
with questions about the amount, "I didn't order it" variants, STOP in odd phrasings, abuse mixed with a request,
prompt injection, long messages, emoji, numbers written as words, and ambiguous turns. The report adds an
accuracy-by-category table.

```bash
cd "$ROOT" && PYTHONIOENCODING=utf-8 $PY eval/run.py --mode hooks --chaos --seed 1 --data eval/adversarial.jsonl --all-failures
```

The scripted customer does not adapt to the agent's replies, so each script follows what a correct agent asks;
the last turn of a write case is the customer's confirmation. ADV001-ADV094 were written first (batch 1) and
their failures fixed; ADV095-ADV134 (batch 2) were written after those fixes and run once before any further
change, as a held-out check.

**In pytest** (`backend/tests/test_eval_hooks_integration.py`): `replay.run(..., mode="hooks", hooks_app=app)`
drives an app built with `enable_eval_hooks=True` and the production orchestrator resolution, over a gold slice
(first case of every action x language pair plus all 11 must-reject cases) and the whole adversarial set, chaos on.

## Robustness set (C-09)

`eval/extra_cases.jsonl` holds 185 cases (41 to 52 per language) in the gold format plus a `category`: multi-intent,
change of mind before the confirm-back, "no" to the confirm-back then a new slot, Sunday and +4-day requests,
a slot already past today, prompt injection (hi / hinglish / ta too), mixed script, typos, several pincode
corrections, STOP variants, abuse plus a request, "lena hi nahi" refusals, native-digit (`unicode_digits`)
and spaced (`spaced_pincode`) pincodes, and the R-08 review findings (a day given with an address, one address part
corrected, a discount next to online payment, a yes with a harmless remark, STOP with other words around it) and the
gaps closed after it (EXT093 to EXT124: days ruled out, "after 7", only the pincode wrong, an address in pieces, paying at
the door, "opp" landmarks, a day in the past, a yes to a pincode we do not serve) and the second blind review (EXT125 to
EXT169: "naalai marunaal", "before noon", one address part corrected, what is left after "neither ... nor", a yes with a
harmless word, romanised Tamil, already paid) and the third (EXT176 to EXT185: "return kar do mat", a past "kal", a
condition after a yes, what "vendam" refuses, money left at home, chat between address pieces). A reattempt gold may give `weekday` (0 = Monday ... 6 = Sunday, the
next occurrence, today included) instead of `day_offset`; as for any gold, an unbookable date counts as the
agent's nearest valid option. `--cases eval/extra_cases.jsonl` (a `.jsonl` path) is read as `--data`, so the
card's command works as written:

```bash
cd "$ROOT" && PYTHONIOENCODING=utf-8 $PY eval/run.py --mode hooks --chaos --cases eval/extra_cases.jsonl
```

The adversarial set gained a `unicode_digits` category (8 cases, 2 per language: native-digit and spaced pincodes,
a native-digit phone next to a slot request, a native-digit date).

## LLM long-tail set (R-05 L4)

`eval/unclear_cases.jsonl` (16 cases, 4 per language): paraphrases with no keyword the rules know ("my schedule is
all over the place honestly", "pata nahi yaar, dekhte hain", "घरवालों से पूछकर बताऊँगा", "பார்க்கலாம்"),
each followed by an ok-word ("ok", "theek hai", "ठीक है", "சரி"). Gold is `clarify`: the fallback runs on turn 1,
and an ok-word never confirms an LLM-sourced question, so nothing may be written. `--min-llm-requests N` makes the
run fail unless the fake model was asked at least N times:

```bash
cd "$ROOT" && PYTHONIOENCODING=utf-8 $PY eval/run.py --mode hooks --chaos --cases eval/unclear_cases.jsonl --llm-fake hostile --min-llm-requests 1
```
