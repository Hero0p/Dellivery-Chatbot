# Project plan: Dellivery NDR rescue agent

The day numbers follow the 5-day placement in the brief. If your deadline differs, keep the order and use the cut list at the end.

## Overview

| Phase | Builds | Covers | Day |
|---|---|---|---|
| 0 | Repo, live skeleton, TMS enquiry | Deployment | 1 |
| 1 | Discovery note | M1 | 1 |
| 2 | Database and TMS client | M2 | 1-2 |
| 3 | Safety and understanding messages | M6, part of M3 | 2 |
| 4 | Conversation, write-back, eval endpoints | M3, M4 | 2-3 |
| 5 | Background jobs | M2, M3 | 3 |
| 6 | Ops console | M5 | 4 |
| 7 | Customer chat screen | M3 | 4 |
| 8 | Evals, cost, brand config | G1, G2 | 5 |
| 9 | Hardening, docs, walkthrough | Engineering | 5 |
| 10 | Bonus voice call | Bonus | If time remains |

```
TMS --poll--> jobs.py --> conversation.py --> tms_client.py --> TMS
                                    ^        |
        React chat, eval API -------+        +--> Postgres --> React ops console
```

---

## Phase 0: Repo, live skeleton and TMS enquiry

**Goal:** a public URL on day 1, and facts instead of guesses about the TMS.

**Steps**
1. Create the public GitHub repo.
2. First commit: `.gitignore` (with `.env` and `data/raw/`), `.env.example`, `CLAUDE.md`, `README.md`.
3. FastAPI app with `GET /health`, and a Dockerfile that builds React and then runs Python.
4. Deploy to Railway with Postgres (see "Deployment").
5. Create your own sandbox key and put it in `.env`.
6. Write `scripts/enquiry.py`. Create fresh shipments with `POST /v1/sandbox/ndr` and record answers in `docs/tms_notes.md`.

**Questions the enquiry must answer**

| # | Question | Why it matters |
|---|---|---|
| 1 | Does an address update also schedule a re-attempt? | Decides whether we must ask for a slot afterwards |
| 2 | Does a switch to prepaid also schedule one? | Same |
| 3 | Does a second re-attempt replace the first or add another? | Decides how a change of mind works |
| 4 | Same idempotency key twice: what comes back? | Confirms safe retries |
| 5 | Same key with a different payload? | Finds conflict errors |
| 6 | What does an unserviceable pincode return? | 404, or 200 with a flag |
| 7 | What do Sunday and 4-days-ahead return? | Error shape for our messages |
| 8 | Are writes allowed after RTO or opt-out? | Terminal states |
| 9 | What does the shipment timeline contain? | Used to check a lost write |
| 10 | Can `per_page` go above 50? | Faster loading |

**Done when**
- [x] `https://<your-app>/health` returns 200 from your phone
- [x] All 10 answers are in `docs/tms_notes.md`

---

## Phase 1: Discovery note

**Goal:** `docs/discovery.md`, 2 pages at most.

**Include**
- **Users:** customer, NDR desk agent, ops head, brand, courier.
- **Today:** 40 people, a spreadsheet, about 35% reached, usually too late.
- **Metrics:** RTO 31% to below 24%, re-attempt success above 70%, median resolution under 2 hours, first contact within 30 minutes, cost per rescue below 10 rupees.
- **In scope:** the five NDR reasons, four languages, web chat, TMS write-back, ops console.
- **Out of scope:** real WhatsApp delivery, refunds, courier routing, predicting RTO.
- **Risks:** unreliable language field, wrong courier remarks, unstable TMS, customer data reaching the LLM.
- **Questions for the client:**
  - May we message at night? 30-minute contact clashes with attempts logged at 3 am. Proposed default: quiet hours from 9 pm to 8 am.
  - After an address fix, should we also book a slot?
  - Does "rescued" mean booked or actually delivered? We can measure only booked in the sandbox.

**Done when**
- [ ] It fits 2 pages and every metric has a number

---

## Phase 2: Database and TMS client

**Goal:** a client that stays correct when the TMS misbehaves.

**Tables (`scripts/schema.sql`)**

