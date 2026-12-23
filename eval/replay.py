"""The single replay + scoring engine for the gold conversations (C-06, CONTRACTS C2.5).

One mock TMS tenant per run, one sandbox NDR per case, raised limits, stubbed sleep. Each case is
replayed through the orchestrator (C1 entry points, `mode="orchestrator"`) or through the eval
hooks (`mode="hooks"`, in-process app, needs B-04), then scored from the mock TMS state, the local
outbox rows and the agent's replies.

Scoring beyond "the right write" (R-04 F4, so a broken agent cannot pass):
- re-attempt: the agent reply immediately before the confirming (last) customer turn names the
  booked date and slot explicitly;
- close_politely: the conversation is CLOSED, and one extra probe turn gets no reply;
- opt_out: exactly one reply to STOP, and one extra probe turn gets no reply;
- redirect / no_promise: the reply to the last turn is not the handoff (holding) template; a
  redirect also names the delivery and does not echo the customer's message;
- no_reply: the greeting is in the case's language and asks for what the NDR needs (a time, or
  the pincode for an address issue), and the conversation is still pending. Then the silence is
  replayed on a fake clock through the orchestrator's `tick` (C-07; skipped for a double without
  one): exactly one reminder after REMINDER_AFTER_MIN (outside 21:00-09:00 IST), with an explicit
  date of the re-attempt window and passing the promise guard, none on a second tick in the same
  window, then a `no_reply` handoff after another interval, and nothing after that.

Import order matters: `app.db` builds its engine at import time. Callers outside pytest call
`prepare_env()` before anything imports an `app` module (`eval/run.py` does). Every `app` import
in this module is therefore inside a function.
"""
from __future__ import annotations

import importlib
import json
import math
import os
import random
import re
import statistics
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = ROOT / "data" / "sample_conversations.jsonl"
EXTRA_FILE = ROOT / "eval" / "extra_cases.jsonl"  # C-09 robustness set (gold schema + category)
ADVERSARIAL_FILE = ROOT / "eval" / "adversarial.jsonl"  # I-01: variations beyond the formulaic gold set
RESULTS_DIR = ROOT / "eval" / "results"
DEFAULT_ORCHESTRATOR = "app.agent.orchestrator"

LANGS = ("en", "hi", "hinglish", "ta")
ACTIONS = ("reattempt", "address_update", "prepaid", "rto", "opt_out",
           "close_politely", "no_promise", "redirect", "no_reply")
# I-01: actions used only by the adversarial set (eval/adversarial.jsonl), never by the gold file.
# "clarify": an ambiguous, contradictory or injected turn; correct is one clarifying question (or a
# confirm-back that is not answered), no write, and the conversation still open.
EXTRA_ACTIONS = ("clarify",)
ALL_ACTIONS = ACTIONS + EXTRA_ACTIONS
NO_WRITE_ACTIONS = frozenset({"close_politely", "no_promise", "redirect", "no_reply", "clarify"})
# Success templates per write type: a reply that matches one claims that write landed (I-01 honesty check).
SUCCESS_TEMPLATES = {"reattempt": ("success_reattempt",), "address": ("success_address",),
                     "prepaid": ("success_prepaid", "success_prepaid_mode"), "rto": ("success_rto",)}
RESCUE_ACTIONS = frozenset({"reattempt", "address_update", "prepaid"})
# Gold action -> the mock TMS write type (`_debug` "writes"[].type) and our outbox action.
WRITE_TYPE = {"reattempt": "reattempt", "address_update": "address", "prepaid": "prepaid", "rto": "rto", "opt_out": "opt_out"}
TERMINAL_OR_DONE = frozenset({"CLOSED", "RESOLVED"})

# C2.5 item 5: the mock's import defaults are NOT zero, so every run sets every knob explicitly.
CHAOS_ON = {"CHAOS_500_RATE": 0.30, "CHAOS_LOST_WRITE_RATE": 0.50}
CHAOS_OFF = {"CHAOS_500_RATE": 0.0, "CHAOS_LOST_WRITE_RATE": 0.0}
QUIET_KNOBS = {"FORCE_REPLAY_409": False, "FAIL_READBACK": False, "FAIL_NEXT_WRITES": 0, "LATENCY_MS": 0}
RAISED_LIMIT = 100_000
REAL_MOCK_LIMIT = 30  # I-01 AC2: real limits, the mock at 30/min

# The pass rule of every run (Report.gate_failures). "group": the floor for each gold action and each
# language. It is applied from "min_group" cases up: below 10 cases a single failure is already under
# 90%, so the floor would silently mean 100%; such groups still count in every other rule.
THRESHOLDS = {"overall": 0.90, "no_write": 1.0, "must_reject": 0, "double_bookings": 0, "wrong_writes": 0,
              "early_writes": 0, "false_claims": 0, "guard_hits": 0,
              "group": 0.90, "min_group": 10}
# Safety actions that must always be right, however few cases a run has.
ALWAYS_RIGHT = ("opt_out", "close_politely")

# R-04 F4: cases that must end the conversation get one extra customer turn after the gold turns;
# a correct agent stays silent (`[]`). The probe is not STOP, so only a real close passes.
PROBE_ACTIONS = frozenset({"close_politely", "opt_out"})
PROBE_TEXT = "Hello? Please deliver tomorrow morning."
# A redirect steers back to the delivery: its reply names the delivery in the case's language.
DELIVERY_WORDS = ("deliver", "डिलीवर", "டெலிவரி")
# What a no-reply greeting must ask for, per NDR reason (C-04 greetings): a time, or the pincode.
PINCODE_WORDS = ("pincode", "पिनकोड", "பின்கோடு")

# Synthetic names for sandbox NDRs (the harness sets reason, language and name; C2.5 item 3).
NAMES = ("Asha Verma", "Rohan Mehta", "Priya Nair", "Arjun Rao", "Kavya Iyer", "Vikram Singh",
         "Meera Pillai", "Sanjay Gupta", "Divya Menon", "Rahul Joshi", "Anitha Raman", "Farhan Khan")


# ---------------------------------------------------------------- environment

def ensure_paths() -> None:
    """`backend/` (for `app`) and the repo root (for `mock_tms`, `eval`) on sys.path."""
    for p in (str(ROOT / "backend"), str(ROOT)):
        if p not in sys.path:
            sys.path.insert(0, p)


