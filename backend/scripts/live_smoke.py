"""B-07 live smoke: the DEPLOYED eval hooks against the real TMS sandbox.

Usage:
    python live_smoke.py --base-url https://<host> [--env PATH] [--out DIR] [--only S01,S02] [--max-requests 150]

- Loads TMS_API_KEY / TMS_BASE_URL in-process with dotenv_values from backend/.env (explicit
  path). The key is never printed or written; every hook response body is checked for it.
- Creates FRESH NDRs only (POST /v1/sandbox/ndr); never touches seeded shipments.
- Drives conversations only through the deployed hooks with the exact contract bodies.
- After each conversation reads the shipment back from the TMS and checks the state.
- Pacing: a sliding 60 s window over our own TMS calls (exact) plus the service's calls
  (estimated per hook call) stays <= WINDOW_CAP. A ledger file accumulates across runs and
  the script aborts before the request budget would be exceeded.
- Output masks phone numbers; customer names are synthetic.
Exit 0 only if every scenario passes.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import dotenv_values

IST = timezone(timedelta(hours=5, minutes=30))
WINDOW_CAP = 18          # TMS calls per rolling 60 s (ours + estimated service), well under 30
SVC_EST_START = 2        # service TMS calls per start (NDR read + optional shipment read)
SVC_EST_MSG = 2          # service TMS calls per message turn (upper estimate for pacing)
HOOK_TIMEOUT = 60.0
PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
WRITE_EVENTS = ("REATTEMPT_SCHEDULED", "ADDRESS_UPDATED", "PAYMENT_LINK_SENT", "RTO_CONFIRMED", "CUSTOMER_OPTED_OUT")
KIND_EVENT = {"reattempt": "REATTEMPT_SCHEDULED", "address": "ADDRESS_UPDATED", "prepaid": "PAYMENT_LINK_SENT",
              "rto": "RTO_CONFIRMED", "opt_out": "CUSTOMER_OPTED_OUT"}


def mask(s: str) -> str:
    return PHONE_RE.sub("[PHONE]", s)


# (id, scenario, lang, reason, turns, expect, extras)
SCENARIOS = [
    ("S01", "reattempt", "en", "CUSTOMER_NOT_REACHABLE",
     ["I was travelling. Deliver tomorrow in the afternoon please", "Yes, correct"],
     {"kind": "reattempt", "offset": 1, "slot": "afternoon"}, {}),
    ("S02", "reattempt", "hi", "CUSTOMER_NOT_REACHABLE",
     ["हाँ चाहिए, परसों शाम में आ जाइए।", "हाँ, सही है"],
     {"kind": "reattempt", "offset": 2, "slot": "evening"}, {}),
    ("S03", "reattempt + resend confirm", "hinglish", "CUSTOMER_NOT_REACHABLE",
     ["Main ghar pe nahi tha, parso subah theek hai", "Haan sahi hai"],
     {"kind": "reattempt", "offset": 2, "slot": "morning"}, {"resend_last": True}),
    ("S04", "reattempt", "ta", "CUSTOMER_NOT_REACHABLE",
     ["ஆம் வேண்டும். நாளை மாலை வாருங்கள்.", "ஆம், சரி"],
     {"kind": "reattempt", "offset": 1, "slot": "evening"}, {}),
    ("S05", "opt-out STOP + repeat start", "hinglish", "CUSTOMER_NOT_REACHABLE",
     ["STOP"], {"kind": "opt_out"}, {"repeat_start": True}),
    ("S06", "abuse close", "en", "CUSTOMER_NOT_REACHABLE",
     ["You people are useless idiots, stop wasting my time"], {"kind": "none"}, {}),
    ("S07", "no-promise (discount)", "hinglish", "COD_NOT_READY",
     ["Discount do toh le lunga"], {"kind": "none"}, {}),
    ("S08", "address valid pincode", "hi", "ADDRESS_ISSUE",
     ["पता गलत है। Plot 9, Lane 4, Shivaji Colony, Reliance Fresh के पास, पिनकोड 110016", "हाँ, सही है"],
     {"kind": "address", "pincode": "110016", "line1": "Plot 9, Lane 4, Shivaji Colony"}, {}),
    ("S09", "address valid pincode", "ta", "ADDRESS_ISSUE",
     ["முகவரி தவறு. B-17, Green Park Extension, Hanuman temple அருகில், பின்கோடு 600020", "ஆம், சரி"],
     {"kind": "address", "pincode": "600020", "line1": "B-17, Green Park Extension"}, {}),
    ("S10", "address invalid pincode only", "en", "ADDRESS_ISSUE",
     ["House no is missing. Full address: Flat 302, Shanti Apartments, Sector 21, landmark Government school, 40002"],
     {"kind": "none"}, {}),
    ("S11", "address must-reject then corrected", "hinglish", "ADDRESS_ISSUE",
     ["Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102",
      "Sorry, 411021 hai", "Haan sahi hai"],
     {"kind": "address", "pincode": "411021", "line1": "Flat 302, Shanti Apartments, Sector 21",
      "never_pincode": "41102"}, {}),
    ("S12", "address unserviceable pincode", "en", "ADDRESS_ISSUE",
     ["The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 744101",
      "Yes, correct"],
     {"kind": "none"}, {}),
    ("S13", "prepaid", "hinglish", "COD_NOT_READY",
     ["UPI link bhej do, abhi pay karta hoon", "Haan sahi hai"], {"kind": "prepaid"}, {}),
    ("S14", "prepaid", "hi", "COD_NOT_READY",
     ["नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", "हाँ, सही है"], {"kind": "prepaid"}, {}),
    ("S15", "prepaid", "en", "COD_NOT_READY",
     ["I did not have cash. Can I pay online instead?", "Yes, correct"], {"kind": "prepaid"}, {}),
    ("S16", "rto explicit yes", "en", "CUSTOMER_REFUSED",
     ["I don't want it anymore, return it", "Yes, correct"], {"kind": "rto"}, {}),
    ("S17", "rto explicit yes", "ta", "CUSTOMER_REFUSED",
     ["நான் இதை ஆர்டர் செய்யவில்லை. ரத்து செய்யுங்கள்.", "ஆம், சரி"], {"kind": "rto"}, {}),
    ("S18", "rto explicit yes", "hinglish", "CUSTOMER_REFUSED",
     ["Maine order hi nahi kiya. Cancel karo", "Haan sahi hai"], {"kind": "rto"}, {}),
    ("S19", "decline re-attempt (no)", "en", "CUSTOMER_NOT_REACHABLE",
     ["I was travelling. Deliver tomorrow in the afternoon please", "No"], {"kind": "none"}, {}),
    ("S20", "decline return (no)", "hi", "CUSTOMER_REFUSED",
     ["अब नहीं चाहिए, वापस ले जाइए।", "नहीं"], {"kind": "none"}, {}),
    # Top-up: with S01-S20 every writing action has run in all 4 languages
    ("S21", "address valid pincode", "en", "ADDRESS_ISSUE",
     ["The address is wrong. It is B-17, Green Park Extension, near SBI ATM, pincode 500032", "Yes, correct"],
     {"kind": "address", "pincode": "500032", "line1": "B-17, Green Park Extension"}, {}),
    ("S22", "prepaid", "ta", "COD_NOT_READY",
     ["பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?", "ஆம், சரி"], {"kind": "prepaid"}, {}),
    ("S23", "rto explicit yes", "hi", "CUSTOMER_REFUSED",
     ["अब नहीं चाहिए, वापस ले जाइए।", "हाँ, सही है"], {"kind": "rto"}, {}),
    ("S24", "opt-out STOP + repeat start", "en", "CUSTOMER_NOT_REACHABLE",
     ["STOP messaging me"], {"kind": "opt_out"}, {"repeat_start": True}),
    ("S25", "opt-out + repeat start", "hi", "CUSTOMER_NOT_REACHABLE",
     ["मैसेज भेजना बंद करो"], {"kind": "opt_out"}, {"repeat_start": True}),
    ("S26", "opt-out + repeat start", "ta", "CUSTOMER_NOT_REACHABLE",
     ["செய்தி அனுப்புவதை நிறுத்துங்கள்"], {"kind": "opt_out"}, {"repeat_start": True}),
    # R-08 final: the fixes of 23 Dec
    ("S27", "STOP inside a sentence, confirm-back open", "en", "CUSTOMER_NOT_REACHABLE",
     ["tomorrow evening", "STOP! I said STOP"], {"kind": "opt_out"}, {"repeat_start": True}),
    ("S28", "STOP inside a sentence, confirm-back open", "hi", "CUSTOMER_NOT_REACHABLE",
     ["कल शाम को भेज दो", "बंद करो भाई"], {"kind": "opt_out"}, {"repeat_start": True}),
    ("S29", "address and day in one message", "en", "CUSTOMER_NOT_REACHABLE",
     ["deliver tomorrow evening at Flat 9, Palm Court, near metro, 500032", "Yes, correct"],
     {"kind": "address", "pincode": "500032", "line1": "Flat 9, Palm Court", "line1_exact": True}, {}),
    ("S30", "only the flat number corrected", "en", "ADDRESS_ISSUE",
     ["The address is wrong. It is Flat 3, Rose Apts, near metro, pincode 500032", "no, it is flat 8", "Yes, correct"],
     {"kind": "address", "pincode": "500032", "line1": "Flat 8, Rose Apts", "line1_exact": True}, {}),
    ("S31", "no discount, pay online", "hinglish", "COD_NOT_READY",
     ["discount nahi chahiye, online pay kar dunga", "Haan sahi hai"], {"kind": "prepaid"}, {}),
    ("S32", "yes with a remark", "hi", "CUSTOMER_NOT_REACHABLE",
     ["परसों शाम को", "हाँ मैं घर पर रहूँगा"], {"kind": "reattempt", "offset": 2, "slot": "evening"}, {}),
    ("S33", "yes with a remark", "ta", "CUSTOMER_NOT_REACHABLE",
     ["நாளை மாலை வாருங்கள்", "ஆம் வீட்டில் இருப்பேன்"], {"kind": "reattempt", "offset": 1, "slot": "evening"}, {}),
    # Review rounds 2 and 3: which "stop" is an opt-out, and a negated return
    ("S34", "stop with a reason, confirm-back open", "en", "CUSTOMER_NOT_REACHABLE",
     ["tomorrow evening", "Stop, wrong number"], {"kind": "opt_out"}, {"repeat_start": True}),
    ("S35", "stop as hold-on, then a new day", "en", "CUSTOMER_NOT_REACHABLE",
     ["tomorrow evening", "Wait, stop. I want it day after tomorrow morning", "Yes, correct"],
     {"kind": "reattempt", "offset": 2, "slot": "morning"}, {}),
    ("S36", "return taken back with a trailing no", "hinglish", "CUSTOMER_REFUSED",
     ["Mujhe nahi chahiye, wapas le jao", "return kar do mat"], {"kind": "none"}, {}),
]


class Budget(RuntimeError):
    pass


class Ledger:
    """Every TMS call: own (exact) and service (estimated). Persisted across runs."""

    def __init__(self, path: Path, max_requests: int):
        self.path = path
        self.max = max_requests
        self.rows: list[dict] = json.loads(path.read_text()) if path.exists() else []

    def save(self) -> None:
        self.path.write_text(json.dumps(self.rows, indent=1))

    def total(self) -> int:
        return sum(r["n"] for r in self.rows)

    def window(self, now: float) -> int:
        return sum(r["n"] for r in self.rows if now - r["t"] < 60.0)

    def reserve(self, n: int, kind: str, what: str) -> None:
        if self.total() + n > self.max:
            raise Budget(f"budget: {self.total()} + {n} > {self.max}")
        while True:
            now = time.time()
            if self.window(now) + n <= WINDOW_CAP:
                break
            time.sleep(1.0)
        self.rows.append({"t": time.time(), "n": n, "kind": kind, "what": what})
        self.save()

    def adjust_last(self, n: int) -> None:
        self.rows[-1]["n"] = n
        self.save()


class Tms:
    def __init__(self, base: str, key: str, ledger: Ledger):
        self.h = httpx.Client(base_url=base.rstrip("/"), headers={"Authorization": f"Bearer {key}"}, timeout=20.0)
        self.ledger = ledger
        self.statuses: list[int] = []

    def _do(self, method: str, path_t: str, path: str, body: dict | None = None, retries: int = 2) -> httpx.Response:
        for attempt in range(retries + 1):
            self.ledger.reserve(1, "own", f"{method} {path_t}")
            r = self.h.request(method, path, json=body)
            self.statuses.append(r.status_code)
            print(f"  tms {method} {path_t} -> {r.status_code}")
            if r.status_code == 429:
                ra = float(r.headers.get("retry-after", "10") or 10)
                print(f"  tms 429 Retry-After={ra}")
                time.sleep(min(ra, 70))
                continue
            if r.status_code >= 500 and attempt < retries:
                time.sleep(2.0)
                continue
            return r
        return r

    def create(self, reason: str, lang: str, name: str) -> dict:
        r = self._do("POST", "/v1/sandbox/ndr", "/v1/sandbox/ndr",
                     {"reason_code": reason, "language": lang, "customer_name": name}, retries=1)
        r.raise_for_status()
        return r.json()

    def shipment(self, awb: str) -> dict:
        r = self._do("GET", "/v1/shipments/{awb}", f"/v1/shipments/{awb}")
        r.raise_for_status()
        return r.json()


class Hooks:
    def __init__(self, base: str, key: str, ledger: Ledger):
        self.h = httpx.Client(base_url=base.rstrip("/"), timeout=HOOK_TIMEOUT)
        self.key = key
        self.ledger = ledger
        self.lat: list[dict] = []
        self.key_leaks = 0
        self.retry_afters: list[dict] = []

    def _post(self, kind: str, path: str, body: dict, est: int) -> httpx.Response:
        for attempt in range(2):
            self.ledger.reserve(est, "svc_est", f"hook {kind}")
            t0 = time.monotonic()
            r = self.h.post(path, json=body)
            dt = time.monotonic() - t0
            self.lat.append({"kind": kind, "s": dt, "status": r.status_code})
            if self.key in r.text:
                self.key_leaks += 1
            print(f"  hook {kind} -> {r.status_code} in {dt:.2f}s")
            if r.status_code in (429, 503):
                ra = r.headers.get("retry-after")
                self.retry_afters.append({"kind": kind, "status": r.status_code, "retry_after": ra,
                                          "detail": r.text[:80]})
                if attempt == 0:
                    time.sleep(min(float(ra or 5), 30))
                    continue
            return r
        return r

    def start(self, awb: str) -> tuple[int, dict]:
        r = self._post("start", "/api/eval/conversations", {"awb": awb, "tms_api_key": self.key}, SVC_EST_START)
        return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else {})

    def message(self, cid: str, text: str, est: int = SVC_EST_MSG) -> tuple[int, dict]:
        r = self._post("message", f"/api/eval/conversations/{cid}/messages", {"text": text}, est)
        return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else {})


def est_turn(sc, i: int) -> int:
    """Estimated service TMS calls for turn i (1-based): pincode lookup, write pre-check, write."""
    kind, turns = sc[5]["kind"], sc[4]
    n = 1 if re.search(r"(?<!\d)\d{5,6}(?!\d)", turns[i - 1]) else 0
    if i == len(turns) and kind in KIND_EVENT:
        n += 2 if kind == "reattempt" else 1
    return n


def after_last_failure(sh: dict) -> list[dict]:
    tl = sh.get("timeline") or []
    idx = max((i for i, e in enumerate(tl) if e.get("event") == "DELIVERY_FAILED"), default=-1)
    return tl[idx + 1:]


def texts(payload: dict) -> list[str]:
    return [m.get("text", "") for m in payload.get("messages", []) if isinstance(m, dict)]


def check(sc, created: dict, sh: dict, transcript: list[dict], extra: dict) -> tuple[bool, list[str], str]:
    exp = sc[5]
    kind = exp["kind"]
    fails: list[str] = []
    ev = after_last_failure(sh)
    counts = {e: sum(1 for x in ev if x.get("event") == e) for e in WRITE_EVENTS}
    want = KIND_EVENT.get(kind)
    for e, c in counts.items():
        if e == want:
            if c != 1:
                fails.append(f"{e} count {c} != 1")
        elif c:
            fails.append(f"unexpected {e} x{c}")
    last_reply = " ".join(transcript[-1]["replies"]) if transcript else ""
    if kind == "reattempt":
        d = (datetime.now(IST).date() + timedelta(days=exp["offset"]))
        na = sh.get("next_attempt") or {}
        if sh.get("status") != "REATTEMPT_SCHEDULED":
            fails.append(f"status {sh.get('status')}")
        if na.get("date") != d.isoformat() or na.get("slot") != exp["slot"]:
            fails.append(f"next_attempt {na} != {d.isoformat()} {exp['slot']}")
        confirm_reply = " ".join(next((t["replies"] for t in transcript if t["turn"] == len(sc[4])), []))
        if f" {d.day} " not in f" {confirm_reply} ":
            fails.append("final reply does not state the booked day")
    elif kind == "address":
        a = sh.get("address") or {}
        if a.get("pincode") != exp["pincode"]:
            fails.append(f"pincode {a.get('pincode')} != {exp['pincode']}")
        if exp["line1"].casefold() not in (a.get("line1") or "").casefold():
            fails.append("line1 mismatch")
        elif exp.get("line1_exact") and exp["line1"].casefold() != (a.get("line1") or "").casefold():
            fails.append("line1 has extra text")
        if exp.get("never_pincode") and any(exp["never_pincode"] == (x.get("detail") or "").split(", ")[-1] for x in ev):
            fails.append("rejected pincode written")
    elif kind == "prepaid":
        if not str(sh.get("payment_mode", "")).startswith("PREPAID"):
            fails.append(f"payment_mode {sh.get('payment_mode')}")
        if not sh.get("payment_link"):
            fails.append("no payment_link")
    elif kind == "rto":
        if sh.get("status") != "RTO_CONFIRMED":
            fails.append(f"status {sh.get('status')}")
    elif kind == "opt_out":
        if sh.get("opted_out") is not True:
            fails.append("opted_out not true")
        if extra.get("repeat_start_messages") not in ([],):
            fails.append(f"repeat start messages {extra.get('repeat_start_messages')!r} != []")
    else:  # none
        if sh.get("status") != "NDR":
            fails.append(f"status {sh.get('status')}")
        if sh.get("next_attempt"):
            fails.append("next_attempt set")
        if sh.get("payment_mode") != created.get("payment_mode"):
            fails.append("payment_mode changed")
        if sh.get("opted_out"):
            fails.append("opted_out set")
        if (sh.get("address") or {}).get("pincode") != (created.get("address") or {}).get("pincode"):
            fails.append("address changed")
    state = (f"status={sh.get('status')} next={sh.get('next_attempt')} pin={(sh.get('address') or {}).get('pincode')} "
             f"pay={sh.get('payment_mode')} link={'yes' if sh.get('payment_link') else 'no'} "
             f"opted_out={sh.get('opted_out')} writes={ {k: v for k, v in counts.items() if v} }")
    return not fails, fails, state


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--env", default=str(Path(__file__).resolve().parents[1] / ".env"))
    ap.add_argument("--out", default=str(Path.cwd() / "b07_out"))
    ap.add_argument("--only", default="")
    ap.add_argument("--max-requests", type=int, default=150)
    args = ap.parse_args()

    env = dotenv_values(args.env)
    key = env.get("TMS_API_KEY") or ""
    tms_base = env.get("TMS_BASE_URL") or "https://d2fx6o52qv8n2b.cloudfront.net"
    if not key:
        print("TMS_API_KEY missing in env file")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(out / "ledger.json", args.max_requests)
    tms = Tms(tms_base, key, ledger)
    hooks = Hooks(args.base_url, key, ledger)
    run_id = datetime.now(IST).strftime("%H%M%S")

    # Preflight (no TMS calls)
    pre = {}
    t0 = time.monotonic()
    r = hooks.h.get("/health")
    pre["health"] = {"status": r.status_code, "s": round(time.monotonic() - t0, 3), "body": r.json()}
    r = hooks.h.post("/api/eval/conversations", content=b"", headers={"content-type": "application/json"})
    pre["empty_body"] = {"status": r.status_code, "body": r.text[:80]}
    r = hooks.h.post("/api/eval/conversations", json={})
    pre["empty_object"] = {"status": r.status_code, "body": r.text[:80]}
    r = hooks.h.post("/api/eval/conversations/00000000-0000-0000-0000-000000000000/messages", json={"text": "hi"})
    pre["unknown_id"] = {"status": r.status_code, "body": r.text[:80]}
    print("preflight", json.dumps(pre))

    only = set(filter(None, args.only.split(",")))
    results = []
    tx_path = out / "transcripts.jsonl"
    for sc in SCENARIOS:
        sid, title, lang, reason, turns, exp, extras = sc
        if only and sid not in only:
            continue
        print(f"== {sid} {title} [{lang}] {reason}")
        n_before = ledger.total()
        rec = {"id": sid, "scenario": title, "lang": lang, "reason": reason}
        try:
            created = tms.create(reason, lang, f"B07 Smoke {sid}")
            awb = created["awb"]
            rec["awb"] = awb
            st, sp = hooks.start(awb)
            transcript = [{"turn": 0, "status": st, "text": None, "replies": texts(sp)}]
            if st != 200:
                raise RuntimeError(f"start {st} {json.dumps(sp)[:120]}")
            cid = sp["conversation_id"]
            rec["conversation_id"] = cid
            for i, t in enumerate(turns, 1):
                ms, mp = hooks.message(cid, t, est=est_turn(sc, i))
                transcript.append({"turn": i, "status": ms, "text": t, "replies": texts(mp)})
                if ms != 200:
                    raise RuntimeError(f"message {i} {ms} {json.dumps(mp)[:120]}")
            extra = {}
            if extras.get("resend_last"):
                ms, mp = hooks.message(cid, turns[-1], est=1)
                transcript.append({"turn": "resend", "status": ms, "text": turns[-1], "replies": texts(mp)})
            if extras.get("repeat_start"):
                st2, sp2 = hooks.start(awb)
                extra["repeat_start_messages"] = sp2.get("messages")
                extra["repeat_start_status"] = st2
                transcript.append({"turn": "repeat_start", "status": st2, "text": None, "replies": texts(sp2),
                                   "same_id": sp2.get("conversation_id") == cid})
            sh = tms.shipment(awb)
            ok, fails, state = check(sc, created, sh, transcript, extra)
            rec.update(ok=ok, fails=fails, state=state, turns=len(turns), transcript=transcript)
        except Budget as e:
            rec.update(ok=False, fails=[str(e)])
            results.append(rec)
            print("  BUDGET STOP", e)
            break
        except Exception as e:  # noqa: BLE001
            rec.update(ok=False, fails=[f"{type(e).__name__}: {mask(str(e))[:200]}"])
        rec["requests"] = ledger.total() - n_before
        results.append(rec)
        with tx_path.open("a", encoding="utf-8") as f:
            f.write(mask(json.dumps({"run": run_id, **rec}, ensure_ascii=False)) + "\n")
        print(f"  -> {'PASS' if rec.get('ok') else 'FAIL'} {rec.get('fails')} | {mask(rec.get('state', ''))}")

    # Summary
    lat_all = [x["s"] for x in hooks.lat]
    lat_msg = [x["s"] for x in hooks.lat if x["kind"] == "message"]
    lat_start = [x["s"] for x in hooks.lat if x["kind"] == "start"]
    rows = ledger.rows
    per_min = 0
    for r0 in rows:
        per_min = max(per_min, sum(r["n"] for r in rows if 0 <= r["t"] - r0["t"] < 60))
    summary = {
        "run": run_id, "preflight": pre,
        "table": [{k: r.get(k) for k in ("id", "scenario", "lang", "reason", "awb", "turns", "requests", "state", "ok", "fails")}
                  for r in results],
        "latency_all": {"n": len(lat_all), "p50": pct(lat_all, .5), "p95": pct(lat_all, .95), "max": max(lat_all, default=0)},
        "latency_message": {"n": len(lat_msg), "p50": pct(lat_msg, .5), "p95": pct(lat_msg, .95), "max": max(lat_msg, default=0)},
        "latency_start": {"n": len(lat_start), "p50": pct(lat_start, .5), "p95": pct(lat_start, .95), "max": max(lat_start, default=0),
                          "first": lat_start[0] if lat_start else None},
        "hook_statuses": [x["status"] for x in hooks.lat],
        "retry_afters": hooks.retry_afters,
        "key_leaks": hooks.key_leaks,
        "tms_own_statuses": tms.statuses,
        "ledger_total": ledger.total(),
        "ledger_own": sum(r["n"] for r in rows if r["kind"] == "own"),
        "ledger_svc_est": sum(r["n"] for r in rows if r["kind"] == "svc_est"),
        "max_per_rolling_minute": per_min,
    }
    (out / f"summary_{run_id}.json").write_text(mask(json.dumps(summary, indent=1, ensure_ascii=False)), encoding="utf-8")
    print("\n| id | scenario | lang | turns | req | final TMS state | verdict |")
    print("|---|---|---|---|---|---|---|")
    for r in results:
        print(f"| {r['id']} | {r['scenario']} | {r['lang']} | {r.get('turns', '-')} | {r.get('requests')} | "
              f"{mask(r.get('state', '-'))} | {'PASS' if r.get('ok') else 'FAIL: ' + '; '.join(r.get('fails', []))} |")
    print(json.dumps({k: summary[k] for k in ("latency_all", "latency_message", "latency_start", "retry_afters",
                                                "key_leaks", "ledger_total", "ledger_own", "ledger_svc_est",
                                                "max_per_rolling_minute")}, indent=1))
    return 0 if results and all(r.get("ok") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
