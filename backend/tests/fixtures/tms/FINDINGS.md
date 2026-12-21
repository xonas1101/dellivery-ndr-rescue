# B-02 live TMS probe: findings (Mon 21 Dec 2026, ~08:40 UTC)

Source: `backend/scripts/tms_probe.py`, 30 requests total (01 docs run; 02–30 main run), paced 2.6 s, no 429 seen.
All requests: `_ledger.json`; computed facts: `_probe_summary.json`. Fixture wrapper:
`{"request":{method,path_template,path,params,auth,idempotency_key,body},"status","error","elapsed_ms","headers","body"}`.
Headers kept: content-type, x-* (minus x-amz-cf-*, x-cache), retry-after, ratelimit*, idempotent*, location.
Placeholders `NAME_n` / `98XXXXXXnn` / `LINE1_n` / `LANDMARK_n` / `PIN_n` are consistent across fixtures; pincode-lookup fixtures 12, 13 keep their pincode.
`PIN_1` = seed NDR #1's pincode = the serviceable 400013 looked up in 12 and sent in the address write.

Probe NDRs (`POST /v1/sandbox/ndr`; no seeded shipment written to):

| NDR | Reason / language | AWB | NDR id | Writes |
|---|---|---|---|---|
| NDR1 | CUSTOMER_NOT_REACHABLE / hinglish | DLVSA3C87753 | NDRS0E88A175 | reattempt, replay, second different reattempt |
| NDR2 | ADDRESS_ISSUE / hi | DLVS3D5FDB46 | NDRS53DFC916 | address |
| NDR3 | COD_NOT_READY / ta | DLVS372E0245 | NDRS6B07E19A | payment-mode, then opt-out (last write) |
| NDR4 | CUSTOMER_REFUSED / en | DLVSF1F28753 | NDRS181E4CDA | rto |

1. **docs.txt vs HANDOFF §5:** identical endpoint list. Extra lines: "Re-attempt dates: today to 3 days ahead (IST), not Sunday"; "The service is flaky; retry 5xx." No contradictions. Silent on replay semantics, error shapes, languages, pincode rules and ordering.

2. **List wrapper** (03, 10, 08): `{"data":[...],"page":1,"per_page":50,"total":2000,"next_page":2}`; `next_page` is an int, null on the last page (10: page 41, total 2004, 4 items, next_page null). Seeded tenant: 2000 open, ndr_id `NDR1B4300001..`, awb `DLV1B43100000..` (tenant-specific prefix, NOT the DLVSAMPLE ids in `data/`), attempted_at rebased to 2026-12-18.
   - `?awb=X` → same wrapper, one item, `"per_page":1,"total":1,"next_page":null`.
   - `?awb=X&status=open` IGNORES status: after writes it still returned the item with `"status":"closed"` (19, 27).
   - Items from `?awb=` carry `"status":"open"|"closed"`; paged-feed items have NO status field.

3. **Item fields vs `normalize_ndr`:** ndr_id, awb, brand, reason_code, courier_remark, attempt_no (int), attempted_at (`"2026-12-21T08:40:42.054Z"`), payment_mode, cod_amount (int 399), customer{name, phone, preferred_language}, address{line1, city, pincode (str)}, items[{sku, name, qty}]. Everything `normalize_ndr` reads exists with the expected type. Not read: status (`?awb=` only), address.landmark (absent on NDR items). `preferred_language` may be `hinglish` (sandbox creates); seeded values null/hi/en/ta.

4. **Shipment** (11): `{"awb","brand","status":"NDR","payment_mode":"COD","cod_amount":399,"address":{line1,city,pincode},"next_attempt":null,"opted_out":false,"timeline":[{"at","event":"DELIVERY_FAILED","detail":"CUSTOMER_NOT_REACHABLE"}]}`. No ndr_id/customer/ndr object (`adapter.ndr_from_shipment` → None; use `GET /v1/ndr?awb=`). `payment_link` appears only once set. Every write → 200 with summary `{awb,status,next_attempt,address,payment_mode,payment_link,opted_out}`.
   - reattempt (14, 16): status `REATTEMPT_SCHEDULED`, `next_attempt {"date":"2026-12-22","slot":"morning"}`; timeline `REATTEMPT_SCHEDULED` detail "2026-12-22 morning: B-02 probe". `adapter.write_landed`/`existing_reattempt` read `"reattempt"`: WRONG KEY, real is `next_attempt`.
   - address (20, 21): status stays NDR, next_attempt null, address replaced incl. landmark; timeline `ADDRESS_UPDATED` detail "LINE1_51, PIN_1". `write_landed` (line1 + pincode) correct.
   - payment-mode (22, 24): payment_mode `"PREPAID_PENDING"`, payment_link `"https://pay.dellivery.example/<awb>"`, status stays NDR; timeline `PAYMENT_LINK_SENT`. `startswith("PREPAID")` correct; `"payment_link_sent"` does not exist.
   - rto (25, 26): status `RTO_CONFIRMED`; timeline `RTO_CONFIRMED` detail = reason. Status check correct; `"rto"` key does not exist.
   - opt-out `{}` (29, 30): `opted_out` true, status unchanged; timeline `CUSTOMER_OPTED_OUT` detail "". Correct.
   - Shipment statuses seen: NDR, REATTEMPT_SCHEDULED, RTO_CONFIRMED.