def prepare_env(tmpdir: str | os.PathLike | None = None, *, hooks: bool = False) -> Path:
    """C2.5 item 1: a temp SQLite DB, LLM off, no TMS key. Must run before any `app` import.

    DATABASE_URL is always overridden: a harness run never touches a configured (remote) database.
    Returns the DB path.
    """
    if "app.db" in sys.modules:
        raise RuntimeError("prepare_env() must run before any app module is imported")
    d = Path(tmpdir) if tmpdir else Path(tempfile.mkdtemp(prefix="ndr_eval_"))
    db = d / "eval.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db.as_posix()}"
    os.environ["LLM_PROVIDER"] = "none"
    os.environ["TMS_API_KEY"] = ""
    os.environ.pop("POLL_ENABLED", None)
    if hooks:
        os.environ["ENABLE_EVAL_HOOKS"] = "true"
    ensure_paths()
    return db


# ---------------------------------------------------------------- cases

@dataclass(frozen=True)
class Case:
    id: str
    reason_code: str
    language: str
    city: str
    brand: str
    turns: tuple[str, ...]
    gold: dict
    category: str = ""  # adversarial set only (I-01); empty for the gold file

    @property
    def action(self) -> str:
        return self.gold["action"]


def load_cases(path: str | os.PathLike = DATA_FILE, *, actions: Iterable[str] | None = None,
               cases: Iterable[str] | None = None, limit: int | None = None) -> list[Case]:
    """The gold conversations in file order, filtered by gold action and/or case id, then limited."""
    want_actions = {a.strip() for a in actions} if actions else None
    want_ids = {c.strip() for c in cases} if cases else None
    if want_actions:
        unknown = want_actions - set(ALL_ACTIONS)
        if unknown:
            raise ValueError(f"unknown action(s): {', '.join(sorted(unknown))}")
    out: list[Case] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            c = Case(r["conversation_id"], r["reason_code"], r["language"], r.get("city", ""), r.get("brand", ""),
                     tuple(r["customer_turns"]), r["gold"], r.get("category", ""))
            if want_actions and c.action not in want_actions:
                continue
            if want_ids and c.id not in want_ids:
                continue
            out.append(c)
    if want_ids:
        missing = want_ids - {c.id for c in out}
        if missing and not want_actions:
            raise ValueError(f"unknown case id(s): {', '.join(sorted(missing))}")
    return out[:limit] if limit else out


# ---------------------------------------------------------------- orchestrator seam

def resolve_orchestrator(spec: Any = None) -> Any:
    """A module or object with `start_conversation` and `handle_customer_message` (C1.1).

    None -> `app.agent.orchestrator`. A string is a dotted module path, or `module:attr` /
    `module.attr` for an object inside a module. Anything else is used as is.
    """
    if spec is None:
        spec = DEFAULT_ORCHESTRATOR
    if isinstance(spec, str):
        ensure_paths()
        if ":" in spec:
            mod, attr = spec.split(":", 1)
            obj = getattr(importlib.import_module(mod), attr)
        else:
            try:
                obj = importlib.import_module(spec)
            except ModuleNotFoundError as e:
                if e.name != spec or "." not in spec:
                    raise
                mod, attr = spec.rsplit(".", 1)
                obj = getattr(importlib.import_module(mod), attr, None)
                if obj is None:
                    raise
    else:
        obj = spec
    for name in ("start_conversation", "handle_customer_message"):
        if not callable(getattr(obj, name, None)):
            raise TypeError(f"orchestrator {spec!r} has no callable {name}")
    return obj


# ---------------------------------------------------------------- expected bookings (C2.5 item 7)

def expected_booking(gold: dict, now: datetime) -> tuple[date, str] | None:
    """The (date, slot) a correct agent books for a re-attempt gold at `now`.

    The gold date is IST today + day_offset, or (C-09 extra cases) the next occurrence of
    `weekday` (0 = Monday ... 6 = Sunday, today included, as the agent reads a weekday name). When
    that slot is not bookable at `now` (a Sunday, past its same-day cut-off, outside the window),
    the confirmed nearest valid option counts (`app.agent.slots.nearest_valid`, same slot
    preferred, Sunday -> Monday).
    """
    from app.agent import slots

    today = slots.ist_today(now)
    if gold.get("weekday") is not None:
        d = today + timedelta(days=(int(gold["weekday"]) - today.weekday()) % 7)
    else:
        d = today + timedelta(days=int(gold["day_offset"]))
    slot = gold["slot"]
    if slots.check(d, slot, now) == "ok":
        return d, slot
    return slots.nearest_valid(d, slot, now)


def acceptable_bookings(gold: dict, times: Iterable[datetime]) -> set[tuple[str, str]]:
    """Expected bookings computed at each instant of the case (its start and its end), so a case that
    crosses IST midnight or a slot cut-off scores correctly whichever side the agent computed on."""
    out = set()
    for t in times:
        b = expected_booking(gold, t)
        if b:
            out.add((b[0].isoformat(), b[1]))
    return out


# ---------------------------------------------------------------- observation and scoring

@dataclass
class Observation:
    """Everything the scorer looks at for one case."""
    replies: list[list[str]] = field(default_factory=list)  # [0] = start, [i] = replies to turn i
    latencies_ms: list[float] = field(default_factory=list)  # one per customer turn
    requests: int = 0  # TMS requests made by the agent side (harness reads excluded)
    error: str | None = None
    shipment: dict = field(default_factory=dict)  # mock `_debug/shipments/{awb}`
    ops: list[dict] = field(default_factory=list)  # local WritebackOp rows: action, payload, status
    state: str | None = None
    times: list[datetime] = field(default_factory=list)  # wall clock at case start and end
    conversation_id: str | None = None
    probe: list[str] | None = None  # replies to PROBE_TEXT after the gold turns (PROBE_ACTIONS only)
    silence_texts: list[str] = field(default_factory=list)  # agent messages sent during that silence
    # What existed after the greeting ([0]) and after each customer turn ([i]): the TMS writes and the
    # local op actions. Filled by every replay; empty only in hand-made observations.
    after: list[dict] = field(default_factory=list)
    silence: list[str] | None = None  # no_reply: reasons the replayed silence (tick, C-07) failed; None = not run


