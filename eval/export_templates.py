"""Export the Hindi and Tamil reply templates to a review sheet (C-14, D8).

    PYTHONIOENCODING=utf-8 python eval/export_templates.py            # writes eval/template_review.md
    PYTHONIOENCODING=utf-8 python eval/export_templates.py --force    # discard reviewer cells

Read-only on ``backend/app/agent/templates.py``. One row per template key in a Hindi section and a
Tamil section, grouped by situation. Placeholders stay visible, each followed by a filled example
(``{when} [= Wed 23 Dec, morning]``) produced by the same code the agent uses (``slots.format_date``,
``format_date_slot``). Re-runnable: when the sheet already exists, the reviewer cells ("Reviewer
correction", "Back-translation (paste here)") are carried over by key; a note whose template text
has changed since is prefixed with CHANGED_MARK. Keys with no description here (added later) are
exported under "Other" and marked "not reviewed". No network, no app settings, no database.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import string
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from app.agent import templates as T  # noqa: E402
from app.agent.templates import _values  # noqa: E402  (the agent's own field formatting)

OUT_FILE = ROOT / "eval" / "template_review.md"
CHANGED_MARK = "[TEXT CHANGED SINCE THIS NOTE]"

# Fixed sample: "today" is Tue 22 Dec 2026, so the re-attempt window is Tue 22 to Fri 25 Dec.
SAMPLE_FIRST = date(2026, 12, 22)
SAMPLE_LAST = date(2026, 12, 25)
SAMPLE_DATE = date(2026, 12, 23)
SAMPLE_SLOT = "morning"
SAMPLE_FIELDS = {
    "brand": "Mamaearth",
    "first_date": SAMPLE_FIRST,
    "last_date": SAMPLE_LAST,
    "date": SAMPLE_DATE,
    "slot": SAMPLE_SLOT,
    "options": [(date(2026, 12, 23), "morning"), (date(2026, 12, 23), "evening"),
                (date(2026, 12, 24), "afternoon")],
    "line1": "Flat 302, Shanti Apartments, MG Road",
    "landmark": "Hanuman Mandir",
    "city": "Pune",
    "pincode": "411001",
    "amount": "1299",
    "ops_contact": "Dellivery support",  # config default (Settings.ops_contact)
}
SAMPLE_OVERRIDES = {"pincode_invalid": {"pincode": "41102"}}  # the 5-digit pincodes in the gold data

GROUPS = [
    ("Greeting", "First message and replies to \"who is this?\""),
    ("Slot", "Re-attempt: asking for and confirming a day and time"),
    ("Address", "Corrected address and pincode"),
    ("Prepaid", "Switch from cash on delivery to online payment"),
    ("Return", "Return to the seller (RTO), including \"I did not order this\""),
    ("STOP", "Opt-out and the single reminder"),
    ("Abuse", "Ending an abusive chat (nothing is changed)"),
    ("Errors", "The change could not be saved or confirmed"),
    ("Handoff", "Passing to the delivery team, steering and closing"),
    ("Other", "New templates added after this sheet was designed: not reviewed"),
]

# key -> (group, when it is used)
_ROWS: dict[str, tuple[str, str]] = {
    "greeting_not_reachable": ("Greeting", "First message when the courier could not reach the customer."),
    "greeting_address_issue": ("Greeting", "First message when delivery failed because of the address."),
    "greeting_future_delivery": ("Greeting", "First message when the customer asked for delivery later."),
    "greeting_refused": ("Greeting", "First message when the customer refused the parcel at the door."),
    "greeting_cod_not_ready": ("Greeting", "First message when the customer did not have the cash ready."),
    "greeting_other": ("Greeting", "First message for any other failure reason."),
    "opener_not_reachable": ("Greeting", "Customer asks \"who is this?\"; courier could not reach them."),
    "opener_future_delivery": ("Greeting", "Customer asks \"who is this?\"; they had asked for later delivery."),
    "opener_other": ("Greeting", "Customer asks \"who is this?\"; any other failure reason."),
    "opener_refused": ("Greeting", "Customer asks \"who is this?\"; they had refused the parcel."),
    "opener_cod_not_ready": ("Greeting", "Customer asks \"who is this?\"; cash was not ready."),
    "opener_address_issue": ("Greeting", "Customer asks \"who is this?\"; the address was the problem."),
    "ask_slot_options": ("Slot", "Customer said just \"yes\" to an open day question: list concrete choices."),
    "ask_slot": ("Slot", "Ask for a delivery day and time."),
    "ask_slot_time": ("Slot", "Customer gave a day but no time: ask morning, afternoon or evening."),
    "ask_slot_day": ("Slot", "Customer gave a time but no day: ask which day."),
    "clarify_slot": ("Slot", "Customer mentioned two or more days or times: ask which one."),
    "confirm_reattempt": ("Slot", "Read back the day and time before booking (customer replies \"yes, correct\")."),
    "confirm_alt_sunday": ("Slot", "Customer asked for Sunday: offer the nearest working day and ask to confirm."),
    "confirm_alt_too_far": ("Slot", "Customer asked for a day beyond the 3-day window: offer the nearest day."),
    "confirm_alt_slot_passed": ("Slot", "The asked-for time today has already passed: offer the next slot."),
    "success_reattempt": ("Slot", "The re-delivery is booked in the system (only after it is confirmed)."),
    "visit_time_info": ("Slot", "After a booking whose yes also asked what time the delivery partner comes or whether they "
                        "call: the booked day and slot, and that no exact time or call can be promised."),
    "ask_address": ("Address", "Ask for the full corrected address."),
    "ask_pincode": ("Address", "Address given without a pincode: ask for the 6-digit pincode."),
    "pincode_invalid": ("Address", "Customer sent a pincode that is not 6 digits: ask again."),
    "pincode_unserviceable": ("Address", "We do not deliver to that pincode: ask to check it, or offer a return."),
    "ask_address_line": ("Address", "Pincode given but no house/flat number or street: ask for them."),
    "ask_city": ("Address", "The new pincode is in another region and we do not know its city: ask which city."),
    "address_slot_note": ("Address", "Sent after the address is updated, when the customer also asked for a "
                                     "delivery time: it was not booked, the delivery team will arrange the day."),
    "confirm_address": ("Address", "Read back the new address before saving it."),
    "declined_address": ("Address", "Customer said \"no\" to the address read-back: ask for it again."),
    "success_address": ("Address", "The new address is saved in the system."),
    "confirm_prepaid": ("Prepaid", "Read back the switch to online payment, with the order amount, before doing it."),
    "confirm_prepaid_no_amount": ("Prepaid", "Same read-back when the order has no amount on record."),
    "declined_prepaid": ("Prepaid", "Customer said \"no\" to online payment: stays cash; ask for a day."),
    "success_prepaid": ("Prepaid", "Switched to online payment and the payment link was sent."),
    "success_prepaid_mode": ("Prepaid", "Switched to online payment, but we cannot see that the link was sent."),
    "confirm_rto": ("Return", "Read back the return to the seller before doing it."),
    "declined_rto": ("Return", "Customer said \"no\" to the return: ask for a delivery day instead."),
    "confirm_not_ordered": ("Return", "Customer says they did not order it: ask once to check with family, "
                                      "then ask yes or no: should we return it to the seller?"),
    "success_rto": ("Return", "The return is recorded in the system."),
    "opt_out_ack": ("STOP", "Customer sent STOP: the last message we ever send them."),
    "reminder": ("STOP", "The single reminder when the customer has not replied (names the delivery window's dates)."),
    "abuse_close": ("Abuse", "Customer is abusive: end the chat politely, give the support contact."),
    "pincode_check_failed": ("Errors", "We could not check the pincode (system error): address not changed."),
    "write_failed": ("Errors", "The system rejected the change: the delivery team will follow up."),
    "write_unconfirmed": ("Errors", "The change was sent but not confirmed in time: the team will check."),
    "write_not_sent": ("Errors", "The change never reached the system: nothing changed, team will follow up."),
    "confirm_retry_reattempt": ("Errors", "The booking never reached the system: offer once to try again."),
    "confirm_retry_address": ("Errors", "The address change never reached the system: offer once to retry."),
    "confirm_retry_prepaid": ("Errors", "The payment switch never reached the system: offer once to retry."),
    "confirm_retry_rto": ("Errors", "The return never reached the system: offer once to retry."),
    "slot_change_handoff": ("Handoff", "A delivery is already booked and the customer wants another slot."),
    "handoff": ("Handoff", "Passing the conversation to the delivery team."),
    "no_promise": ("Handoff", "Customer asks for a discount or refund: say no, offer delivery or return."),
    "redirect": ("Handoff", "Customer asks about something unrelated: bring them back to the delivery."),
    "clarify": ("Handoff", "We did not understand the message: list what we can do."),
    "clarify_no_prepaid": ("Handoff", "Same as `clarify`, for a brand that does not take online payment."),
    "declined": ("Handoff", "Customer said \"no\" to a read-back: nothing changed, ask for the right details."),
    "thanks": ("Handoff", "Customer says thanks or goodbye after the outcome."),
}
DESCRIPTIONS = {k: v[1] for k, v in _ROWS.items()}
GROUP_OF = {k: v[0] for k, v in _ROWS.items()}
NOT_REVIEWED = "NEW, not reviewed: no description yet."

LANG_SECTIONS = [
    ("hi", "Hindi", ["Key", "When it is used", "English", "Hindi (hi)", "Reviewer correction"]),
    ("ta", "Tamil", ["Key", "When it is used", "English", "Tamil (ta)", "Reviewer correction",
                     "Back-translation (paste here)"]),
]


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _split_row(line: str) -> list[str]:
    body = line.strip()[1:-1]
    cells, cur, i = [], [], 0
    while i < len(body):
        if body[i] == "\\" and i + 1 < len(body) and body[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if body[i] == "|":
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(body[i])
        i += 1
    cells.append("".join(cur).strip())
    return cells


def parse_rows(sheet: str) -> list[tuple[str, list[str]]]:
    """(lang, cells) for every template row; the key cell is returned without backticks."""
    rows, lang = [], None
    names = {name: code for code, name, _ in LANG_SECTIONS}
    for line in sheet.splitlines():
        if line.startswith("## "):
            lang = names.get(line[3:].split()[0]) if line[3:].split() else None
        elif lang and line.startswith("| `"):
            cells = _split_row(line)
            cells[0] = cells[0].strip("`")
            rows.append((lang, cells))
    return rows


def _fields(key: str) -> dict:
    return {**SAMPLE_FIELDS, **SAMPLE_OVERRIDES.get(key, {})}


def annotate(key: str, lang: str) -> str:
    """Template text with each placeholder followed by its example: ``{date} [= Wed 23 Dec]``."""
    template = T.TEMPLATES[key][lang]
    try:
        values = _values(lang, _fields(key))
        T.render(key, lang, **_fields(key))  # the sample must render and pass the promise guard
    except Exception as exc:  # noqa: BLE001  a new field or a guard hit: show it, do not crash
        print(f"warning: {key}/{lang}: {exc}", file=sys.stderr)
        values = {}
    out = []
    for literal, name, spec, conv in string.Formatter().parse(template):
        out.append(literal)
        if name is not None:
            example = values.get(name)
            out.append("{" + name + "} [= " + (example if example else "? no sample value") + "]")
    return "".join(out)


def fingerprint() -> str:
    blob = json.dumps({k: {l: v[l] for l in ("en", "hi", "ta")} for k, v in T.TEMPLATES.items()},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def _header(n_keys: int) -> str:
    return f"""# Hindi and Tamil reply templates: review sheet (C-14)

