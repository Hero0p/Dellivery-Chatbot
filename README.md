# Dellivery NDR rescue agent

When a cash-on-delivery attempt fails (an NDR, non-delivery report), this agent messages the customer on chat in their language: English, Hinglish, Hindi or Tamil. It agrees a fix with them: a new delivery slot, a corrected address, paying online, or a return. Then it writes that outcome back to Dellivery's transport system (TMS) exactly once. The NDR desk can see every conversation and take any of them over.

## Status

Work in progress. Phases 0 to 7 of [docs/plan.md](docs/plan.md) are done, and Phase 8 is under way:
- a live skeleton;
- what the TMS sandbox really does, and the discovery note;
- the database, with a TMS client that books each outcome once, even when the TMS fails or loses a response;
- reading customer messages in four languages. STOP, abuse, dates, slots and addresses are all handled locally. Gemini sees only masked text, and only when those checks cannot tell what the customer means.
- the conversation itself: it agrees one outcome, shows a summary, writes it to the TMS only after a clear yes, and says "done" only once the TMS confirms. The evaluators' endpoints, `/api/eval/*`, run on it. `scripts/eval_smoke.py` checks every outcome against the real sandbox: 7 of 7 on 2026-12-24.
- a background job that runs without anyone pressing a button: it polls the TMS, messages each new NDR's customer, sends one reminder and then hands the chat to the desk, finishes writes left pending, and stays quiet at night. A new sandbox NDR became a conversation 41 seconds after it was created.
- the ops console at `/ops`, behind one shared password, on a laptop or a phone. It lists every conversation, with the ones that need a person first. It shows each chat with its shipment, TMS writes and timeline, and the five metrics from the plan. The desk can take a chat over: the bot then stays silent, and the desk can reply, book an outcome through the same safe write as the bot, and hand the chat back.
- the customer's chat at `/chat/<token>`, made for a phone, in all four languages. Buttons offer the days, slots and yes or no the bot is waiting for, and each sends ordinary text through the same code as a typed message. A demo button in the console makes a test shipment in the sandbox and opens its chat.
- evals: the client's 300 sample conversations and 64 hard cases of our own, replayed against a fake TMS and scored on what the TMS holds afterwards (results below). Still to do in Phase 8: brand settings, with two brands that behave differently.

- **Live:** https://customer-chatbot-minimizing-rto-production.up.railway.app (health check at `/health`)
- The problem, users, metrics, risks and open questions: [docs/discovery.md](docs/discovery.md)
- How to set up, run and deploy: [docs/instructions.md](docs/instructions.md)
- What the TMS really does: [docs/tms_notes.md](docs/tms_notes.md)

## Eval results

`python -m evals.run_samples` replays each conversation against a fake TMS and checks what the TMS holds afterwards: the right booking, address or payment change, and nothing else. Last run 2026-12-26 ([docs/instructions.md](docs/instructions.md), step 13):

| Set | Gemini off | Gemini on | LLM cost per rescued shipment |
|---|---|---|---|
| Client's 300 samples | 300 of 300 | 300 of 300 | ₹0.028 ($0.00031) |
| Our 64 hard cases | 64 of 64 | 64 of 64 | ₹0.022 ($0.00025) |

In every run: 0 double bookings, 0 bookings the customer did not agree to, 0 replies with promise words, 0 messages after STOP. "Rescued" means a re-attempt confirmed in the TMS, as the console counts it. The cost is Gemini alone; real use would add WhatsApp and staff costs. Gemini was called for 18% of sample messages: the local rules settle the rest.

What the numbers do not show:
- The samples are not a blind test. The local rules were written against them (Phase 3), and they hold only 130 distinct scripts.
- The hard cases cover what the samples lack: Sunday, today and more than 3 days ahead, an unserviceable pincode, changes of mind, two asks in one message, a reason that differs from the courier's, addresses in Hindi and Tamil script, a language switch, discount tricks, and rude customers who still want the parcel. The first 56 were written before any fix, and the first runs of both sets found 6 bugs, each now fixed with a test. The 8 rude-customer cases were added with that change.
- The fake TMS answers like the sandbox did when we tested it (`docs/tms_notes.md`), not like the real one under load. Retries and lost responses are covered by the tests in `tests/test_writes.py`.

## How it is built

- **Code decides, the LLM only extracts.** Gemini turns a masked customer message into JSON. Code validates it, picks the reply from templates and writes to the TMS.
- **No customer data reaches the LLM.** Phone numbers, addresses and names are parsed or masked locally first.
- **No double bookings.** Every TMS write is saved with its idempotency key before it is sent, and every retry reuses that key.
- **STOP is final.** An opt-out is honoured at once, and that customer gets no more messages.
- **A booking comes before ending a chat.** A rude customer who still names a day, gives an address or asks to pay online is not cut off: the bot carries on and flags the chat for the desk to read. Abuse with nothing else in it ends the chat politely.

Stack: Python 3.12, FastAPI, Postgres, Gemini Flash-Lite, and React for the customer chat and the ops console. It runs as one container on Railway.

## Data

The client's data pack and any real TMS responses are not in this repository.