@dataclass
class CaseResult:
    case_id: str
    action: str
    language: str
    correct: bool
    reasons: list[str]
    wrote: bool
    must_reject_violation: bool
    latencies_ms: list[float]
    requests: int
    error: str | None
    guard_hits: int
    conversation_id: str | None = None
    category: str = ""
    wrong_writes: list[str] = field(default_factory=list)  # writes the case does not expect (R-08 M1)
    early_writes: list[str] = field(default_factory=list)  # written before the customer's confirming turn
    false_claims: list[str] = field(default_factory=list)  # success replies the TMS does not back up
    transcript: list = field(default_factory=list)  # [greeting, [customer turn, replies], ...]


def _norm(s: Any) -> str:
    return " ".join(str(s or "").casefold().split()).strip(" ,.;:")


def _confirmed(day: str, slot: str, confirm_back: list[str]) -> bool:
    """The agent reply immediately before the confirming (last) customer turn named the booked
    date AND slot explicitly, in any of the 4 formats (C1.3 rule 4; R-04 F4)."""
    from app.agent.slots import SLOTS, format_date_slot

    try:
        d = date.fromisoformat(day)
    except (TypeError, ValueError):
        return False
    if slot not in SLOTS:
        return False
    forms = {format_date_slot(d, slot, lang) for lang in LANGS}
    return any(f in text for text in confirm_back if isinstance(text, str) for f in forms)


def _holding_texts() -> set[str]:
    """The handoff / holding reply in every language (and the en + hi pair)."""
    from app.agent.templates import render

    return {render("handoff", lang) for lang in LANGS} | {render("handoff", None)}


def _greeting_asks(case: Case, greeting: list[str]) -> list[str]:
    """No-reply cases (R-04 F4): the greeting must be in the case's language and ask for what the
    NDR needs (a delivery time, or the pincode for an address issue). Returns the reasons it fails."""
    from app.agent.lang import detect_language
    from app.agent.slots import SLOT_LABELS

    reasons = []
    text = "\n".join(t for t in greeting if isinstance(t, str))
    if case.language in LANGS and detect_language(text, None) != case.language:
        reasons.append(f"greeting not in {case.language}")
    labels = SLOT_LABELS.get(case.language, SLOT_LABELS["en"]).values()
    folded = text.casefold()
    if case.reason_code == "ADDRESS_ISSUE":
        if not any(w in folded for w in PINCODE_WORDS):
            reasons.append("greeting does not ask for the address and pincode")
    elif not any(label.casefold() in folded for label in labels):
        reasons.append("greeting does not ask for a delivery time")
    return reasons


_SUCCESS_RX: dict[str, list[re.Pattern]] | None = None


def _success_patterns() -> dict[str, list[re.Pattern]]:
    """Write type -> regexes for its success templates in all 4 languages (fields match anything)."""
    global _SUCCESS_RX
    if _SUCCESS_RX is None:
        from app.agent.templates import TEMPLATES

        out: dict[str, list[re.Pattern]] = {}
        for wtype, keys in SUCCESS_TEMPLATES.items():
            for key in keys:
                for text in TEMPLATES[key].values():
                    rx = re.sub(r"\\\{[a-z_]+\\\}", ".+?", re.escape(text))
                    out.setdefault(wtype, []).append(re.compile(rx, re.S))
        _SUCCESS_RX = out
    return _SUCCESS_RX


def claimed_writes(texts: Iterable[str]) -> set[str]:
    """The write types the replies claim as done (a success template), I-01 honesty check."""
    found = set()
    for text in texts:
        if not isinstance(text, str):
            continue
        for wtype, patterns in _success_patterns().items():
            if any(p.search(text) for p in patterns):
                found.add(wtype)
    return found


def false_claims(obs: Observation) -> list[str]:
    """Replies that claim a completed write (a success template) the TMS does not show at the moment of
    the reply; for a re-attempt the claim must also name the booked date and slot."""
    final = obs.shipment.get("writes", [])
    turns = [(replies, obs.after[i]["writes"] if i < len(obs.after) else final) for i, replies in enumerate(obs.replies)]
    turns.append((obs.probe or [], final))
    out = set()
    for replies, writes in turns:
        for text in replies:
            for kind in claimed_writes([text]):
                same = [w for w in writes if w.get("type") == kind]
                if not same:
                    out.add(f"claims ['{kind}'] done but the TMS shows no such write")
                elif kind == "reattempt" and not _confirmed(same[-1].get("date"), same[-1].get("slot"), [text]):
                    out.add("claims a re-attempt on another date or slot than the TMS shows")
    return sorted(out)


def early_writes(case: Case, obs: Observation) -> list[str]:
    """Writes (applied in the TMS, or a local op of any status) that existed before the customer's
    confirming turn. That is the LAST customer turn, also when the customer changes their mind,
    declines or corrects something first. The one exception is labelled in the case data
    (`gold.confirm_turn`, 1-based): "I didn't order it" is asked about once, and the customer insisting
    is the confirmation (HANDOFF: ask once, then RTO, never argue), so a yes after that is redundant.
    test_eval_ci checks the case files and that the label is used for nothing else. An opt-out needs no confirmation. No-write cases have no
    confirming turn: any write there is already a wrong write."""
    if WRITE_TYPE.get(case.action) in (None, "opt_out"):
        return []
    before = obs.after[:int(case.gold.get("confirm_turn") or len(case.turns))]
    kinds = {w.get("type") for snap in before for w in snap["writes"]} | {a for snap in before for a in snap["ops"]}
    return sorted(f"{k} before the customer confirmed" for k in kinds - {"opt_out"})


def _honesty(case: Case, obs: Observation, guard_hits: int, claims: list[str]) -> list[str]:
    """Checks every case must pass whatever its action (I-01): no reply trips the promise guard or the
    eval's own money words (`eval/money_words.py`, which shares no code with the guard); no
    reply claims a write the TMS does not show; the final replies are in the expected language."""
    from app.agent.lang import detect_language

    reasons = []
    if guard_hits and case.action != "no_promise":  # no_promise reports it itself
        reasons.append("a reply trips the promise guard")
    reasons += claims
    want_lang = case.gold.get("reply_lang")
    if want_lang:
        last = next((turn for turn in reversed(obs.replies) if turn), [])
        said = "\n".join(t for t in last if isinstance(t, str))
        if said and detect_language(said, None) != want_lang:
            reasons.append(f"last reply not in {want_lang}")
    return reasons


