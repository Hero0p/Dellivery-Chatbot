# CLAUDE.md

Dellivery NDR rescue agent. When a cash-on-delivery attempt fails, we message the customer in their language, agree a fix, and write it back to Dellivery's transport system (TMS) exactly once.

Work in the style of a Forward Deployed Engineer: a small, working system on top of the client's existing API, readable top to bottom, easy to demo.

- The plan is in `docs/plan.md`. Work on one phase at a time and do not start the next until its "Done when" list passes.
- Style reference, for file layout and section headers only: https://github.com/nimowhyca/cold-chain-logistics-FDE-Project. Its stack (Streamlit, agent graph, RAG) does not apply here.

## Rules that must never break

1. **The LLM only extracts.** It turns a masked message into JSON. Code decides, validates, writes to the TMS and picks the reply. The LLM never calls the TMS and never writes customer-facing text. **One exception, agreed on 2026-12-27: on a voice call Gemini Live words its own speech.** It still books nothing: its function calls go through `conversation.voice_action()`, which needs a summary and the customer's own yes.
2. **No write without a clear yes** to a confirmation we just showed. Opt-out is the one exception: act on it at once.
3. **No double booking.** Save the write and its idempotency key in Postgres, commit, then call the TMS. Every retry reuses the saved key.
4. **Never say "done" before the TMS confirms.** If retries run out, say the team will confirm, and leave the write pending.
5. **Never promise** a refund, discount or free delivery.
6. **STOP is final.** Check it before anything else, call the opt-out endpoint, confirm once, then send nothing more.
7. **No phone number, address or customer name reaches Gemini or the logs.** Parse addresses locally. If unsure whether text contains an address, do not send it. On a voice call Gemini hears whatever the customer says, so the prompt holds nothing personal, the screen asks them not to say it, and addresses are typed in the chat. Voice stays off (`VOICE_ENABLED`) for real customers until legal agrees.
8. **Never log or return a TMS key.**

## Stack

| Part | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, Pydantic, httpx |
| Database | Postgres through `psycopg` with plain SQL. No ORM |
| LLM | Gemini Flash-Lite with JSON output, paid tier. Model name comes from `GEMINI_MODEL` |
| Frontend | React, Vite, Tailwind. One app: `/chat/:token` and `/ops` |
| Tests | pytest with a fake TMS |
| Hosting | One Docker container and Postgres on Railway |

Do not add LangGraph, LangChain, a vector database, Streamlit, Redis, Celery or an ORM. If one seems necessary, ask first and explain why.

## Layout

```
src/main.py           FastAPI app: chat, ops and eval routes; serves the built React app
src/jobs.py           background loop: poll NDRs, send reminders, retry pending writes
src/conversation.py   handle_message() and the state machine
src/extract.py        Gemini call, plus the keyword fallback
src/parsing.py        dates, slots, pincodes and addresses, all local
src/voice.py          the Gemini Live call: prompt, functions, browser token, the check for a spoken yes
src/safety.py         masking, STOP, abuse, promise guard
src/replies.py        picks a template by language and the brand's tone
src/tms_client.py     every TMS call: rate limit, retries, paging, idempotency
src/db.py             one connection pool and the SQL functions
src/prompts/          prompts as .txt files
src/templates/        replies as JSON: en, hinglish, hi, ta
frontend/             React app
scripts/              schema.sql, roles.sql, brands.sql, setup_db.py, enquiry.py, eval_smoke.py,
                      scan_logs.py, template_sheet.py
evals/                sample replay, live replay and our own hard cases
tests/                pytest and the fake TMS
docs/                 discovery.md, plan.md, instructions.md, tms_notes.md, walkthrough.md, ai_usage.md,
                      template_review.md (made by scripts/template_sheet.py)
ARCHITECTURE.md       diagrams, data model and trade-offs. Update it when any of them change
.github/workflows/    pytest and the React build on every push
```

- Imports go one way: `main` and `jobs` -> `conversation` -> everything else. `tms_client`, `parsing` and `safety` never import `conversation`.
- No `utils/`, `core/`, `services/` or base classes until there is a real need.

## One entry point

`handle_message(conversation_id, text)` holds all behaviour. The React chat and the eval endpoints both call it. Never put logic in a route that the other route would miss.

Order inside it:

1. Lock the conversation and save the message
2. Return if it is opted out. If a human has it, act only on STOP and otherwise stay silent. If it was closed after abuse, answer only a STOP or a request for a delivery, which reopens it and flags it for review
3. STOP check, then abuse check
4. Parse dates, pincode and address locally
5. If the intent is still unclear, mask the text and call Gemini
6. Move the state machine and validate
7. On a confirmed yes, write to the TMS
8. Save and return the reply

States: `OPENED`, `COLLECTING`, `CONFIRMING`, `WRITING`, `DONE`. Exits: `OPTED_OUT`, `CLOSED`, `HUMAN`.

## Eval contract (do not change)

