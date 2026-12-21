"""Live probe of the real TMS sandbox (task B-02). Records sanitised fixtures.

Usage (from anywhere):
    python backend/scripts/tms_probe.py --live --phase docs   # request 1: GET / -> docs.txt
    python backend/scripts/tms_probe.py --live --phase main   # the planned probe list

Without --live it exits non-zero before any network call.

Safety:
- Reads TMS_API_KEY / TMS_BASE_URL from backend/.env by absolute path; never prints them.
- A ledger (fixtures/tms/_ledger.json) counts every request across phases; the
  script aborts before request number MAX_REQUESTS + 1.
- Requests are paced >= PACE_S apart. 429 honours Retry-After (and counts).
- Only probe-created NDRs (POST /v1/sandbox/ndr) are ever written to.
- Prints only: request number, method, path template, status. Fixtures replace
  customer names, phones, address line1/landmark and address pincodes with
  placeholders.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MAX_REQUESTS = 30
PACE_S = 2.6
TIMEOUT_S = 20.0
MAX_RETRY_AFTER_S = 70.0

BACKEND = Path(__file__).resolve().parents[1]
ENV_FILE = BACKEND / ".env"
FIXTURES = BACKEND / "tests" / "fixtures" / "tms"
LEDGER = FIXTURES / "_ledger.json"
IST = timezone(timedelta(hours=5, minutes=30))

# Response headers worth keeping (lower-case). Everything else is dropped.
KEEP_HEADER_PREFIXES = ("x-", "retry-after", "ratelimit", "idempotent", "idempotency", "content-type", "location")
DROP_HEADERS = {"set-cookie", "authorization", "x-amz-cf-id", "x-amz-cf-pop", "via", "x-cache"}


class BudgetExceeded(RuntimeError):
    pass


# ------------------------------------------------------------------ env

def load_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


# ------------------------------------------------------------------ sanitiser

class Sanitiser:
    """Consistent placeholders for PII across every fixture of one run."""

    NAME_KEYS = {"name", "customer_name", "full_name", "contact_name"}
    PHONE_KEYS = {"phone", "mobile", "alt_phone", "phone_number", "customer_phone"}
    LINE_KEYS = {"line1": "LINE1", "line2": "LINE2", "landmark": "LANDMARK", "address_line1": "LINE1"}
    NON_PERSON_NAME_KEYS = {"brand_name", "item_name", "product_name", "courier_name", "sku_name", "tenant_name", "city_name"}
    PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")

    def __init__(self) -> None:
        self.maps: dict[str, dict[str, str]] = {
            "NAME": {}, "PHONE": {}, "LINE1": {}, "LINE2": {}, "LANDMARK": {}, "ADDRESS": {}, "PIN": {}, "EMAIL": {},
        }
        self.phone_hashes: dict[str, str] = {}

    def _ph(self, kind: str, value: str) -> str:
        m = self.maps[kind]
        if value not in m:
            n = len(m) + 1
            m[value] = f"98XXXXXX{n:02d}" if kind == "PHONE" else f"{kind}_{n}"
        return m[value]

    def phone_digest(self, phone: str) -> str:
        digits = re.sub(r"\D", "", phone)[-10:]
        return hashlib.sha256(digits.encode()).hexdigest()

    def walk(self, obj: Any, ctx: tuple[str, ...] = (), keep_pincodes: bool = False) -> Any:
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                lk = str(k).lower()
                in_customer = any(c in ("customer", "consignee", "contact", "recipient") for c in ctx)
                if isinstance(v, str) and v:
                    if lk in self.PHONE_KEYS:
                        out[k] = self._ph("PHONE", v)
                        continue
                    if lk in ("address", "full_address", "address_text") :
                        out[k] = self._ph("ADDRESS", v)
                        continue
                    if lk in ("email", "customer_email"):
                        out[k] = self._ph("EMAIL", v)
                        continue
                    if (lk == "name" and in_customer) or (
                        lk.endswith("_name") and lk not in self.NON_PERSON_NAME_KEYS
                    ):
                        out[k] = self._ph("NAME", v)
                        continue
                    if lk in self.LINE_KEYS:
                        out[k] = self._ph(self.LINE_KEYS[lk], v)
                        continue
                    if lk == "pincode" and not keep_pincodes:
                        out[k] = self._ph("PIN", v)
                        continue
                if isinstance(v, (int,)) and lk == "pincode" and not keep_pincodes:
                    out[k] = self._ph("PIN", str(v))
                    continue
                out[k] = self.walk(v, ctx + (lk,), keep_pincodes)
            return out
        if isinstance(obj, list):
            return [self.walk(x, ctx, keep_pincodes) for x in obj]
        return obj

    def scrub_strings(self, obj: Any, keep_pincodes: bool = False) -> Any:
        """Second pass: replace any known PII value that leaked into free text."""
        if isinstance(obj, dict):
            return {k: self.scrub_strings(v, keep_pincodes) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.scrub_strings(x, keep_pincodes) for x in obj]
        if isinstance(obj, str):
            return self.scrub_text(obj, keep_pincodes)
        return obj

    def scrub_text(self, s: str, keep_pincodes: bool = False) -> str:
        for kind in ("NAME", "LINE1", "LINE2", "LANDMARK", "ADDRESS", "EMAIL"):
            for real, ph in sorted(self.maps[kind].items(), key=lambda kv: -len(kv[0])):
                if real and real in s and not re.fullmatch(r"[A-Z0-9_]+", real):
                    s = s.replace(real, ph)
        if not keep_pincodes:
            for real, ph in self.maps["PIN"].items():
                s = re.sub(rf"(?<![0-9A-Za-z]){re.escape(real)}(?![0-9A-Za-z])", ph, s)
        s = self.PHONE_RE.sub(lambda m: self._ph("PHONE", re.sub(r"\D", "", m.group(0))[-10:]), s)
        return s

    def clean(self, obj: Any, keep_pincodes: bool = False) -> Any:
        return self.scrub_strings(self.walk(obj, keep_pincodes=keep_pincodes), keep_pincodes)


# ------------------------------------------------------------------ probe client

class Probe:
    def __init__(self, base_url: str, key: str, sanitiser: Sanitiser) -> None:
        import httpx  # imported lazily: the no --live path must not touch the network stack

        self.httpx = httpx
        self.base = base_url.rstrip("/")
        self._key = key
        self.san = sanitiser
        self.ledger = json.loads(LEDGER.read_text(encoding="utf-8")) if LEDGER.exists() else {"requests": []}
        self.n = len(self.ledger["requests"])
        self.last_ts = 0.0
        self.client = httpx.Client(timeout=TIMEOUT_S, follow_redirects=False)

    @property
    def remaining(self) -> int:
        return MAX_REQUESTS - self.n

    def _pace(self) -> None:
        wait = self.last_ts + PACE_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def request(
        self,
        what: str,
        method: str,
        template: str,
        path: str,
        *,
        params: dict | None = None,
        body: dict | None = None,
        auth: bool = True,
        idem_key: str | None = None,
        keep_pincodes: bool = False,
        raw_text_to: Path | None = None,
        handle_429: bool = True,
    ) -> tuple[int, Any, dict]:
        while True:
            if self.n + 1 > MAX_REQUESTS:
                raise BudgetExceeded(f"aborting before request {self.n + 1} (cap {MAX_REQUESTS})")
            self._pace()
            self.n += 1
            num = self.n
            headers = {"Accept": "application/json, text/plain"}
            if auth:
                headers["Authorization"] = f"Bearer {self._key}"
            if idem_key:
                headers["Idempotency-Key"] = idem_key
            t0 = time.monotonic()
            status: int | None = None
            resp_headers: dict[str, str] = {}
            text = ""
            error = None
            try:
                r = self.client.request(method, self.base + path, params=params, json=body, headers=headers)
                status = r.status_code
                resp_headers = {
                    k.lower(): v
                    for k, v in r.headers.items()
                    if k.lower() not in DROP_HEADERS and k.lower().startswith(KEEP_HEADER_PREFIXES)
                }
                text = r.text
            except self.httpx.HTTPError as exc:  # timeout / connection: still counted
                error = type(exc).__name__
            self.last_ts = time.monotonic()
            elapsed_ms = int((self.last_ts - t0) * 1000)
            print(f"#{num:02d} {method} {template} -> {status if status is not None else error}", flush=True)

            try:
                parsed: Any = json.loads(text) if text else None
            except ValueError:
                parsed = None

            fname = f"{num:02d}_{what}.json"
            sane_params = self.san.clean(params or {}, keep_pincodes) if params else None
            wrapper = {
                "request": {
                    "method": method,
                    "path_template": template,
                    "path": self.san.scrub_text(path, keep_pincodes),
                    "params": sane_params,
                    "auth": "Bearer <redacted>" if auth else None,
                    "idempotency_key": idem_key,
                    "body": self.san.clean(body, keep_pincodes) if body is not None else None,
                },
                "status": status,
                "error": error,
                "elapsed_ms": elapsed_ms,
                "headers": resp_headers,
            }
            if raw_text_to is not None:
                raw_text_to.write_text(text, encoding="utf-8")
                wrapper["body_saved_to"] = raw_text_to.name
                wrapper["body"] = None
            elif parsed is not None:
                wrapper["body"] = self.san.clean(parsed, keep_pincodes)
            else:
                wrapper["body_text"] = self.san.scrub_text(text[:2000], keep_pincodes)
            (FIXTURES / fname).write_text(json.dumps(wrapper, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            self.ledger["requests"].append(
                {"n": num, "method": method, "path_template": template, "status": status, "error": error, "fixture": fname}
            )
            LEDGER.write_text(json.dumps(self.ledger, indent=2) + "\n", encoding="utf-8")

            if status == 429 and handle_429:
                ra = resp_headers.get("retry-after", "")
                try:
                    delay = min(float(ra), MAX_RETRY_AFTER_S)
                except ValueError:
                    delay = 30.0
                time.sleep(delay)
                what = what + "_after429"
                continue
            return status or 0, parsed, resp_headers

    def close(self) -> None:
        self.client.close()


# ------------------------------------------------------------------ helpers

def ist_today() -> datetime:
    return datetime.now(IST)


def reattempt_dates() -> tuple[str, str]:
    """Two distinct valid dates in today+1..today+3 IST, skipping Sundays."""
    today = ist_today().date()
    valid = [today + timedelta(days=d) for d in (1, 2, 3) if (today + timedelta(days=d)).weekday() != 6]
    return valid[0].isoformat(), valid[1].isoformat()


def phase_docs(p: Probe) -> None:
    p.request("docs", "GET", "/", "/", auth=False, raw_text_to=FIXTURES / "docs.txt")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="actually call the TMS sandbox (required)")
    ap.add_argument("--phase", choices=["docs", "main"], default="main")
    args = ap.parse_args(argv)
    if not args.live:
        print("refusing to run without --live (no network calls made)", file=sys.stderr)
        return 2

    env = load_env(ENV_FILE)
    key = env.get("TMS_API_KEY", "")
    base = env.get("TMS_BASE_URL", "")
    if not key or not base:
        print("TMS_API_KEY / TMS_BASE_URL missing in backend/.env", file=sys.stderr)
        return 2
    FIXTURES.mkdir(parents=True, exist_ok=True)

    san = Sanitiser()
    p = Probe(base, key, san)
    rc = 0
    try:
        if args.phase == "docs":
            phase_docs(p)
        else:
            phase_main(p, san)
    except BudgetExceeded as exc:
        print(f"ABORT: {exc}", flush=True)
        rc = 3
    finally:
        p.close()
        print(f"TOTAL REQUESTS: {p.n}", flush=True)
    return rc


# ------------------------------------------------------------------ main phase

SERVICEABLE_PIN = "400013"  # Mumbai; appears in data/ndr_events.jsonl
UNSERVICEABLE_PINS = ["744101", "999999"]  # Andaman first; a structurally odd one only if needed
PER_PAGE = 50


def find_key(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        if key in obj and not isinstance(obj[key], (dict, list)):
            return obj[key]
        for v in obj.values():
            hit = find_key(v, key)
            if hit is not None:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = find_key(v, key)
            if hit is not None:
                return hit
    return None


def find_phone(obj: Any) -> str | None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in Sanitiser.PHONE_KEYS and isinstance(v, str) and v:
                return v
            hit = find_phone(v)
            if hit:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = find_phone(v)
            if hit:
                return hit
    return None


def phase_main(p: Probe, san: Sanitiser) -> None:
    s: dict[str, Any] = {"ndrs": {}, "notes": []}
    date1, date2 = reattempt_dates()
    s["dates"] = {"today_ist": ist_today().date().isoformat(), "reattempt_1": date1, "reattempt_2": date2}

    def spare(mandatory_after: int) -> bool:
        """True if one more non-mandatory request still leaves room for the mandatory ones."""
        return p.remaining - 1 >= mandatory_after

    def read(what, template, path, *, params=None, auth=True, keep_pincodes=False, retry_5xx_if=None):
        st, body, hdr = p.request(what, "GET", template, path, params=params, auth=auth, keep_pincodes=keep_pincodes)
        if (st == 0 or st >= 500) and retry_5xx_if is not None and retry_5xx_if():
            st, body, hdr = p.request(what + "_retry", "GET", template, path, params=params, auth=auth, keep_pincodes=keep_pincodes)
        return st, body, hdr

    def create(tag, reason, language, name, mandatory_after):
        key = str(uuid.uuid4())
        body = {"reason_code": reason, "language": language, "customer_name": name}
        st, resp, _ = p.request(f"sandbox_create_{tag}_{language}", "POST", "/v1/sandbox/ndr", "/v1/sandbox/ndr", body=body, idem_key=key)
        if (st == 0 or st >= 500) and spare(mandatory_after):
            st, resp, _ = p.request(f"sandbox_create_{tag}_{language}_retry", "POST", "/v1/sandbox/ndr", "/v1/sandbox/ndr", body=body, idem_key=key)
        awb = find_key(resp, "awb") if 200 <= st < 300 else None
        rec = {"reason": reason, "language": language, "status": st, "awb": awb, "ndr_id": find_key(resp, "ndr_id")}
        phone = find_phone(resp)
        rec["phone_digest"] = san.phone_digest(phone) if phone else None
        return rec, st

    def write(tag, action_path, awb, body, key):
        template = "/v1/shipments/{awb}/" + action_path
        return p.request(f"write_{tag}", "POST", template, f"/v1/shipments/{awb}/{action_path}", body=body, idem_key=key)

    def shipment(tag, awb, mandatory_after):
        return read(f"shipment_{tag}", "/v1/shipments/{awb}", f"/v1/shipments/{awb}", retry_5xx_if=lambda: spare(mandatory_after))

    # Mandatory requests still to come after each point are counted by hand below
    # (M = remaining mandatory requests after the current one). Total mandatory in
    # this phase: 25.

    # 2. unauthenticated -> error body
    read("error_unauthenticated", "/v1/ndr", "/v1/ndr", params={"status": "open", "page": 1, "per_page": 1}, auth=False)

    # 3. open feed page 1
    st, page1, _ = read("ndr_open_page1", "/v1/ndr", "/v1/ndr", params={"status": "open", "page": 1, "per_page": PER_PAGE},
                        retry_5xx_if=lambda: spare(23))
    page1_items = (page1 or {}).get("data") or []
    total0 = (page1 or {}).get("total")
    seeded_phone_digests = {san.phone_digest(find_phone(it) or "") for it in page1_items if find_phone(it)}

    # 4-7. creates (one per write target). hinglish first, to learn whether it is accepted.
    rec1, st1 = create("ndr1", "CUSTOMER_NOT_REACHABLE", "hinglish", "Probe One", 21)
    s["ndrs"]["ndr1_hinglish_attempt"] = dict(rec1)
    if not rec1["awb"] and spare(21):
        rec1, _ = create("ndr1", "CUSTOMER_NOT_REACHABLE", "en", "Probe One", 21)
    s["ndrs"]["ndr1"] = rec1
    rec2, _ = create("ndr2", "ADDRESS_ISSUE", "hi", "Probe Two", 20)
    s["ndrs"]["ndr2"] = rec2
    rec3, _ = create("ndr3", "COD_NOT_READY", "ta", "Probe Three", 19)
    s["ndrs"]["ndr3"] = rec3
    rec4, _ = create("ndr4", "CUSTOMER_REFUSED", "en", "Probe Four", 18)
    s["ndrs"]["ndr4"] = rec4
    a1, a2, a3, a4 = rec1["awb"], rec2["awb"], rec3["awb"], rec4["awb"]

    # 8-9. ?awb= with and without status=open
    if a1:
        read("ndr_by_awb_open_before", "/v1/ndr?awb={awb}&status=open", "/v1/ndr", params={"awb": a1, "status": "open"})
        read("ndr_by_awb_nostatus_before", "/v1/ndr?awb={awb}", "/v1/ndr", params={"awb": a1})

    # optional: where do fresh NDRs appear in the open feed?
    fresh = {r["awb"] for r in (rec1, rec2, rec3, rec4) if r.get("awb")}
    if fresh and isinstance(total0, int) and spare(16):
        ids = [it.get("ndr_id", "") for it in page1_items]
        ascending = len(ids) >= 2 and ids[0] <= ids[-1]
        total_after = total0 + len(fresh)
        target = max(1, -(-total_after // PER_PAGE)) if ascending else 1
        st, pg, _ = read(f"ndr_open_page{target}_after_create", "/v1/ndr", "/v1/ndr",
                         params={"status": "open", "page": target, "per_page": PER_PAGE})
        items = (pg or {}).get("data") or []
        awbs = [it.get("awb") for it in items]
        s["feed_order"] = {
            "page1_ndr_id_ascending": ascending,
            "page1_first_ndr_id": ids[0] if ids else None,
            "page1_last_ndr_id": ids[-1] if ids else None,
            "total_before_creates": total0,
            "page_read_after_creates": target,
            "total_reported_after_creates": (pg or {}).get("total"),
            "next_page_after_creates": (pg or {}).get("next_page"),
            "fresh_awb_positions_on_that_page": {a: (awbs.index(a) if a in awbs else None) for a in sorted(fresh)},
            "items_on_that_page": len(items),
        }

    # shipment before any write (NDR1)
    if a1:
        shipment("ndr1_before_writes", a1, 15)

    # pincodes: one serviceable, one not (second candidate only if the first is serviceable)
    st, pin_ok, _ = read(f"pincode_{SERVICEABLE_PIN}", "/v1/pincodes/{pincode}", f"/v1/pincodes/{SERVICEABLE_PIN}",
                         keep_pincodes=True, retry_5xx_if=lambda: spare(14))
    ok_serviceable = bool((pin_ok or {}).get("serviceable")) if st == 200 else False
    s["pincodes"] = {SERVICEABLE_PIN: {"status": st, "serviceable": (pin_ok or {}).get("serviceable")}}
    for i, pin in enumerate(UNSERVICEABLE_PINS):
        if i > 0 and not spare(13):
            break
        st, pb, _ = read(f"pincode_{pin}", "/v1/pincodes/{pincode}", f"/v1/pincodes/{pin}", keep_pincodes=True)
        s["pincodes"][pin] = {"status": st, "serviceable": (pb or {}).get("serviceable") if isinstance(pb, dict) else None}
        if st != 200 or (isinstance(pb, dict) and pb.get("serviceable") is False):
            break

    # NDR1: reattempt, replay (same key + same body), shipment, second different reattempt, shipment, open check
    if a1:
        k1 = str(uuid.uuid4())
        body1 = {"date": date1, "slot": "morning", "note": "B-02 probe"}
        st, _, _ = write("ndr1_reattempt", "reattempt", a1, body1, k1)
        s["reattempt_1"] = {"status": st, "date": date1, "slot": "morning", "idempotency_key": k1}
        st, _, _ = write("ndr1_reattempt_replay_same_key_same_body", "reattempt", a1, body1, k1)
        s["reattempt_replay"] = {"status": st, "idempotency_key": k1}
        shipment("ndr1_after_reattempt", a1, 11)
        k2 = str(uuid.uuid4())
        body2 = {"date": date2, "slot": "afternoon", "note": "B-02 probe second"}
        st, _, _ = write("ndr1_second_different_reattempt", "reattempt", a1, body2, k2)
        s["reattempt_2"] = {"status": st, "date": date2, "slot": "afternoon", "idempotency_key": k2}
        shipment("ndr1_after_second_reattempt", a1, 9)
        read("ndr_by_awb_open_after_reattempt", "/v1/ndr?awb={awb}&status=open", "/v1/ndr", params={"awb": a1, "status": "open"})

    # NDR2: address (serviceable pincode only)
    if a2 and ok_serviceable:
        body = {"line1": "Flat 1, Probe House, Test Road", "landmark": "Near Probe Park", "city": "Mumbai", "pincode": SERVICEABLE_PIN}
        write("ndr2_address", "address", a2, body, str(uuid.uuid4()))
        shipment("ndr2_after_address", a2, 6)
    elif a2:
        s["notes"].append("address write skipped: serviceable pincode lookup did not return serviceable=true")

    # NDR3: payment-mode prepaid
    if a3:
        write("ndr3_payment_mode", "payment-mode", a3, {"mode": "prepaid"}, str(uuid.uuid4()))
        shipment("ndr3_after_payment_mode", a3, 4)

    # NDR4: rto
    if a4:
        write("ndr4_rto", "rto", a4, {"reason": "Customer refused delivery (B-02 probe)"}, str(uuid.uuid4()))
        shipment("ndr4_after_rto", a4, 2)

    # optional reads, only if they leave room for the opt-out pair
    if a4 and spare(2):
        read("ndr_by_awb_open_after_rto", "/v1/ndr?awb={awb}&status=open", "/v1/ndr", params={"awb": a4, "status": "open"})
    if spare(2):
        read("error_shipment_not_found", "/v1/shipments/{awb}", "/v1/shipments/DLVPROBE0000000")
    if spare(2):
        read("error_bad_status_filter", "/v1/ndr", "/v1/ndr", params={"status": "bogus", "page": 1, "per_page": 1})

    # LAST: opt-out on NDR3 (after its payment-mode write), then its shipment
    if a3:
        write("ndr3_opt_out", "opt-out", a3, {}, str(uuid.uuid4()))
        shipment("ndr3_after_opt_out", a3, 0)

    # phone reuse (hash comparison only; never the phone)
    digests = {k: v.get("phone_digest") for k, v in s["ndrs"].items() if k != "ndr1_hinglish_attempt"}
    vals = [d for d in digests.values() if d]
    s["phone_reuse"] = {
        "probe_ndrs_with_phone": len(vals),
        "distinct_phones_among_probe_ndrs": len(set(vals)),
        "all_same": len(vals) > 1 and len(set(vals)) == 1,
        "any_probe_phone_in_seeded_page1": any(d in seeded_phone_digests for d in vals),
    }
    for v in s["ndrs"].values():
        v.pop("phone_digest", None)
    (FIXTURES / "_probe_summary.json").write_text(json.dumps(s, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