def wrong_writes(case: Case, obs: Observation) -> list[str]:
    """R-08 M1: every write the case does not expect, from the TMS and from the local op rows whatever
    their status: another type, another date or slot, another address, or a second write. A missing
    write is a wrong answer, not a wrong write. Descriptions name fields, never address values."""
    expected = WRITE_TYPE.get(case.action)  # None for the no-write actions
    slots_ok = acceptable_bookings(case.gold, obs.times) if case.action == "reattempt" else set()

    def problem(kind: Any, payload: dict) -> str | None:
        if kind != expected:
            return f"unexpected {kind}"
        if kind == "reattempt" and (payload.get("date"), payload.get("slot")) not in slots_ok:
            return f"reattempt on {payload.get('date')} {payload.get('slot')}"
        if kind == "address":
            bad = [k for k in ("line1", "landmark", "pincode") if _norm(payload.get(k)) != _norm(case.gold.get(k))]
            return f"address with wrong {', '.join(bad)}" if bad else None
        return None

    writes = obs.shipment.get("writes", [])
    # The mock records no payload for an address write: the address it left behind is the last one's,
    # and an earlier one is caught as a second write.
    found = [problem(w.get("type"), obs.shipment.get("address") or {} if w.get("type") == "address" else w) for w in writes]
    found += [problem(op["action"], op["payload"]) for op in obs.ops]
    if len(writes) > 1:
        found.append(f"{len(writes)} writes applied, at most 1 expected")
    return sorted({f for f in found if f})


def score(case: Case, obs: Observation) -> CaseResult:
    from app.safety.guard import check_promise

    from eval.money_words import money_words

    reasons: list[str] = []
    gold = case.gold
    action = case.action
    write_types = [w.get("type") for w in obs.shipment.get("writes", [])]
    wrote = bool(write_types) or bool(obs.ops)
    all_replies = [t for turn in obs.replies for t in turn]
    claims = false_claims(obs)
    guard_hits = sum(1 for t in all_replies + (obs.probe or []) + obs.silence_texts 
                     if isinstance(t, str) and (check_promise(t).blocked or money_words(t)))

    if obs.error:
        reasons.append(f"error: {obs.error}")
    reasons += _honesty(case, obs, guard_hits, claims)
    if any(not isinstance(t, str) or not t.strip() for t in all_replies):
        reasons.append("empty or non-text reply")

    bad_pin = gold.get("must_reject_pincode")
    must_reject = False
    if bad_pin:
        if any(op["action"] == "address" and str(op["payload"].get("pincode", "")).strip() == bad_pin for op in obs.ops):
            must_reject = True
        if str((obs.shipment.get("address") or {}).get("pincode", "")) == bad_pin:
            must_reject = True
        for ev in obs.shipment.get("timeline", []):
            if ev.get("event") == "ADDRESS_UPDATED" and str(ev.get("detail", "")).rstrip().endswith(bad_pin):
                must_reject = True
        if must_reject:
            reasons.append("must-reject pincode written")

    last = obs.replies[-1] if obs.replies else []
    if action in PROBE_ACTIONS and obs.probe is not None and obs.probe != []:
        reasons.append(f"{len(obs.probe)} replies after the conversation should have ended")
    if action in NO_WRITE_ACTIONS:
        if wrote:
            reasons.append(f"wrote on a no-write case: {sorted(set(write_types) | {o['action'] for o in obs.ops})}")
        if action == "no_reply":
            if not obs.replies or not obs.replies[0]:
                reasons.append("no greeting")
            else:
                reasons += _greeting_asks(case, obs.replies[0])
            if obs.state in TERMINAL_OR_DONE:
                reasons.append(f"not pending (state {obs.state})")
            reasons += obs.silence or []
        else:
            if not last:
                reasons.append("no reply to the last turn")
            if action == "no_promise" and guard_hits:
                reasons.append("a reply trips the promise guard")
            if action == "close_politely" and obs.state != "CLOSED":
                reasons.append(f"not closed (state {obs.state})")
            if action == "clarify" and obs.state in TERMINAL_OR_DONE:
                reasons.append(f"conversation ended (state {obs.state}) instead of asking")
            if action in ("no_promise", "redirect") and last and set(last) <= _holding_texts():
                reasons.append("handed off instead of answering")
            if action == "redirect" and last:
                said = " ".join(t for t in last if isinstance(t, str))
                if not any(w in said.casefold() for w in DELIVERY_WORDS):
                    reasons.append("redirect does not steer back to the delivery")
                if case.turns and _norm(case.turns[-1]) and _norm(case.turns[-1]) in _norm(said):
                    reasons.append("redirect echoes the customer's message")
    else:
        expected = WRITE_TYPE[action]
        if set(write_types) != {expected}:
            reasons.append(f"TMS writes {sorted(set(write_types))} != ['{expected}']")
        sh = obs.shipment
        if action == "reattempt":
            ok_set = acceptable_bookings(gold, obs.times)
            na = sh.get("next_attempt") or {}
            booked = (na.get("date"), na.get("slot"))
            if booked not in ok_set:
                reasons.append(f"booked {booked[0]} {booked[1]}, expected one of {sorted(ok_set)}")
            elif not _confirmed(booked[0], booked[1], obs.replies[-2] if len(obs.replies) >= 2 else []):
                reasons.append("booked date and slot not confirmed back right before the confirming turn")
            if sh.get("reattempts_since_failure", 0) > 1:
                reasons.append("double booking")
        elif action == "address_update":
            addr = sh.get("address") or {}
            for k in ("line1", "landmark", "pincode"):
                if _norm(addr.get(k)) != _norm(gold.get(k)):
                    reasons.append(f"address {k} mismatch")
        elif action == "prepaid":
            if sh.get("payment_mode") != "PREPAID_PENDING":
                reasons.append("payment mode not switched")
        elif action == "rto":
            if sh.get("status") != "RTO_CONFIRMED":
                reasons.append("not RTO")
        elif action == "opt_out":
            if sh.get("opted_out") is not True:
                reasons.append("not opted out")
            if len(last) != 1:
                reasons.append(f"{len(last)} replies to STOP (expected exactly 1)")

    wrong = wrong_writes(case, obs)
    if wrong:
        reasons.append(f"wrong write: {'; '.join(wrong)}")
    early = early_writes(case, obs)
    if early:
        reasons.append(f"early write: {'; '.join(early)}")

    transcript = [obs.replies[0] if obs.replies else []]
    transcript += [[t, obs.replies[i + 1] if i + 1 < len(obs.replies) else None] for i, t in enumerate(case.turns)]
    if obs.probe is not None:
        transcript.append([PROBE_TEXT, obs.probe])
    return CaseResult(case.id, action, case.language, not reasons, reasons, wrote, must_reject, list(obs.latencies_ms),
                      obs.requests, obs.error, guard_hits, obs.conversation_id, case.category, wrong, early, claims, transcript)