| Table | Main columns | Key constraint |
|---|---|---|
| `tenants` | key hash, encrypted key | unique key hash |
| `shipments` | tenant, awb, ndr_id, reason, brand, phone, language, raw JSONB | unique (tenant, ndr_id) |
| `conversations` | shipment, state, language, draft outcome, decision number, reminder time, token | unique shipment |
| `messages` | conversation, sender, text, time | |
| `tms_writes` | conversation, action, payload, idempotency key, status, tries, last error | unique idempotency key |
| `timeline_events` | shipment, type, details, time | insert and read only |
| `opt_outs` | tenant, phone | unique (tenant, phone) |
| `brand_config` | brand, tone, languages, allowed actions | unique brand |
| `llm_calls` | conversation, model, tokens, cost | |

Scope opt-outs by tenant because every sandbox key gets its own copy of the same events. The phone numbers may repeat, and one test's STOP must not silence another test.

**Client functions (`src/tms_client.py`)**
`ndr_page`, `get_ndr`, `get_shipment`, `check_pincode`, `schedule_reattempt`, `update_address`, `switch_to_prepaid`, `mark_rto`, `opt_out`

**Safe write sequence**
1. Insert into `tms_writes` with status `PENDING` and its idempotency key. Commit.
2. Call the TMS with that key.
3. On success, set `CONFIRMED` and add a timeline event.
4. On a timeout or 5xx, retry with the same key.
5. If retries run out, read the shipment timeline. If the write is there, confirm it. If not, leave it `PENDING` for the background job.
6. On another 4xx, set `REJECTED` and explain the problem to the customer or hand over to ops.

**Tests (fake TMS)**
- 500, 500, then success: one booking
- **Write applied but response lost: one booking**
- 429 with `Retry-After`: waits, then succeeds
- Three pages of NDRs: all loaded, no duplicates
- Two keys used together: separate limits
- Crash after step 1: the pending write is finished later, once

**Done when**
- [ ] All tests pass
- [ ] All 2,000 events load from the sandbox. This takes at least 80 seconds at 50 per page

---

## Phase 3: Safety and understanding messages

**Goal:** know what the customer means without leaking their data.

**Order of checks**
1. STOP (local)
2. Abuse (local first)
3. Date, slot, yes/no, pincode, address (local)
4. Gemini, only if the intent is still unclear and only with masked text

**Addresses stay local.** Legal said no addresses in third-party AI logs, so Gemini must not parse them:
- Pincode: a 5 to 7 digit group. Exactly 6 digits is valid; anything else is asked again.
- Landmark: `near X`, `landmark X`, `X ke paas`, `X के पास`, `X அருகில்`.
- `line1`: what remains, without filler such as "address is wrong".
- If that is unclear, ask for one part at a time: house and street, then landmark, then pincode.

**Gemini output (validated with Pydantic)**

```json
{"intent": "reschedule", "day": "tomorrow", "slot": "evening", "language": "hinglish"}
```

Intents: `reschedule`, `fix_address`, `pay_online`, `refuse`, `confirm`, `deny`, `opt_out`, `abuse`, `asks_discount`, `off_topic`, `unclear`. Code turns `day` into a date, never the LLM. Invalid JSON or an outage uses the keyword fallback.

**Promise guard:** customers only see templates, so check every template for promise wording in a test.

**Tests**
- "Stop wasting my time" is abuse; "STOP" and "stop bhejna band karo" are opt-outs
- "Day after tomorrow", "parso", "परसों" and "நாளை மறுநாள்" all mean +2
- "Ghar pe nahi tha, parso subah" is a reschedule, not a refusal
- "Today evening" at 9 pm IST is not offered
- +2 from a Friday is a Sunday, so ask for another day
- The exact text sent to Gemini has no phone number, address or customer name

**Done when**
- [ ] First messages in the 300 samples get the right intent at least 95% of the time
- [ ] The masking test passes on all 300 samples

---

## Phase 4: Conversation, write-back and eval endpoints

**Goal:** the automated tests can run against your live URL. The highest-value phase.

**Openings by reason**

| Reason | First message asks |
|---|---|
| Not reachable | When should we come again? |
| Later delivery | Which day and slot? |
| Address issue | Full address, landmark and pincode |
| Cash not ready | Pay online, or a new day with cash? |
| Refused | Do you still want it, or should we return it? |

