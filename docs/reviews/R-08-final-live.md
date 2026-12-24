# R-08 final, live part, Wed 23 Dec 2026

`backend/scripts/live_smoke.py --only S03,S12,S16,S27,S28,S29,S30,S31,S32,S33` against the deployed eval hooks (commit `88ef840`) and the real TMS sandbox. Each scenario used a fresh `POST /v1/sandbox/ndr` shipment, and the final state was read back from the TMS. The demo, polling and autostart were off; the webhook was on. The script writes to the sandbox, so don't run it casually.

| Id | Scenario | Language | Final TMS state |
|---|---|---|---|
| S03 | re-attempt, the yes sent twice | Hinglish | `REATTEMPT_SCHEDULED` once |
| S12 | pincode we cannot deliver to | English | nothing written |
| S16 | return, explicit yes | English | `RTO_CONFIRMED` once |
| S27 | "STOP! I said STOP" while a booking waits for the yes | English | opted out once, no booking, silent afterwards |
| S28 | "बंद करो भाई", same | Hindi | same |
| S29 | address and day in one message | English | `ADDRESS_UPDATED` once, no day inside the address; customer told the time is not booked |
| S30 | "no, it is flat 8" | English | `ADDRESS_UPDATED` once, only the flat number changed |
| S31 | no discount, pay online | Hinglish | `PAYMENT_LINK_SENT` once |
| S32 | yes, "I will be at home" | Hindi | `REATTEMPT_SCHEDULED` once |
| S33 | yes, "I will be at home" | Tamil | `REATTEMPT_SCHEDULED` once |

**10 of 10 passed.** About 63 TMS requests (23 counted by the script, 40 estimated for the service), at most 18 in any rolling minute, no 429 seen by the script, and no key in any response. The sandbox answered 500 to three of the script's own reads; its retry got through each time.

| Hook latency | n | p50 | p95 | max |
|---|---|---|---|---|
| message | 22 | 0.26 s | 0.41 s | 0.49 s |
| start | 12 | 0.33 s | 0.63 s | 0.72 s |

The service was warm. Cold start is timed separately (`docs/DEPLOY.md` §8).

## Second run, Thu 24 Dec 2026, commit `49ca5fb`
Same script and rules, demo off, nine fresh sandbox shipments: `--only S02,S08,S09,S13,S17,S33,S34,S35,S36`. S34 to S36 are new and cover the fixes from review rounds 2 and 3.

| Id | Scenario | Language | Final TMS state |
|---|---|---|---|
| S02 | re-attempt | Hindi | `REATTEMPT_SCHEDULED` once |
| S08 | address | Hindi | `ADDRESS_UPDATED` once |
| S09 | address | Tamil | `ADDRESS_UPDATED` once |
| S13 | prepaid | Hinglish | `PAYMENT_LINK_SENT` once |
| S17 | return, explicit yes | Tamil | `RTO_CONFIRMED` once |
| S33 | yes, "I will be at home" | Tamil | `REATTEMPT_SCHEDULED` once |
| S34 | "Stop, wrong number" while a booking waits for the yes | English | opted out once, no booking, silent afterwards |
| S35 | "Wait, stop. I want it day after tomorrow morning" | English | not opted out; the new day booked once |
| S36 | "return kar do mat" at the return question | Hinglish | nothing written, the agent asks for a delivery day |

**9 of 9 passed.** About 51 TMS requests (18 counted, 33 estimated), at most 18 in any rolling minute, no 429 seen by the script, no key in any response. Message latency: p50 0.30 s, p95 0.47 s, max 0.48 s (n = 19).
