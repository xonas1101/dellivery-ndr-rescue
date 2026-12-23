# B-07 live top-up, Wed 23 Dec 2026

`backend/scripts/live_smoke.py --only S21,S22,S23,S24,S25,S26` against the deployed eval hooks (commit `1e37e14`) and the real TMS sandbox. Each scenario used a fresh `POST /v1/sandbox/ndr` shipment, and the final state was read back from the TMS. The demo, polling and webhook were off. The script writes to the sandbox, so don't run it casually.

| Id | Scenario | Language | Final TMS state |
|---|---|---|---|
| S21 | address, new pincode | English | `ADDRESS_UPDATED` once, pincode 500032 |
| S22 | switch to prepaid | Tamil | `PAYMENT_LINK_SENT` once, payment `PREPAID_PENDING` |
| S23 | return, explicit yes | Hindi | `RTO_CONFIRMED` once |
| S24 | STOP, then a repeated start | English | opted out, `CUSTOMER_OPTED_OUT` once, silent afterwards |
| S25 | STOP, then a repeated start | Hindi | same |
| S26 | STOP, then a repeated start | Tamil | same |

**6 of 6 passed.** About 37 TMS requests (12 counted by the script, 25 estimated for the service), at most 17 in any rolling minute, no 429 seen by the script, and no key in any response.

| Hook latency | n | p50 | p95 | max |
|---|---|---|---|---|
| message | 9 | 0.31 s | 0.36 s | 0.38 s |
| start | 9 | 0.31 s | 0.82 s | 0.89 s |

The sample is small. After the next redeploy (`f122299`), a message to the S21 conversation was answered with 200 and one to the opted-out S24 conversation got no reply, so stored conversations survive a deploy.
