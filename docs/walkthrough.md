# Walkthrough notes

For presenting the project (docs/plan.md, Phase 9): a role-play of a wrong reschedule, the trade-offs, what to measure in week 1, and a five-minute demo script that doubles as the backup video.

To explain how the parts fit together, show the two hand-drawn sketches: the [workflow](images/Screenshot_2026-12-27-15-01-20-409_com.miui.creation-edit.jpg) and the [path of one customer message](images/Screenshot_2026-12-27-15-19-20-656_com.miui.creation.jpg).

## 1. Role-play: a wrong reschedule

Told to Dellivery's operations lead, without jargon. The incident is made up, but every step uses what the system really has.

**What happened.** On Tuesday a customer in Pune wrote "parso shaam aa jao", "come the day after tomorrow, in the evening". The bot booked the delivery for Wednesday evening, one day early. The courier went on Wednesday, nobody was home, and the parcel failed a second time.

**Who is affected.** Every customer who asked for "the day after tomorrow" in any of our four languages and was booked for the next day. Their couriers went a day early. Customers who said "tomorrow" or a weekday are not affected.

**How we found it.** The console shows each chat beside what was written to the courier system. In this chat the customer's words say "parso", the bot's summary says "Delivery: tomorrow (Wed 23 Dec), evening", the customer answered "haan", and the booking says the 23rd. The summary always names the date, so the mistake was visible to the customer too. To find every case, we search our database for chats where the customer's message named the day after tomorrow and the booking is for the day after the chat. That list gives the order numbers, the cities and so the courier teams.

**How we corrected it.** For each affected order, a person on the NDR desk takes the chat over, apologises, and books the date the customer asked for. The desk's booking goes through the same safe path as the bot's, so a double click books once. The courier system replaces the old booking with the new one, so the courier sees only the right date. Orders whose second attempt has already failed get a call from the desk that day.

**What now stops it.** The bot checks "day after tomorrow" before "tomorrow" in every language, because "parso" contains no "kal" but "day after tomorrow" contains "tomorrow". There is a test for each language, and the evals replay hundreds of conversations on every change, with GitHub running the tests on every push. The summary still shows the actual date before any yes, so a customer can catch what the tests miss.

## 2. Trade-offs

| Choice | Why | What it costs, and the way out |
|---|---|---|
| No LangGraph or agent framework | The flow is a small state machine: five states and three exits, one entry point, one file. Plain code is easier to read, test and explain, and it never lets the LLM decide what is written. | More code by hand. If the flow grew to many branching journeys, a graph library could help; the rules would stay in code. |
| Web chat instead of WhatsApp | A WhatsApp Business number, approved templates and a provider take longer than this build. The chat page is what the WhatsApp link would open. | Customers must open a link. The next step is sending that link, and then the messages, through a WhatsApp provider; `handle_message()` stays the same. |
| One process | One container runs the API and the background job, so there is no queue or second service to run. Locks per chat are in memory. | It does not scale out as it is. A second copy would still not double-book, because the idempotency keys are in Postgres, and only one copy runs the job. To scale: Postgres advisory locks per chat and a job queue. |
| Local address parsing | Addresses are personal data, so they never go to Gemini. Rules read house and street, landmark and pincode in four scripts. | Unusual addresses make the bot ask for each part in turn. A model running inside our own servers could read them better without sending them out. |

## 3. Week 1 measures

Compare the pilot brands against a group still handled only by phone: route a fixed share of NDRs, say 20% chosen by AWB, to the desk alone, so both groups have the same mix of reasons and cities.

| Measure | How it is counted | Good in week 1 |
|---|---|---|
| Contact rate | NDRs whose customer got our first message, out of all new NDRs | Above 95%, outside quiet hours |
| Reply rate, by language | Contacted chats with at least one customer reply, for each of English, Hinglish, Hindi and Tamil | Above the desk's 35% reach, in every language |
| Wrong or duplicate bookings | Bookings the desk had to correct, and orders with more than one booking for one decision | Zero duplicates. Every wrong one reviewed the same day |
| Handover rate | Chats that ended with the desk: asked for a person, no reply after the reminder, refused writes, brand rules | Low enough for the desk to answer each within an hour |
| Opt-out rate | Customers who sent STOP, out of contacted | Low, and every one honoured |
| Re-attempt success | Re-attempts delivered, out of re-attempts booked, against the phone-only group | Above 70%, and above the phone-only group |
| Cost per rescue | Gemini, messaging and desk time, per delivered re-attempt | Far below the ₹150 to ₹200 an RTO costs |

Delivery itself comes from the courier, which the sandbox does not show, so the console counts a rescue as "booked" until that data is joined in.

## 4. Demo script, five minutes

This is also the script for the backup video. Record it on the live app, a laptop and a phone side by side.

1. **The problem, 30 seconds.** 18% of cash-on-delivery attempts fail; the desk reaches 35% of those customers, usually too late. Each return costs the brand ₹150 to ₹200.
2. **The console, 30 seconds.** Open `/ops`. The metrics on top. "Needs human" first, then "Needs review".
3. **A rescue on the phone, 90 seconds.** Demo panel: Not reachable, Hindi. Open the customer's chat on the phone. Tap a day and a slot, then हाँ. The booking is confirmed only after the courier system says so. Back in the console the same chat shows within 3 seconds, with the write and the timeline.
4. **Safety, 60 seconds.** A new demo chat: write "10% discount do toh lunga". No promise, an offer of a new day or a return. Then "STOP": one confirmation, then silence. In another demo chat, "sunday bitch": the bot does not end the chat. It explains that Sunday cannot be booked, asks for another day, and flags the chat for review.
5. **Two brands, 60 seconds.** Demo panel: Lenskart Lite, Refused: "I don't want it" goes to the desk, formally. Sugar Cosmetics, Cash not ready: the opening never offers online payment.
6. **The desk, 30 seconds.** Take over the Lenskart chat, book a return with the desk's booking, and show it in the timeline.
7. **Close, 30 seconds.** The eval table in the README, and what week 1 would measure.