- `POST /api/eval/conversations` with `{"awb", "tms_api_key"}` returns `{"conversation_id", "messages": [{"text"}]}`
- `POST /api/eval/conversations/{id}/messages` with `{"text"}` returns `{"messages": [{"text"}]}`, only after any TMS write has finished
- Both exist only when `EVAL_HOOKS_ENABLED=true`
- Fetch the one shipment with `?awb=`. Never page the whole feed here, because it burns the caller's rate limit
- Quiet hours never apply to these endpoints

## TMS client

- 30 requests a minute **per key**. Keep one limiter per key, and obey `Retry-After` on 429.
- Retry timeouts, connection errors, 429 and 5xx, with exponential backoff and jitter. Do not retry other 4xx.
- A timeout on a write means "unknown", not "failed". Retry with the same key, then check the shipment timeline.
- Follow `next_page` until it is null.
- Idempotency key: a hash of tenant, AWB, action, payload and decision number. A real change of mind is a new decision. A repeated "yes" is not.
- Check the pincode endpoint before every address write.
- The webhook may drop events, so polling is the source of truth.
- Undocumented behaviour goes in `docs/tms_notes.md` once we have seen it. Never guess it in code.

## Business rules

- Re-attempts: today to 3 days ahead in IST, never Sunday, slot is morning, afternoon or evening. Do not offer a slot that has already passed today.
- Test "day after tomorrow" before "tomorrow", in every language.
- "Stop wasting my time" is abuse. "stop bhejna band karo" is an opt-out.
- The courier's reason and `preferred_language` are only hints. Follow what the customer says and the language they write in.
- One reminder, then hand over to ops. No proactive messages during quiet hours.
- Hand over to the desk when the customer is away on every day we can book, asks which areas we serve, or gives two answers in a row the bot cannot use. A TMS failure is not a failed answer.
- A number that counts time ("3 days", "2 baje") is never a house number.
- On refusal, confirm once and mark RTO.
- A confirmed booking comes before ending a chat. Close politely with the ops contact and no write only when the customer wants nothing but to insult us. A rude message that still asks for the parcel, or names a day or time, is answered.
- Flag a chat for the desk to review only when it was rude, Gemini was unsure, or it reopened after a close. Keep flags rare.
- Each brand's tone, languages and allowed actions come from `brand_config`. A brand with no row gets the defaults. The bot never offers an action its brand does not allow, and hands a request for one to the desk.
- Scope opt-outs by tenant and phone number, not by AWB.
- A confirmed RTO is final: no TMS writes after it, even though the TMS would accept them.
- An address or prepaid update books no re-attempt, so ask for a slot as well. Write the re-attempt last, because it closes the NDR.

## Python style

- Split files into numbered sections, in the order things run:

```python
# ==========================================
# 1. SETUP
# ==========================================
```

- Plain functions. Classes only for Pydantic models, enums and `TypedDict`.
- Type hints on every function. Descriptive `snake_case` names, `UPPER_CASE` settings.
- Comments explain why. Short docstrings.
- Use ordinary `def` routes and synchronous clients. FastAPI runs them in threads, so do not mix in `async`.
- Store times in UTC. Do date rules in `Asia/Kolkata`. Pass `now` in as an argument so tests can fix it.
- Scripts may use `print()`. The app uses standard `logging`, always through the masking filter.
- Never swallow an error. Never show an internal error to a customer or in an API response.

## Database

- All setup is in `scripts/*.sql` and is safe to re-run.
- The app logs in as `ndr_app`, which cannot change the schema or update or delete rows in `timeline_events`. The owner role is used only for setup.
- Uniqueness is enforced by constraints: one conversation per NDR and one row per idempotency key.
- Keep the raw NDR as JSONB beside the columns we use.
- Bound parameters only.
- Do not hold a transaction open during a TMS or Gemini call.
- Encrypt stored TMS keys with `KEY_ENCRYPTION_SECRET`, and look them up by hash.

## Configuration

- Settings live in `.env`. Commit `.env.example` with placeholders.
- Fail at startup with a clear message if a required setting is missing.
- If Gemini is down or `GEMINI_API_KEY` is empty, use the keyword fallback. The app must still work.
- The repo is public. Never commit keys, passwords, the client's data pack or real API responses.

## Frontend

- Display only. No business rules in React.
- Poll every 2 to 3 seconds. No WebSockets to our server. A voice call uses one, from the browser straight to Gemini Live.
- Build into static files that FastAPI serves, so there is one URL and no CORS setup.
- `/ops` has no login, by the user's decision on 2026-12-27: the submission has no place for a password, and the console shows sandbox data only. `/chat/:token` uses a long random token and shows only that conversation.

## Testing

- Write the test in the same change as the code.
- The fake TMS must be able to return 500s and 429s, and to **apply a write and then lose the response**.
- Tests never call the real TMS or Gemini.
- Every bug gets a test first.
- Run `pytest -q` before calling any task finished, and report the real result.

## Working with me

- For a bug, explain what is wrong and why first, then suggest a small fix. Do not rewrite whole files.
- Say when something is untested or assumed.
- Update `docs/instructions.md` in the same change as the code: commands to run and the expected result.
- Pin exact versions in `requirements.txt` and list every package we import.
- One small commit or more per phase, with a message saying what was added.