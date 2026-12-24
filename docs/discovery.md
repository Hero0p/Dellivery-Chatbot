# Discovery note: NDR rescue pilot

**For:** Ritu Malhotra and the Dellivery team, 23 December 2026. **Sources:** the brief, the kick-off call, the data pack (2,000 NDRs, 300 conversations) and our TMS sandbox tests ([tms_notes.md](tms_notes.md)).

## The problem

About 18% of cash-on-delivery (COD) shipments fail on the first attempt, each producing a non-delivery report (NDR). A 40-person desk calls these customers from a spreadsheet and reaches about 35%, usually after the courier has marked the parcel for return to origin (RTO). Each RTO costs the brand ₹150 to ₹200 in freight, and brands are leaving over it.

## Users

| User | What they need |
|---|---|
| Customer | A quick message in their language, one short chat to fix it, and STOP respected |
| NDR desk agent | Every conversation on one screen, and the option to take any over and hand it back |
| Ops head | Rescues, speed and cost per rescue at a glance |
| Brand | Fewer RTOs, and no refund, discount or free delivery promised in its name |
| Courier | The fix in the courier app on the next run, and never the same shipment twice |

## What the data shows

- **Reasons:** not reachable 38%, address issue 23%, later delivery requested 14%, refused 13%, cash not ready 12%. All 2,000 are COD, across 10 brands and 10 cities.
- **Timing:** 45% of failed attempts are logged between 9 pm and 8 am IST.
- **Language field:** empty for 31% of NDRs, with no value for Hinglish, though 29% of sample conversations are Hinglish.
- **Remarks:** address issues are "pincode mismatch" (38%), "house number missing" (33%) or "landmark needed" (29%). About half of refusals say "not ordered".
- **Conversations:** 70% end in a fix or a return (re-attempt 32%, address 18%, prepaid 10%, RTO 9%). The other 30% need careful handling: no reply 7%, abuse 7%, off-topic 6%, a discount request 6%, STOP 5%.

## Metrics

| Metric | Today | Pilot target | Measured as |
|---|---|---|---|
| RTO rate, pilot brands | 31% | Below 24% in 4 weeks | Brand RTO data (not in the sandbox) |
| Re-attempt success | Not given | Above 70% | Delivered ÷ re-attempts booked (not in the sandbox) |
| NDRs messaged | Not given | 100%, except customers who said STOP | NDRs messaged ÷ all NDRs |
| Reply rate | About 35% reached by phone | Above 35% | NDRs where the customer replied ÷ all NDRs |
| First contact | Usually after the RTO mark | Within 30 minutes | Failed attempt to first message |
| Median time to resolve | Not given | Under 2 hours | First message to the final outcome (re-attempt, RTO or opt-out) confirmed in the TMS |
| Cost per rescued shipment | Not given | Below ₹10 | LLM cost ÷ rescues. A rescue is a re-attempt confirmed in the TMS. |
| Double bookings, promises, messages after STOP | At least one last quarter | 0 | TMS timeline and our tests |

Each rescue saves ₹150 to ₹200 in freight. The ₹10 covers the LLM only. In real use, WhatsApp and desk time come on top.

## Scope

**In:** the five NDR reasons; English, Hindi, Hinglish and Tamil; a web chat in place of WhatsApp; TMS write-back (re-attempt, address, prepaid, RTO, opt-out); an ops console with takeover and metrics. **Out:** real WhatsApp, refunds and discounts, courier routing, predicting RTO.

## Risks

| Risk | What we saw | What we do |
|---|---|---|
| Wrong language | The field is empty for 31% and has no Hinglish value | Follow the language the customer writes in |
| Thin courier remarks | 3 of the 5 reasons carry one fixed remark each, e.g. all 757 "not reachable" NDRs. On the call, some "not ordered" turned out to be a relative's order. | Treat the reason as a hint and follow the customer |
| Unstable TMS | 3 of our 57 test calls got a 500 error | Save each write first, then retry with the same key |
| TMS accepts bad writes | It accepted a slot that had passed, and a re-attempt after an RTO | Check our own date and slot rules before calling, and treat RTO as final |
| Silent key reuse | The same key with a new payload returns the old answer, with no error | Build the key from the payload and a decision number, so a new choice gets a new key. Check every response against what we sent. |
| Customer data reaching the AI | Legal forbids phone numbers and addresses in AI logs | Read addresses in our own code. The AI sees masked text only, checked by a test. |
| Promises | 6% ask for a discount. A desk discount was billed to Dellivery last year. | Customers see only approved templates, each checked by a test |
| Messages after STOP | The TMS opt-out blocks one shipment, not the phone number | Our own opt-out list by phone number, checked first |

## Questions for Dellivery

1. **Night messages.** 45% of attempts fail between 9 pm and 8 am. May we wait until 8 am, and count the 30 minutes from then?
2. **Slot after a fix.** The TMS books no re-attempt after an address or payment change. May we ask for a slot in the same chat?
3. **"Rescued".** Booked or delivered? The sandbox shows only bookings, so we say "booked".
4. **TMS team.** Should an RTO be final? The sandbox let us re-book after one. We block it.
5. **Legal.** Does STOP cover every brand for that phone number, or only the one that messaged? We propose every brand.
6. **Attempts before RTO.** 51% of NDRs are already a second failed attempt. After how many does the courier mark RTO? It decides who we contact first.
7. **The backlog at go-live.** We message only customers whose delivery fails after we switch on. NDRs already open that day stay with the desk. Should we contact them too, and from how far back?
8. **After the reminder.** One reminder, then the chat goes to the desk without a message to the customer. Should the customer be told that someone will call?
9. **STOP in eval runs.** Every NDR made with the sandbox's `POST /v1/sandbox/ndr` has the same phone number. STOP covers the phone number, so after a STOP case, the other cases on that key get no messages. Will your evaluators use a fresh key for each STOP case? If not, should STOP in an eval conversation cover only that AWB?
