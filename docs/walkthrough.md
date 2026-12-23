# Walkthrough prep

For the live walkthrough. Three topics are announced: explaining a wrong reschedule to the ops head, scoping trade-offs, and what to measure in week 1. Say it in your own words; the points matter, not the sentences.

## 1. Before you start
- **Is the demo on?** `ENABLE_DEMO` is `false` from the freeze (Sun 27 Dec, 20:00) until the organisers' evaluation ends. If the walkthrough falls inside that window, run the app locally with the mock TMS ([README](../README.md#run-it-locally-windows-powershell)). Do not switch the demo on in Render.
- Open `/health` and check the commit and `"ok": true`. Sign in once so the login prompt doesn't appear mid-demo.
- Have three tabs ready: customer chat, queue, metrics.
- Set chaos to **Off** and pick the language you will use.
- New test shipments are limited to one every 20 seconds. Create the first one before you share your screen.

## 2. Demo, about five minutes
| Step | Do | Say |
|---|---|---|
| 1 | Chat: create an NDR in Hinglish, tap a time | "The courier failed this morning. The agent writes first, in the customer's language." |
| 2 | Point at the read-back, then confirm | "Nothing is written to your TMS until the customer says yes to an exact date." |
| 3 | Queue: open the same conversation, show the trace | "Every step is here: what the customer said, what we understood, what we wrote." |
| 4 | Chat: chaos to **Every write**, new NDR, book again | "Now I drop every answer from the TMS. This is the failure that double-booked a courier last quarter." |
| 5 | Show **Verified** on the write-back | "The app didn't assume it worked, and it didn't book again blindly. It read the shipment back and found the booking." |
| 6 | Queue: **Take over**, send a reply, hand back | "Your team can step in at any point. The agent stays silent until they hand back." |
| 7 | Metrics: rescued, cost per rescue | "This is the number for finance, with what it assumes written beside it." |

Set chaos back to **Off** at the end.

**If something breaks:** say what you see, open the trace, and explain it from there. If the sandbox is failing, that is the case the product is built for.

## 3. Role-play: a wrong reschedule
**Ritu:** "A customer says they asked for Monday. Your bot booked Saturday. The courier went, nobody was home. What happened?"

**The order that works:** own it, say what you know, say what happens to the customer now, then the cause, then prevention. Don't open with the architecture.

1. **Own it.** "That cost you a courier run and annoyed a customer. I'm sorry. Let me show you what happened, not guess."
2. **Look, on screen.** Search the AWB in the queue and open the trace. Three things to read out: the customer's own message, the date the agent read back, and the message it took as a yes.
3. **Fix the customer first.** "This shipment goes to a person now. Fatima's team calls and agrees the new date." After a failed attempt the TMS sends a new NDR, so a new booking is allowed. If the wrong booking has not run yet, the agent will not book a second one on top of it; the desk changes it.
4. **Give the cause you can see.** One of these:

| The trace shows | What it means | What changes |
|---|---|---|
| Read-back said Saturday, customer said yes | The customer agreed to the wrong date. The words may have been unclear | Look at the wording of the read-back in that language, and add the case to the eval |
| Customer said Monday, agent read back Saturday | We misread the message, and the read-back didn't catch it | Our bug. Fix the rule, and add the exact message to the eval so it can't return |
| Trace and TMS both say Monday, courier went Saturday | The booking was right | Take it to the courier with the TMS record |
| The desk changed it after takeover | A person did it, and the trace has the name | A process point for Fatima, not a blame point |

5. **Say how far it goes.** "I'll check whether anyone else sent a message like this one, and tell you the number today." Don't promise the number before you have it.
6. **Prevent it.** "This conversation becomes a test that runs on every change, so we see it at once if it comes back."

**Don't say:** "the AI made a mistake", "that can't happen", "the customer confirmed, so it's on them", or any offer of money back. Ritu's rule on discounts applies in the role-play too.

**Likely follow-ups**
- *"Will it happen again?"* "A misread can. That's why the exact date is always read back. What we rule out by design is booking twice or writing without a yes."
- *"Should we switch it off?"* "Not for one case. If the count shows a pattern in one language or one reason, we send that group to your desk until it's fixed."
- *"How many others?"* "I'll have the count today. I won't guess."