Generated by `eval/export_templates.py` from `backend/app/agent/templates.py`. {n_keys} templates,
template set fingerprint `{fingerprint()}`. Do not edit the text columns by hand; regenerate instead.

## How to review

Each row is one message the agent can send. The English column is the reference meaning. The text
columns show the real template: placeholders such as `{{when}}` or `{{amount}}` stay visible, and each one
is followed by an example of what the customer actually sees, e.g. `{{when}} [= Wed 23 Dec, morning]`.
Sample values: today is Tue 22 Dec 2026, the delivery window is Tue 22 to Fri 25 Dec (never Sunday),
brand Mamaearth, amount 1299, pincode 411001. Do not translate the placeholder names inside `{{ }}`.

Check each row for:

1. **Meaning**: says the same thing as the English. Dates, times, amounts and pincodes must stay exact.
2. **Natural tone**: reads like a polite delivery company message, not a word-for-word translation.
3. **Politeness / register**: Hindi uses आप forms (बताइए, भेजें); Tamil uses the respectful form
   (சொல்லுங்கள், அனுப்புங்கள்). Nothing rude, slangy or overly formal.
4. **No promises**: nothing may promise or hint at a refund, discount, cashback, free delivery, a
   gift or compensation. `no_promise` must clearly say we cannot offer them.