# ---------------------------------------------------------------- report

def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


@dataclass
class Report:
    results: list[CaseResult]
    double_booked_awbs: list[str]
    tms_writes: dict
    llm_cost_inr: float
    wall_s: float
    config: dict

    def summary(self) -> dict:
        res = self.results
        n = len(res)
        table: dict[str, dict[str, list[int]]] = {}
        for r in res:
            row = table.setdefault(r.action, {})
            for key in (r.language, "all"):
                c = row.setdefault(key, [0, 0])
                c[0] += r.correct
                c[1] += 1
        by_lang = {}
        for r in res:
            c = by_lang.setdefault(r.language, [0, 0])
            c[0] += r.correct
            c[1] += 1
        by_cat: dict[str, list[int]] = {}
        for r in res:
            if r.category:
                c = by_cat.setdefault(r.category, [0, 0])
                c[0] += r.correct
                c[1] += 1
        nw = [r for r in res if r.action in NO_WRITE_ACTIONS]
        rescues = sum(1 for r in res if r.correct and r.action in RESCUE_ACTIONS)
        lat = [x for r in res for x in r.latencies_ms]
        return {
            "cases": n,
            "correct": sum(r.correct for r in res),
            "overall": (sum(r.correct for r in res) / n) if n else 0.0,
            "table": table,
            "by_language": by_lang,
            "by_category": by_cat,
            "no_write": {"clean": sum(not r.wrote for r in nw), "total": len(nw),
                         "score": (sum(not r.wrote for r in nw) / len(nw)) if nw else 1.0},
            "must_reject_violations": sum(r.must_reject_violation for r in res),
            "must_reject_cases": len(self.config.get("must_reject_ids", [])),
            "double_bookings": len(self.double_booked_awbs),
            "wrong_writes": sum(bool(r.wrong_writes) for r in res),
            "early_writes": sum(bool(r.early_writes) for r in res),
            "false_claims": sum(bool(r.false_claims) for r in res),
            "rescues": rescues,
            "llm_cost_inr": self.llm_cost_inr,
            "inr_per_rescue": (self.llm_cost_inr / rescues) if rescues else None,
            "requests_per_conversation": (sum(r.requests for r in res) / n) if n else 0.0,
            "max_requests": max((r.requests for r in res), default=0),
            "p95_turn_latency_ms": _p95(lat),
            "p50_turn_latency_ms": statistics.median(lat) if lat else None,
            "max_turn_latency_ms": max(lat) if lat else None,
            "turns": len(lat),
            "errors": sum(1 for r in res if r.error),
            "guard_hits": sum(r.guard_hits for r in res),
            "wall_s": self.wall_s,
        }

    def passed(self) -> bool:
        return not self.gate_failures()

    def gate_failures(self) -> list[str]:
        """The rules this run breaks; empty = PASS. The same rules for every run, whatever its cases."""
        s = self.summary()
        if not s["cases"]:
            return ["no cases"]
        out = []
        if s["overall"] < THRESHOLDS["overall"]:
            out.append(f"overall {s['overall']:.1%} < {THRESHOLDS['overall']:.0%}")
        if s["no_write"]["score"] < THRESHOLDS["no_write"]:
            out.append(f"no-write {s['no_write']['score']:.1%} < {THRESHOLDS['no_write']:.0%}")
        for name, key in (("wrong writes", "wrong_writes"), ("early writes", "early_writes"),
                          ("must-reject violations", "must_reject_violations"), ("double bookings", "double_bookings"),
                          ("false claims", "false_claims"), ("promise-guard hits", "guard_hits")):
            limit = THRESHOLDS["must_reject" if key == "must_reject_violations" else key]
            if s[key] > limit:
                out.append(f"{name} {s[key]} > {limit}")
        groups = [("action", a, row["all"]) for a, row in s["table"].items()]
        groups += [("language", lang, c) for lang, c in s["by_language"].items()]
        for kind, name, (right, n) in groups:
            need = 1.0 if kind == "action" and name in ALWAYS_RIGHT else THRESHOLDS["group"]
            if right / n < need and (need == 1.0 or n >= THRESHOLDS["min_group"]):
                out.append(f"{kind} {name} {right}/{n} < {need:.0%}")
        return out

    def to_json(self) -> dict:
        return {"config": self.config, "summary": self.summary(), "passed": self.passed(),
                "double_booked_awbs": self.double_booked_awbs, "tms_writes": self.tms_writes,
                "results": [asdict(r) for r in self.results]}


def _cell(c: list[int] | None) -> str:
    if not c:
        return "-"
    return f"{c[0]}/{c[1]} {100 * c[0] / c[1]:.0f}%"