## 4. Scoping trade-offs
| We chose | Instead of | Why | What it costs |
|---|---|---|---|
| Rules first, LLM only for messages the rules can't read | LLM for everything | Predictable, near zero cost, works when the LLM is down, and customer details stay out of prompts | Unusual phrasing needs new rules or goes to a person |
| Fixed reply templates | Generated replies | A discount can't be promised by accident, which a brand billed for last year | Replies sound less natural |
| A read-back before every write | Fewer messages | A wrong date is worse than one more question | One extra turn per booking |
| Web chat | Real WhatsApp | Business template approval takes weeks | Channel cost and delivery are not proven yet |
| Browser voice | Phone calls | The phone provider's trial needed a paid upgrade | It doesn't reach someone who never opens the chat |
| One server process | Several | Locks and the rate limiter stay simple, and the TMS allows only 30 requests a minute anyway | It must move to shared locks before it can scale out |
| Polling off on the live service | Polling on | It would use up the shared rate limit during evaluation | In production polling goes on, because Karan said the webhook drops events |

**Dropped on evidence:** a "does this pincode match the city?" question. It took the gold set from 300/300 to 263/300, and the read-back already names the city.

**First thing to build next:** real WhatsApp for one brand. Everything else we would learn depends on real customers answering.

## 5. Week 1: what to measure
Start with 2 brands and 10% of their NDRs. Keep the rest on the current process as the comparison.

**Stop signals, checked daily. Any one pauses the rollout:**
- a shipment with two re-attempts for the same failed delivery
- any message sent after STOP
- any refund or discount promise that reached a customer

**Working numbers, daily:**
| Measure | Target | Why it matters |
|---|---|---|
| Contacted within 30 minutes | > 95% | Today's desk reaches about 35%, often too late |
| Reply rate, by language | no target yet | It decides whether chat is the right channel |
| Resolved without a person, by reason and language | no target yet | Shows where the agent is weak |
| Outcome correct, 50 conversations read by the desk | ≥ 90% | Our eval is on conversations we developed against |
| Cost per rescued shipment | ≤ ₹10 | Ritu's line for finance |

**Not in week 1:** RTO rate. Shipments need time to reach a final status, so an early figure would mislead. Compare against the other brands at week 4, with a target below 24% from 31%.

## 6. Hard questions
- **"300 out of 300 looks too good."** "It is a regression check. We built on those conversations. The honest test is your hidden set and 50 real conversations a day in week 1."
- **"What does a rescue cost?"** "LLM cost is close to zero because most messages never reach it. Messaging shows as ₹0 because the web chat is free. Real WhatsApp has a price per conversation, so that line must be filled in before finance sees it."
- **"Is 'rescued' the same as delivered?"** "No. It means a new slot, a corrected address or a prepaid switch is confirmed in the TMS. Delivery is tracked separately."
- **"Where does customer data go?"** "Phone, name, pincode and address are masked before any LLM call. For production I would use a paid tier that doesn't train on prompts. If a customer uses the microphone, the browser vendor processes the audio, so we ask people to type addresses."
- **"Tell me about a bug you shipped."** "When I registered the TMS webhook, the demo stopped creating shipments. The webhook stored each new shipment before the demo did, and the demo refused to touch it. The error said the TMS hadn't answered, which was wrong. Our own request counts showed no failed calls, and that pointed to our side. The fix has a test for that exact order of events. My earlier local checks ran with the webhook off, so they could not have caught it."
- **"What would you not trust yet?"** "How it does with real customers, the Tamil wording without a native reviewer, and free hosting. None of these is hidden; they are in the README."

## 7. Check before the day
- [ ] Tamil and Hindi review status: update the last answer above if it changed.
- [ ] Cold-start figure in [DEPLOY.md](DEPLOY.md#8-cold-start).
- [ ] Which voices the demo laptop has, if you plan to show voice. Chrome or Edge only.
- [ ] Say the role-play out loud once, with a timer. Aim for under three minutes.