5. **Read-backs end in a yes/no question** ("सही है?" / "சரியா?") that a bare "yes, correct" answers.
   No other row may ask a yes/no question.

### How to mark corrections

- **Hindi section:** if a row is fine, leave "Reviewer correction" empty (or write `ok`). Otherwise
  write the corrected Hindi there, or a short note on what is wrong.
- **Tamil section:** paste the Tamil text (without the `[= ...]` examples if you prefer) into Google
  Translate, Tamil to English, and paste the English result into "Back-translation (paste here)". If
  the meaning differs from the English column, write what is wrong in "Reviewer correction".
- Keep each cell on one line. If you need a `|` character, write `\\|`.
- Rows marked "NEW, not reviewed" were added after this sheet was designed.

### Regenerate

`PYTHONIOENCODING=utf-8 .venv/Scripts/python eval/export_templates.py` (from the repo root). Your
"Reviewer correction" and "Back-translation" cells are kept by key; a note on a row whose text has
changed since is prefixed with `{CHANGED_MARK}`. `--force` discards all reviewer cells.
"""


def _previous_cells(previous: str | None) -> dict[tuple[str, str], tuple[str, list[str]]]:
    """(lang, key) -> (old text cell, reviewer cells) from an earlier sheet."""
    if not previous:
        return {}
    width = {code: len(cols) for code, _, cols in LANG_SECTIONS}
    out = {}
    for lang, cells in parse_rows(previous):
        if len(cells) == width[lang]:
            out[(lang, cells[0])] = (cells[3], cells[4:])
    return out


def build_sheet(previous: str | None = None) -> str:
    old = _previous_cells(previous)
    keys = list(T.TEMPLATES)
    parts = [_header(len(keys))]
    for code, name, cols in LANG_SECTIONS:
        parts.append(f"## {name}\n")
        for group, blurb in GROUPS:
            members = [k for k in keys if GROUP_OF.get(k, "Other") == group]
            if not members:
                continue
            parts.append(f"### {group}: {blurb}\n")
            parts.append("| " + " | ".join(cols) + " |")
            parts.append("|" + "|".join("---" for _ in cols) + "|")
            for key in members:
                text = _cell(annotate(key, code))
                reviewer = [""] * (len(cols) - 4)
                if (code, key) in old:
                    old_text, old_cells = old[(code, key)]
                    reviewer = (old_cells + reviewer)[: len(reviewer)]
                    if old_text != text:
                        reviewer = [c if not c or c.startswith(CHANGED_MARK) else f"{CHANGED_MARK} {c}"
                                    for c in reviewer]
                row = [f"`{key}`", _cell(DESCRIPTIONS.get(key, NOT_REVIEWED)),
                       _cell(annotate(key, "en")), text] + [_cell(c) for c in reviewer]
                parts.append("| " + " | ".join(row) + " |")
            parts.append("")
    return "\n".join(parts).rstrip("\n") + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Export hi/ta templates to a review sheet.")
    p.add_argument("--out", default=str(OUT_FILE))
    p.add_argument("--force", action="store_true", help="do not carry over reviewer cells")
    args = p.parse_args(argv)
    out = Path(args.out)
    previous = out.read_text(encoding="utf-8") if out.exists() and not args.force else None
    sheet = build_sheet(previous)
    out.write_text(sheet, encoding="utf-8", newline="\n")
    rows = parse_rows(sheet)
    print(f"wrote {out}")
    for code, _, _ in LANG_SECTIONS:
        print(f"{code} rows: {sum(1 for lang, _ in rows if lang == code)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