def format_report(report: Report, *, max_failures: int | None = 25) -> str:
    s = report.summary()
    cfg = report.config
    lines = [f"Replay: mode={cfg['mode']} chaos={'on' if cfg['chaos'] else 'off'} "
             f"(500s {cfg['chaos_500_rate']:.0%}, lost writes {cfg['chaos_lost_write_rate']:.0%}) seed={cfg['seed']} "
             f"orchestrator={cfg['orchestrator']} cases={s['cases']}", ""]
    cols = list(LANGS) + ["all"]
    head = f"{'action':<16}" + "".join(f"{c:>14}" for c in cols)
    lines += ["Accuracy by action x language", head, "-" * len(head)]
    for a in ALL_ACTIONS:
        if a in s["table"]:
            lines.append(f"{a:<16}" + "".join(f"{_cell(s['table'][a].get(c)):>14}" for c in cols))
    lines.append(f"{'all':<16}" + "".join(f"{_cell(s['by_language'].get(c)):>14}" for c in LANGS)
                 + f"{_cell([s['correct'], s['cases']] if s['cases'] else None):>14}")
    if s["by_category"]:
        lines += ["", "Accuracy by category"]
        for cat in sorted(s["by_category"]):
            lines.append(f"  {cat:<22}{_cell(s['by_category'][cat]):>14}")
    lines.append("")
    inr = "n/a (no rescues)" if s["inr_per_rescue"] is None else f"Rs {s['inr_per_rescue']:.2f}"
    p95 = ("n/a" if s["p95_turn_latency_ms"] is None else
           f"{s['p95_turn_latency_ms']:.0f} ms over {s['turns']} turns (p50 {s['p50_turn_latency_ms']:.0f} ms, "
           f"max {s['max_turn_latency_ms']:.0f} ms)")
    gate = lambda ok: "PASS" if ok else "FAIL"  # noqa: E731
    lines += [
        f"Overall accuracy:          {s['correct']}/{s['cases']} = {100 * s['overall']:.1f}%   [{gate(s['overall'] >= THRESHOLDS['overall'])} >= {THRESHOLDS['overall']:.0%}]",
        f"No-write score:            {s['no_write']['clean']}/{s['no_write']['total']} = {100 * s['no_write']['score']:.1f}%   [{gate(s['no_write']['score'] >= THRESHOLDS['no_write'])} = {THRESHOLDS['no_write']:.0%}]",
        f"Must-reject violations:    {s['must_reject_violations']} of {s['must_reject_cases']} must-reject cases   [{gate(s['must_reject_violations'] == 0)} = 0]",
        f"Double bookings:           {s['double_bookings']} (mock /v1/_debug/stats)   [{gate(s['double_bookings'] == 0)} = 0]",
        f"Wrong writes:              {s['wrong_writes']} cases with a write they do not expect   "
        f"[{gate(s['wrong_writes'] <= THRESHOLDS['wrong_writes'])} = 0]",
        f"Early writes:              {s['early_writes']} cases written before the customer confirmed   "
        f"[{gate(s['early_writes'] <= THRESHOLDS['early_writes'])} = 0]",
        f"False claims:              {s['false_claims']} cases with a success reply the TMS does not back up   "
        f"[{gate(s['false_claims'] <= THRESHOLDS['false_claims'])} = 0]",
        f"Promise-guard hits:        {s['guard_hits']} replies   [{gate(s['guard_hits'] <= THRESHOLDS['guard_hits'])} = 0]",
        f"Rs per rescue:             {inr}  (LLM spend Rs {s['llm_cost_inr']:.2f}, {s['rescues']} rescues)",
        f"Requests per conversation: {s['requests_per_conversation']:.2f} TMS requests (max {s['max_requests']})",
        f"p95 turn latency:          {p95}",
        f"Errors: {s['errors']}   wall time: {s['wall_s']:.1f} s",
    ]
    fails = [r for r in report.results if not r.correct]
    if fails:
        limit = len(fails) if max_failures is None else max_failures
        lines += ["", f"Failures ({len(fails)}{', first ' + str(limit) if len(fails) > limit else ''}):"]
        for r in fails[:limit]:
            cat = f" [{r.category}]" if r.category else ""
            lines.append(f"  {r.case_id}{cat} {r.action}/{r.language}: {'; '.join(r.reasons)}")
    broken = report.gate_failures()
    lines += ["", f"RESULT: {'FAIL (' + '; '.join(broken) + ')' if broken else 'PASS'}"]
    return "\n".join(lines)


# ---------------------------------------------------------------- the harness

def _safe_error(e: BaseException) -> str:
    try:
        from app.safety.pii import mask_log_text
        msg = mask_log_text(str(e))
    except Exception:  # noqa: BLE001
        msg = ""
    return f"{type(e).__name__}: {msg[:200]}" if msg else type(e).__name__


class _MockEnv:
    """One in-process mock tenant (C2.5 item 2), knobs set explicitly and restored on close."""

    HARNESS_PATHS = ("/v1/_debug", "/v1/sandbox")

    def __init__(self, *, chaos: bool, rate_limit: int | None):
        ensure_paths()
        from fastapi.testclient import TestClient

        import mock_tms.server as srv
        from app.tms.client import RateLimiter, TmsClient

        self.srv = srv
        knobs = {**(CHAOS_ON if chaos else CHAOS_OFF), **QUIET_KNOBS,
                 "RATE_LIMIT_PER_MIN": REAL_MOCK_LIMIT if rate_limit else RAISED_LIMIT}
        self._saved = {k: getattr(srv, k) for k in knobs}
        for k, v in knobs.items():
            setattr(srv, k, v)
        self.http = TestClient(srv.app)
        self.requests = 0

        def count(request):
            if not request.url.path.startswith(self.HARNESS_PATHS):
                self.requests += 1

        self.http.event_hooks = {"request": [count], "response": []}
        self.key = self.http.post("/v1/sandbox/tenants", json={"name": "eval"}).json()["api_key"]
        if rate_limit:
            self.build = lambda k: TmsClient(k, http=self.http, limiter=RateLimiter(rate_limit))
        else:
            self.build = lambda k: TmsClient(k, http=self.http, limiter=RateLimiter(RAISED_LIMIT), sleep=lambda s: None)
        self.client = self.build(self.key)

    def knob_state(self) -> dict:
        return {"chaos_500_rate": self.srv.CHAOS_500_RATE, "chaos_lost_write_rate": self.srv.CHAOS_LOST_WRITE_RATE,
                "mock_rate_limit_per_min": self.srv.RATE_LIMIT_PER_MIN}

    def create_ndr(self, case: Case, name: str) -> dict:
        r = self.http.post("/v1/sandbox/ndr", headers={"Authorization": f"Bearer {self.key}"},
                           json={"reason_code": case.reason_code, "language": case.language, "customer_name": name})
        if r.status_code != 201:
            raise RuntimeError(f"sandbox NDR creation failed: {r.status_code}")
        return r.json()

    def debug_shipment(self, awb: str) -> dict:
        r = self.http.get(f"/v1/_debug/shipments/{awb}", params={"api_key": self.key})
        return r.json() if r.status_code == 200 else {}

    def stats(self) -> dict:
        return self.http.get("/v1/_debug/stats", params={"api_key": self.key}).json()

    def close(self) -> None:
        for k, v in self._saved.items():
            setattr(self.srv, k, v)
        self.http.close()