5. **Replay, same key + same body** (15): 200, header `idempotent-replay: true`, body identical in content to 14 (14 had no such header); no second timeline entry (16). NOT established: replay after a truly lost response, in-flight replay, key TTL, path scoping, different body.

6. **Second DIFFERENT re-attempt, new key** (17, 18): ACCEPTED 200, no warning. `next_attempt` OVERWRITTEN to `{"date":"2026-12-23","slot":"afternoon"}`; timeline APPENDS a second `REATTEMPT_SCHEDULED`. **The TMS does not prevent double booking; our per-NDR guard is the only protection**, and a double booking is visible as > 1 `REATTEMPT_SCHEDULED` after the latest `DELIVERY_FAILED`. Accepted although the NDR was already closed. NDR1 is now deliberately double-booked (approved).

7. **Pincodes** (12, 13): `{"pincode":"400013","valid":true,"serviceable":true}`; `{"pincode":"744101","valid":true,"serviceable":false}`. Both 200; there is a separate `valid` flag (invalid case not probed). Address write with an unserviceable pincode not probed (not approved).

8. **Leaves open after a write:** reattempt → NDR1 `"status":"closed"` (19); rto → NDR4 `"closed"` (27). Address/payment-mode/opt-out: not checked. Unverified: whether closed NDRs drop out of the paged `?status=open` feed (would shift page offsets).

9. **Feed ordering** (03, 10): page 1 = `NDR1B4300001..050` ascending; after 4 creates the last page (41) held exactly the 4 fresh NDRs in creation order, total 2004. Fresh NDRs are APPENDED at the end (insertion order; `NDRS..` ids are random hex, not sortable). Incremental polling should start from the last page. Fresh `attempted_at` = creation time.

10. **`POST /v1/sandbox/ndr`** (04–07): body `{"reason_code","language","customer_name"}` → 201, full NDR item (no status). Accepted languages: hinglish, hi, ta, en; `preferred_language` echoes it. The NDR is a CLONE of seed NDR #1 except ndr_id, awb, reason_code, name, preferred_language, attempted_at: Wakefit, cod 399, attempt_no 2, Kurta, same address and phone, and courier_remark always "Phone switched off, no answer at door" (even for ADDRESS_ISSUE/COD_NOT_READY/CUSTOMER_REFUSED).

11. **Phone reuse** (sha256 in memory): all 4 probe NDRs share ONE phone, equal to seed NDR #1's. Seed page 1: 50 distinct phones, 44 distinct names.

12. **Errors:** one shape `{"error":{"code","message"}}`, application/json.
    - 401 (02): `{"error":{"code":"UNAUTHORIZED","message":"Missing or invalid API key"}}`
    - 404 (28): `{"error":{"code":"NOT_FOUND","message":"No such shipment"}}`
    - 500 (23, random on GET shipment; retry 24 OK): `{"error":{"code":"INTERNAL","message":"Upstream timeout"}}`
    - 409/422 not seen. 429/Retry-After not seen; no rate-limit headers anywhere.

13. **Latency** 30–80 ms; 1 random 5xx in 29 API calls; writes 200, creates 201. Dates used 2026-12-22 (Tue), 2026-12-23 (Wed), IST.

## Still unverified (needs a new approval for live calls)
- Whether the TMS opt-out propagates to other shipments with the same phone.
- Whether closed NDRs leave the paged open feed.
- 422/409 shapes, the Retry-After format, invalid-pincode and invalid-date behaviour.
- NDR open/closed status after address, payment-mode and opt-out.
