# Discovery note: Dellivery NDR Rescue pilot

**Sources:** the client brief (Ritu Malhotra, Head of Last-Mile Ops), the kick-off call (Ritu; Karan, TMS engineer; Fatima, NDR desk lead), 2,000 seeded NDR events and 300 sample conversations.

## 1. Users
| User | Need | What they touch |
|---|---|---|
| **End customer** (COD buyer) | Get the parcel without a phone call, in their own language | WhatsApp-style chat |
| **NDR desk agent** (40 people, Gurugram) | Work only the cases the bot can't close; jump in any time | Ops console: queue, takeover |
| **Fatima, desk lead** | Know what is stuck and why; keep the team out of abusive threads | Filters, hand-off queue |
| **Ritu, ops head** | Lower RTO, a number for finance (₹ per rescue) | Metrics view |
| **Karan, TMS** | A sandbox that isn't broken, no double-booked couriers | Our API client behaviour |
| **Brands** (2,000 D2C) | Lower RTO, no promises made in their name | Per-brand config (tone, allowed actions) |

## 2. Today's process
1. A courier fails a COD delivery, and the TMS emits an NDR with a reason code.
2. NDRs land in a spreadsheet. Desk agents phone customers one by one.
3. They reach only **~35%**, usually after the courier has already marked the shipment for RTO.
4. Outcomes are typed into the TMS by hand. There is no audit trail of what the customer actually said.
5. Result: **31% RTO** on pilot brands, at ₹150–200 two-way freight each, and brands are churning.

**The data in the pack** (2,000 NDRs, all COD):

| Reason | Count | What fixes it |
|---|---|---|
| Customer not reachable | 757 (38%) | A new slot |
| Address issue | 462 (23%) | House number, landmark, pincode |
| Future delivery requested | 270 (14%) | A date within 3 days |
| Refused / not ordered | 266 (13%) | Confirm intent, else RTO |
| COD not ready | 245 (12%) | Prepaid link, or a later slot |

Languages: 34% of events have Hindi as `preferred_language`, 23% English, 13% Tamil, 31% unknown. The samples add Hinglish in Roman script, which is the biggest group in the north.

## 3. Scope (5-day pilot)
**In scope**
- Ingest NDRs by **polling** (source of truth), with the webhook as a fast path. Dedupe on `ndr_id`.
- First message within 30 minutes. Per-reason flows that collect a structured outcome:
  - a slot: today to +3 days, no Sundays, morning, afternoon or evening
  - an address: house number, landmark, and a **pincode checked against the TMS before writing**
  - prepaid: the TMS sends the link
  - an RTO confirmation
- **Confirm back** with an explicit date before any write ("Tue 22 Dec, morning. Correct?").
- English, Hindi (Devanagari), Hinglish (Roman) and Tamil (Tamil script). Replies follow the customer's language.
- **One** reminder, then hand to the desk. STOP opts the customer out via the TMS and is never messaged again.
- Abuse and off-topic: close politely, or steer back. No write-back on abuse.
- Idempotent write-back, a per-shipment timeline, an ops console with takeover, and metrics including ₹ per rescue.

**Not in scope (stated so nobody assumes it)**
- Real WhatsApp Business API onboarding (template approval takes weeks). We use a web chat behind the same channel interface.
- Payment collection itself (the TMS sends the link), refunds, cancellations, address geocoding.
- Courier-side re-routing and changes to the courier app.
- Any discount, refund or free-delivery offer, in any form.
- Voice outreach (a stretch bonus only, for non-responders).

## 4. Success metrics
| Metric | Baseline | 4-week target | How we measure |
|---|---|---|---|
| RTO rate, pilot brands | 31% | **< 24%** | TMS final status per AWB vs. a holdout of brands |
| Re-attempt success | n/a | **> 70%** | Delivered on the scheduled re-attempt ÷ re-attempts we booked |
| Median time to resolve | not measured (outcomes are typed in by hand) | **< 2 h** | First outbound → confirmed write-back |
| Contact within 30 min | ~35% reached | **> 95% contacted** | NDR `attempted_at` → first message |
| Reply rate | n/a | track | Customers who replied ÷ contacted |
| Cost per rescued shipment | n/a | **≤ ₹10** (Ritu's finance line) | LLM + messaging cost ÷ rescued AWBs |
| Write-back integrity | vendor incident last quarter | **0 double bookings** | Duplicate re-attempts per AWB in the TMS |
| Outcome accuracy | n/a | **≥ 90%** on the 300 gold conversations | Eval harness |

"Rescued" means a re-attempt, an address fix or a prepaid switch was written to the TMS. Final delivery is tracked separately as re-attempt success.

## 5. Key design decisions
- **Deterministic first, LLM for the long tail.** Rules handle STOP, language and script, pincodes, dates and slots, abuse and discount keywords. The LLM only parses free text, as JSON, on PII-masked input. Replies come from reviewed templates, so a discount can't be promised by accident. This keeps the cost near ₹0 per rescue, and the bot keeps working if the LLM is rate-limited or down.
- **Confirm, then write.** No TMS write happens until the customer has confirmed a read-back that uses a calendar date.
- **Outbox with deterministic Idempotency-Keys.** On a 5xx or timeout we retry with the same key. When retries run out we read the shipment back before declaring failure. A second, different re-attempt for the same AWB is blocked locally and goes to the desk.

## 6. Risks and mitigations
| Risk | Mitigation |
|---|---|
| A retried write double-books a courier (has happened) | Idempotency-Key on every write, outbox, read-back verification, local one-re-attempt guard |
| TMS 500s, 30 rpm limit, lost responses | Token bucket per key, exponential backoff with jitter, honour Retry-After, verify after a lost response |
| Webhook drops events | Polling is the source of truth; webhook only lowers latency |
| Wrong date ("parso" said on a Saturday → Monday) | Explicit-date read-back; Sundays and >3 days refused with the nearest valid slot offered |
| Customer PII in third-party AI logs (Legal) | Phone, name, pincode and house numbers replaced with tokens before any LLM call; LLM logs stored masked; free-tier LLMs may train on prompts, so production uses a paid no-training tier |
| Promises of refunds or discounts (a brand billed Dellivery last year) | Template replies + an outbound guard that blocks promise phrases in all 4 languages |
| Messaging after STOP | Opt-out check before every send, plus a TMS opt-out call |
| "Not ordered", but a relative ordered it | Ask once; if the customer insists, mark RTO. Don't argue |
| Abuse burning out agents | Bot closes politely and flags it; no write-back |
| Misread language or script | Script detection + Hinglish lexicon; the desk can take over any thread |
| Hosted TMS sandbox not reachable during build | All endpoints sit behind one adapter; a local mock reproduces the described behaviour |

## 7. Week-1 rollout plan (what we'd watch)
- **Daily:** contacted within 30 minutes, reply rate, resolved by reason × language, hand-off rate, opt-out rate, write-back failures, ₹ per rescue.
- **Quality:** the desk reviews 50 random bot-closed conversations a day. Any wrong outcome becomes a new eval case.
- **Guardrails:** alert on any duplicate re-attempt, any outbound text the promise guard blocked, any message sent after STOP.
- **Rollout:** start with 2 brands and 10% of their NDRs, then 50%, then all pilot brands, gated on accuracy ≥ 90% and zero double bookings.
