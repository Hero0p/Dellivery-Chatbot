# Dellivery NDR rescue agent

When a cash-on-delivery attempt fails (an NDR, non-delivery report), this agent messages the customer on chat in their language: English, Hinglish, Hindi or Tamil. It agrees a fix with them: a new delivery slot, a corrected address, paying online, or a return. Then it writes that outcome back to Dellivery's transport system (TMS) exactly once. The NDR desk can see every conversation and take any of them over.

## Status

Work in progress. Phase 0 of [docs/plan.md](docs/plan.md) is done: a live skeleton, and what the TMS sandbox really does.

- **Live:** https://customer-chatbot-minimizing-rto-production.up.railway.app (health check at `/health`)
- How to set up, run and deploy: [docs/instructions.md](docs/instructions.md)
- What the TMS really does: [docs/tms_notes.md](docs/tms_notes.md)

Eval results will be added as later phases land.

## How it is built

- **Code decides, the LLM only extracts.** Gemini turns a masked customer message into JSON. Code validates it, picks the reply from templates and writes to the TMS.
- **No customer data reaches the LLM.** Phone numbers, addresses and names are parsed or masked locally first.
- **No double bookings.** Every TMS write is saved with its idempotency key before it is sent, and every retry reuses that key.
- **STOP is final.** An opt-out is honoured at once, and that customer gets no more messages.

Stack: Python 3.12, FastAPI, Postgres, Gemini Flash-Lite, and React for the customer chat and the ops console. It runs as one container on Railway.

## Data

The client's data pack and any real TMS responses are not in this repository.