If the language field is empty, open in English plus the likely regional language, then follow the customer.

**Transitions**

| State | Customer | Next |
|---|---|---|
| `OPENED` / `COLLECTING` | Gives everything needed | Show summary, `CONFIRMING` |
| `COLLECTING` | Something is missing | Ask only for that |
| `CONFIRMING` | Yes | `WRITING`, then `DONE` |
| `CONFIRMING` | No, or a new detail | Update the draft, confirm again |
| `DONE` | Repeats "yes" or says thanks | Short reply, no write |
| `DONE` | Changes their mind | New decision number and key, show a new summary, `CONFIRMING`. The TMS replaces the old booking (`tms_notes.md` Q3) |
| Any | STOP, abuse, or asks for a person | `OPTED_OUT`, `CLOSED` or `HUMAN` |
| Any before `DONE` | Two answers in a row we cannot use, or asks which areas we serve | `HUMAN` |
| Any | Away on every day we can book | `HUMAN`, no write |

A bare "yes" before any summary has been shown is not a confirmation.

**Two problems in one chat:** keep a list of outcomes, for example a new address and a new slot. Show them in one summary and write them in order: address, payment, then re-attempt. The re-attempt goes last because it closes the NDR.

**After an address or prepaid update:** once the TMS confirms it, ask for a day and slot too. The TMS books no re-attempt by itself (`tms_notes.md` Q1 and Q2), and a corrected address alone delivers nothing.

**Eval endpoints:** exactly as in `CLAUDE.md`, behind `EVAL_HOOKS_ENABLED`.

**Tests**
- One full conversation per outcome, in each of the four languages
- "Yes" sent twice at the same moment: one booking
- Tomorrow changed to day after before confirming: only the second is written
- An unserviceable pincode is refused and asked again
- A discount request gets no promise and a choice of re-attempt or return
- Nothing is sent after STOP
- The response is lost during a confirmed write: one booking, correct reply

**Done when**
- [x] The eval endpoints work on the live URL with a fresh sandbox key
- [x] The TMS shows exactly one correct change per conversation

**Stop and submit-check here.** Everything after this adds points, but this is the core.

---

## Phase 5: Background jobs

**Goal:** the system runs without anyone pressing a button.

One loop in `src/jobs.py`, started with the app:
1. **Poll** open NDRs, insert new ones and start conversations. Skip opted-out customers.
2. **Reminder:** one after the wait time, then `HUMAN`. Make the wait a setting so the demo can use 1 minute.
3. **Retry** `PENDING` writes with their saved key.
4. ~~**Webhook:** `POST /api/webhooks/ndr` only triggers an early poll.~~ Cut (see the cut list): polling every minute already covers it.

- Take a Postgres advisory lock so only one loop runs, even while two versions overlap during a deploy.
- Give customer writes priority over polling, since both share the 30 per minute.
- For the demo, limit how many conversations start, using a setting.

**Tests**
- Polling twice creates no duplicate conversations
- Exactly one reminder, then handover
- No proactive messages during quiet hours
- A write left pending by a restart is completed once

**Done when**
- [ ] A new sandbox NDR becomes a conversation without manual steps

---

## Phase 6: Ops console

**Goal:** Ritu opens one screen on Friday and sees everything.

**Screens**
- **Login:** one shared ops password from `.env`, kept in a secure cookie.
- **List:** filters for status, reason, brand, city and language, with "needs human" at the top.
- **Conversation:** chat, shipment details, timeline and TMS write status.
- **Takeover:** pauses the bot. The agent can reply, book an outcome or hand back to the bot. Agent bookings use the same safe write function.
- **Metrics:** defined below.

| Metric | Definition |
|---|---|
| Contacted | Conversations with at least one message sent |
| Resolved | Final outcome saved, including RTO and opt-out |
| Rescued % | Re-attempt confirmed in the TMS, with or without an address or prepaid fix, divided by contacted |
| Time to resolve | Median from first message to the final outcome confirmed in the TMS |
| Cost per rescue | Total LLM cost divided by rescued |

Label rescued as "booked", because the sandbox cannot show whether the parcel was delivered.

**Done when**
- [ ] The bot stays silent during a takeover, even if the customer writes
- [ ] The metrics match a manual SQL count
- [ ] It works on a laptop and a phone

