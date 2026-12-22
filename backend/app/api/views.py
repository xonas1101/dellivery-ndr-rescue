"""Masking and formatting for console responses (CONTRACTS C6.1). One place, so every route,
the SSE stream and the polling fallback mask the same way.

Never returned by anything built here: `tms_api_key`, credentials, a full phone number, a
full address line or landmark, a full pincode, `context_json`, raw `response_json`.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Iterable, Mapping

from app.models import Shipment, ensure_utc
from app.safety.pii import mask_pii

PHONE_MASK = "\u2022" * 6  # "••••••"
ELLIPSIS = "\u2026"

# Event detail keys whose string values are codes, ids, dates or labels, never free text: left
# as they are (C6.6). Every other string inside a detail is free text and goes through mask_pii.
SAFE_DETAIL_KEYS = frozenset({
    "action", "by", "call", "category", "channel", "code", "conversation_id", "date", "error_id",
    "existing_status", "from_state", "idempotency_key", "intent", "kind", "landed", "language",
    "ndr_id", "reason", "reason_code", "reasons", "result", "slot", "source", "status", "to_state",
    "tms_status", "type", "verified_from", "via", "skipped",
})
# Free-text keys written by our own code (outbox errors), never customer text: short numbers in
# them are HTTP statuses or counts, so they are put back after masking.
_SYSTEM_TEXT_KEYS = frozenset({"error", "last_error"})
_SHORT_NUM = re.compile(r"^\d{1,4}$")


def iso(dt: datetime | None) -> str | None:
    """ISO 8601 UTC with `Z` (C6.1)."""
    if dt is None:
        return None
    return ensure_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + ELLIPSIS


def mask_phone(phone: str | None) -> str | None:
    digits = re.sub(r"\D", "", phone or "")
    return PHONE_MASK + digits[-4:] if digits else None


def mask_pincode(pincode: str | None) -> str | None:
    digits = re.sub(r"\D", "", str(pincode or ""))
    return digits[:3] + "***" if digits else None


def mask_initials(name: str | None) -> str | None:
    parts = [p for p in re.split(r"\s+", (name or "").strip()) if p]
    return " ".join(p[0].upper() + "." for p in parts[:3]) or None


def known_pii(shipment: Shipment | None) -> dict:
    if shipment is None:
        return {}
    return {"name": shipment.customer_name, "phone": shipment.customer_phone,
            "line1": shipment.address_line1, "pincode": shipment.address_pincode}


def number(value: float | int | None):
    """An amount as an int when it is whole (1499.0 -> 1499)."""
    if value is None:
        return None
    f = float(value)
    return int(f) if f.is_integer() else round(f, 2)


def parse_json(raw: str | None, default):
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


# R-05 L2: words that start an address in a customer's message (en / hinglish / hi / ta). From the
# start of the clause holding the first one, the rest of a customer message is masked: building
# names, localities and landmarks the customer typed but never confirmed are not known PII.
_ADDRESS_CUE = re.compile(
    r"(?<![^\W_])(?:address|addr|pin\s?code|pin|landmark|near|opp|opposite|behind|beside|nagar|colony|sector"
    r"|apartments?|apts?|society|soc|residency|enclave|building|bldg|tower|block|wing|floor|flat|house"
    r"|h\.?\s?no|door\s+no|plot|lane|gali|street|st|road|rd|marg|cross|layout|extension|phase"
    r"|mohalla|chowk|ke\s+paas|ke\s+pass|ke\s+samne|ke\s+saamne|ke\s+peeche)(?![^\W_])"
    r"|पता|पिनकोड|पिन\s*कोड|के\s*पास|के\s*सामने|के\s*पीछे|नगर|कॉलोनी|मकान|गली|सेक्टर|लैंडमार्क|फ्लैट"
    r"|முகவரி|பின்கோடு|அருகில்|எதிரில்|பின்புறம்|தெரு|நகர்|வீட்டு\s*எண்|வீடு\s*எண்|லேண்ட்மார்க்",
    re.IGNORECASE,
)
_CLAUSE_BREAK = re.compile(r"[,;:!?\n\u0964]|\.(?=\s|$)")
ADDRESS_TAIL = "[ADDR]"


def mask_address_tail(text: str) -> str:
    """Everything from the clause that holds the first address cue to the end -> `[ADDR]`.
    Placeholders already in the text (`[HOUSE_1]`) are never read as cues."""
    plain = re.sub(r"\[[A-Z]+_\d+\]", lambda m: " " * len(m.group(0)), text)
    m = _ADDRESS_CUE.search(plain)
    if m is None:
        return text
    start = 0
    for b in _CLAUSE_BREAK.finditer(plain, 0, m.start()):
        start = b.end()
    head = text[:start].rstrip()
    return f"{head} {ADDRESS_TAIL}" if head else ADDRESS_TAIL


class Masker:
    """Masks free text for one conversation: the shipment's known PII (C6.1), plus every address
    the conversation has confirmed, written, proposed or is still collecting (`extra_addresses`),
    so a new address echoed in a message is masked too. Customer text is also masked from its
    first address cue on (`customer=True`, R-05 L2)."""

    def __init__(self, shipment: Shipment | None, extra_addresses: Iterable[Mapping] = ()) -> None:
        self.known = known_pii(shipment)
        self.extra = [a for a in extra_addresses
                      if isinstance(a, Mapping) and (a.get("line1") or a.get("landmark"))]

    def text(self, value: str | None, *, system: bool = False, customer: bool = False) -> str:
        out = self._pass(value or "", self.known, system)
        for a in self.extra:
            out = self._pass(out, {"line1": a.get("line1"), "landmark": a.get("landmark"),
                                   "pincode": a.get("pincode")}, system)
        return mask_address_tail(out) if customer else out

    @staticmethod
    def _pass(value: str, known: Mapping, system: bool) -> str:
        res = mask_pii(value, known)
        if not system:
            return res.text
        # Our own error strings: put back short numbers (HTTP statuses, counts).
        return re.sub(r"\[NUM_\d+\]", lambda m: res.tokens[m.group(0)]
                      if _SHORT_NUM.match(res.tokens.get(m.group(0), "")) else m.group(0), res.text)

    def _own(self, value, payload: Mapping) -> str:
        """An address field of a payload: masked with that payload's own address as known PII."""
        own = {**self.known, "line1": payload.get("line1"), "landmark": payload.get("landmark")}
        masked = mask_pii(str(value or ""), own).text
        return self.text(masked)

    def payload(self, payload: Any) -> Any:
        """A write-back payload (C3.4): `line1`/`landmark` masked, `pincode` cut; the rest as is."""
        if not isinstance(payload, dict):
            return payload
        out = dict(payload)
        for k in ("line1", "landmark"):
            if isinstance(out.get(k), str):
                out[k] = self._own(out[k], payload)
        if "pincode" in out and out["pincode"] is not None:
            out["pincode"] = mask_pincode(out["pincode"])
        return out

    def detail(self, value: Any, key: str | None = None) -> Any:
        """An event detail (C6.6): free-text strings masked, payloads masked as payloads, codes,
        ids, dates, slots, counts and the idempotency key left as they are."""
        if key == "payload":
            return self.payload(value)
        if isinstance(value, dict):
            return {k: self.detail(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.detail(v, key) for v in value]
        if isinstance(value, str):
            if key in SAFE_DETAIL_KEYS:
                return value
            return self.text(value, system=key in _SYSTEM_TEXT_KEYS)
        return value


def mask_text(text: str | None, shipment: Shipment | None) -> str:
    """`mask_pii(text, known).text` with the shipment's known PII (C6.1)."""
    return Masker(shipment).text(text)