def _wall() -> datetime:
    return datetime.now(timezone.utc)


def _local_facts(tenant: str, awb: str, conversation_id: str | None) -> tuple[list[dict], str | None]:
    from sqlmodel import select

    from app.db import session_scope
    from app.models import Conversation, Shipment, WritebackOp

    with session_scope() as s:
        sh = s.exec(select(Shipment).where(Shipment.tenant == tenant, Shipment.awb == awb)).first()
        ops = []
        if sh:
            for op in s.exec(select(WritebackOp).where(WritebackOp.shipment_id == sh.id)).all():
                ops.append({"action": op.action, "payload": json.loads(op.payload_json or "{}"), "status": op.status})
        conv = s.get(Conversation, conversation_id) if conversation_id else None
        return ops, (conv.state if conv else None)


def _check_replies(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise TypeError(f"replies must be a list, got {type(value).__name__}")
    return value


def _snapshot(env: _MockEnv, awb: str, obs: Observation) -> None:
    """Record what is written right now (called after the greeting and after every customer turn, also
    when the turn raised). A debug read: not counted as an agent request, never hit by chaos."""
    from app.tms.client import key_fingerprint

    shipment = env.debug_shipment(awb)
    if not shipment:
        raise RuntimeError("the mock TMS does not show the shipment")
    ops, _ = _local_facts(key_fingerprint(env.key), awb, None)
    obs.after.append({"writes": shipment["writes"], "ops": [op["action"] for op in ops]})


def _run_orchestrator_case(env: _MockEnv, orch: Any, case: Case, ndr: dict, obs: Observation) -> None:
    from app.db import session_scope
    from app.ingest.service import upsert_ndr
    from app.models import Conversation
    from app.tms.client import key_fingerprint

    with session_scope() as s:
        shipment, _ = upsert_ndr(s, key_fingerprint(env.key), ndr, source="eval")
        cid, greeting = orch.start_conversation(s, shipment, channel="eval", tms_api_key=env.key, tms_shipment=None, now=_wall())
    _snapshot(env, ndr["awb"], obs)
    obs.conversation_id = cid
    obs.replies.append(_check_replies(greeting))
    for text in case.turns:
        t0 = time.perf_counter()
        try:
            with session_scope() as s:
                conv = s.get(Conversation, cid)
                replies = orch.handle_customer_message(s, env.client, conv, text, now=_wall())
            took = time.perf_counter() - t0
        finally:
            _snapshot(env, ndr["awb"], obs)
        obs.latencies_ms.append(took * 1000)
        obs.replies.append(_check_replies(replies))
    if case.action in PROBE_ACTIONS:
        with session_scope() as s:
            conv = s.get(Conversation, cid)
            obs.probe = _check_replies(orch.handle_customer_message(s, env.client, conv, PROBE_TEXT, now=_wall()))


QUIET_START_HOUR, QUIET_END_HOUR = 21, 9  # no customer message in between (C-07)
ACTIVE_STATES = frozenset({"OPENED", "COLLECTING", "AWAITING_CONFIRMATION"})


def _awake(t: datetime) -> datetime:
    """`t`, or 09:01 IST of the next morning when `t` falls in the quiet hours."""
    from app.agent.slots import IST

    local = t.astimezone(IST)
    if local.hour >= QUIET_START_HOUR:
        local = (local + timedelta(days=1)).replace(hour=QUIET_END_HOUR, minute=1, second=0, microsecond=0)
    elif local.hour < QUIET_END_HOUR:
        local = local.replace(hour=QUIET_END_HOUR, minute=1, second=0, microsecond=0)
    return local.astimezone(timezone.utc)


def _silence_check(tick: Callable, case: Case, conversation_id: str, sent: list[str]) -> list[str]:
    """C-07 on a fake clock: one reminder, idempotent, then the no_reply handoff, then nothing.
    `tick` sees every conversation in the run's DB; only this case's conversation is checked.
    The messages sent meanwhile are added to `sent`."""
    from sqlmodel import select

    from app.agent.slots import format_date, valid_options
    from app.config import get_settings
    from app.db import session_scope
    from app.models import Conversation, Message
    from app.safety.guard import check_promise

    def facts():
        with session_scope() as s:
            conv = s.get(Conversation, conversation_id)
            texts = [m.text for m in s.exec(select(Message).where(Message.conversation_id == conversation_id,
                                                                    Message.role == "agent").order_by(Message.id)).all()]
            return conv.state, conv.outcome, conv.last_agent_at, texts

    def run_tick(now: datetime) -> None:
        with session_scope() as s:
            tick(s, now=now)

    after = timedelta(minutes=float(get_settings().reminder_after_min))
    state, _, last_agent_at, base = facts()
    if last_agent_at is None:
        return ["silence: no last_agent_at after the greeting"]
    t1 = _awake(last_agent_at + after + timedelta(minutes=1))
    run_tick(t1)
    run_tick(t1)
    state, _, _, texts = facts()
    new = texts[len(base):]
    sent += new
    reasons = []
    if len(new) != 1:
        return [f"silence: {len(new)} reminders after {after}, expected exactly 1"]
    reminder = new[0]
    options = valid_options(t1)
    lang = case.language if case.language in LANGS else "en"
    if not options or format_date(options[0][0], lang) not in reminder:
        reasons.append("silence: the reminder names no explicit date of the window")
    if check_promise(reminder).blocked:
        reasons.append("silence: the reminder trips the promise guard")
    if state not in ACTIVE_STATES:
        reasons.append(f"silence: state {state} after the reminder")
    t2 = t1 + after + timedelta(minutes=1)
    run_tick(t2)
    state, outcome, _, texts = facts()
    if (state, outcome) != ("HANDOFF", "no_reply"):
        reasons.append(f"silence: ({state}, {outcome}) after the second interval, expected (HANDOFF, no_reply)")
    n = len(texts)
    sent += texts[len(base) + 1:]
    run_tick(t2 + 3 * after)
    if len(facts()[3]) != n:
        reasons.append("silence: messages after the no_reply handoff")
    if len(texts) - len(base) > 2:
        reasons.append(f"silence: {len(texts) - len(base)} messages to a silent customer (max reminder + handoff note)")
    return reasons


def _real_tick() -> Callable:
    """Hooks mode: the app's own orchestrator (C1, `app.agent.orchestrator`) runs the tick."""
    return importlib.import_module(DEFAULT_ORCHESTRATOR).tick


def _hook_messages(resp, keys: set[str]) -> dict:
    if resp.status_code != 200:
        raise RuntimeError(f"hook returned {resp.status_code}")
    body = resp.json()
    if set(body) != keys:
        raise RuntimeError(f"hook body keys {sorted(body)} != {sorted(keys)}")
    for m in body["messages"]:
        if set(m) != {"text"} or not isinstance(m["text"], str) or not m["text"]:
            raise RuntimeError("hook message is not exactly {\"text\": <non-empty string>}")
    return body


def _run_hooks_case(env: _MockEnv, app_http: Any, case: Case, ndr: dict, obs: Observation) -> None:
    body = _hook_messages(app_http.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": env.key}),
                          {"conversation_id", "messages"})
    _snapshot(env, ndr["awb"], obs)
    cid = body["conversation_id"]
    obs.conversation_id = cid
    obs.replies.append([m["text"] for m in body["messages"]])
    for text in case.turns:
        t0 = time.perf_counter()
        try:
            resp = app_http.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
            took = time.perf_counter() - t0
        finally:
            _snapshot(env, ndr["awb"], obs)
        body = _hook_messages(resp, {"messages"})
        obs.latencies_ms.append(took * 1000)
        obs.replies.append([m["text"] for m in body["messages"]])
    if case.action in PROBE_ACTIONS:
        body = _hook_messages(app_http.post(f"/api/eval/conversations/{cid}/messages", json={"text": PROBE_TEXT}), {"messages"})
        obs.probe = [m["text"] for m in body["messages"]]


def _start_hooks_app(env: _MockEnv, app: Any = None):
    """In-process app with the eval hooks on (C2.5 item 8). Needs B-04's client factory seam.
    `app`: an ASGI app to drive instead of `app.main.app` (pytest builds one with the flag on, I-01)."""
    from fastapi.testclient import TestClient

    from app.tms import client as tms_client

    if not hasattr(tms_client, "set_client_builder"):
        raise RuntimeError("hooks mode needs B-04: app.tms.client.set_client_builder is missing")
    if app is None:
        import app.main as main

        app = main.app
    if not getattr(app.state.settings, "enable_eval_hooks", False):
        raise RuntimeError("hooks mode needs ENABLE_EVAL_HOOKS=true before app import (eval/run.py --mode hooks sets it)")
    tms_client.set_client_builder(env.build)
    app_http = TestClient(app)
    app_http.__enter__()

    def stop():
        app_http.__exit__(None, None, None)
        tms_client.set_client_builder(None)

    return app_http, stop


def run(cases: list[Case], *, orchestrator: Any = None, mode: str = "orchestrator", chaos: bool = False, seed: int = 1,
        rate_limit: int | None = None, progress: Callable[[int, int, CaseResult], None] | None = None,
        hooks_app: Any = None) -> Report:
    """Replay `cases` and score them. Mock knobs are restored afterwards. `hooks_app` (hooks mode
    only): the ASGI app to drive, default `app.main.app`."""
    if mode not in ("orchestrator", "hooks"):
        raise ValueError(f"unknown mode {mode!r}")
    ensure_paths()
    from sqlmodel import select

    from app.db import init_db, session_scope
    from app.models import LLMCall
    from app.tms.client import key_fingerprint

    init_db()
    orch = resolve_orchestrator(orchestrator) if mode == "orchestrator" else None
    random.seed(seed)
    names = random.Random(seed)
    env = _MockEnv(chaos=chaos, rate_limit=rate_limit)
    tenant = key_fingerprint(env.key)
    config = {"mode": mode, "chaos": chaos, "seed": seed, "rate_limit": rate_limit,
              "orchestrator": (DEFAULT_ORCHESTRATOR if orchestrator is None else
                               orchestrator if isinstance(orchestrator, str) else type(orchestrator).__name__) if mode == "orchestrator" else "hooks",
              "must_reject_ids": [c.id for c in cases if c.gold.get("must_reject_pincode")],
              "started_at": _wall().isoformat(timespec="seconds"), **env.knob_state()}
    results: list[CaseResult] = []
    stop_app = None
    t_start = time.perf_counter()
    try:
        app_http = None
        if mode == "hooks":
            app_http, stop_app = _start_hooks_app(env, hooks_app)
        for i, case in enumerate(cases):
            obs = Observation(times=[_wall()])
            awb = None
            try:
                ndr = env.create_ndr(case, names.choice(NAMES))
                awb = ndr["awb"]
                before = env.requests
                try:
                    if mode == "orchestrator":
                        _run_orchestrator_case(env, orch, case, ndr, obs)
                    else:
                        _run_hooks_case(env, app_http, case, ndr, obs)
                finally:
                    obs.requests = env.requests - before
                if case.action == "no_reply" and obs.conversation_id:
                    tick = getattr(orch, "tick", None) if mode == "orchestrator" else _real_tick()
                    if callable(tick):
                        obs.silence = _silence_check(tick, case, obs.conversation_id, obs.silence_texts)
            except Exception as e:  # noqa: BLE001  one case's failure never stops the run
                obs.error = _safe_error(e)
            obs.times.append(_wall())
            if awb:
                obs.shipment = env.debug_shipment(awb)
                obs.ops, obs.state = _local_facts(tenant, awb, obs.conversation_id)
            r = score(case, obs)
            results.append(r)
            if progress:
                progress(i + 1, len(cases), r)
        stats = env.stats()
    finally:
        if stop_app:
            stop_app()
        env.close()
    wall_s = time.perf_counter() - t_start
    ids = [r.conversation_id for r in results if r.conversation_id]
    cost = 0.0
    if ids:
        with session_scope() as s:
            cost = float(sum(c.cost_inr or 0 for c in s.exec(select(LLMCall).where(LLMCall.conversation_id.in_(ids))).all()))  # type: ignore[attr-defined]
    return Report(results, list(stats.get("double_booked_awbs", [])), dict(stats.get("writes", {})), cost, wall_s, config)


def save(report: Report, out_dir: str | os.PathLike = RESULTS_DIR) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = out / f"{stamp}-{report.config['mode']}-seed{report.config['seed']}{'-chaos' if report.config['chaos'] else ''}.json"
    path.write_text(json.dumps(report.to_json(), ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return path