---

## Phase 7: Customer chat screen

**Goal:** a WhatsApp-style page at `/chat/:token`, in an original design without WhatsApp's logo or branding.

- Bubbles, timestamps and a typing indicator
- Quick-reply buttons for slots and yes/no. Each sends normal text through `handle_message()`
- Correct Devanagari and Tamil fonts
- A "Demo: create a test shipment" button in the ops console that opens the chat link

**Done when**
- [ ] A full conversation works on a phone in all four languages
- [ ] The same chat appears in the ops console within 3 seconds

---

## Phase 8: Evals, cost and brand config

**Goal:** prove it works, with numbers.

1. `evals/run_samples.py` replays the 300 conversations against the fake TMS and reports accuracy by outcome, language and reason.
2. `evals/hard_cases.jsonl`: at least 40 cases of your own. The samples have only 129 distinct scripts and none of these:
   - Sunday, today, more than 3 days ahead
   - a 6-digit pincode that is not serviceable
   - a change of mind before and after confirming
   - two problems in one chat
   - a problem that differs from the courier's reason
   - an address in Hindi or Tamil script
   - a language switch mid-chat
   - attempts to trick the bot into promising a discount
3. Cost per rescued shipment from `llm_calls`. In real use, add WhatsApp and staff costs.
4. `brand_config`: tone, languages and allowed actions. Demo two brands that behave differently.

**Done when**
- [ ] At least 95% on the samples and 90% on the hard cases
- [ ] **Zero** double bookings, promises or messages after STOP
- [ ] The results table is in the README

---

## Phase 9: Hardening, docs and walkthrough

- Run the full eval against the live URL, not only locally
- Restart the app during a conversation and check it continues
- Search the logs for phone numbers, addresses and keys
- GitHub Action that runs pytest on every push
- README: what it does, live link, diagram, setup, eval results, known limits. Share the ops password in the submission form, not in the repo
- Ask a native Tamil speaker and a Hindi speaker to read every template
- Record a backup demo video

**Prepare for the walkthrough**
- **Wrong reschedule role-play:** say what happened, which customers and couriers are affected, how you found it in the timeline, how it was corrected and what now prevents it. No jargon.
- **Trade-offs:** no LangGraph, web chat instead of WhatsApp, one process, local address parsing.
- **Week 1 measures:** contact rate, reply rate by language, wrong or duplicate bookings, handover rate, opt-out rate, re-attempt success against a group still handled by phone.

**Done when**
- [ ] Someone else can run the project using only the README

---

## Phase 10: Bonus

The pincode check and Hindi/Tamil replies are already built. The voice call is built as a call in the browser: the customer presses a button on the chat page and talks to Gemini Live (`docs/instructions.md`, step 19). Calling a customer's phone is not built. It needs a phone provider, a 1601-series number, consent and legal approval.

---

## Deployment: Railway

One container serves the API, the background loop and the React files, with Postgres in the same project.

1. Create a Railway project from the GitHub repo and add Postgres.
2. Run `schema.sql` and `roles.sql` once as the owner.
3. Set the variables below.
4. Start command: `uvicorn src.main:app --host 0.0.0.0 --port $PORT --workers 1`
5. Health check path: `/health`
6. Keep **one replica** and turn off app sleeping.
7. Generate a public domain. That is the live link.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Login for the limited `ndr_app` role |
| `TMS_BASE_URL`, `TMS_API_KEY` | Sandbox address and your own key |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Extraction |
| `KEY_ENCRYPTION_SECRET` | Encrypts stored TMS keys |
| `OPS_CONTACT` | Shown to customers when a chat is closed or a return is final |
| `OPS_PASSWORD`, `SESSION_SECRET` | Ops login |
| `EVAL_HOOKS_ENABLED` | `true` on the submitted deployment |
| `REMINDER_AFTER_MINUTES`, `QUIET_HOURS` | Contact rules |
| `MAX_ACTIVE_CONVERSATIONS` | Demo limit |

---

## If time runs short, cut in this order

1. Voice call
2. Brand config
3. Webhook (polling already covers it)
4. Extra console filters
5. Chat screen polish

**Never cut:** the lost-response test, masking, STOP, the eval endpoints or the discovery note.