# Dellivery NDR rescue agent

When a cash-on-delivery attempt fails (an NDR, non-delivery report), this agent messages the customer on chat in their language: English, Hinglish, Hindi or Tamil. It agrees a fix with them: a new delivery slot, a corrected address, paying online, or a return. Then it writes that outcome back to Dellivery's transport system (TMS) exactly once. The NDR desk sees every conversation in an ops console and can take any of them over.

- **Live:** https://customer-chatbot-minimizing-rto-production.up.railway.app (health check at `/health`)
- **Ops console:** `/ops` on the live app. It has no login, because the submission has no place for a password, and it shows sandbox data only.
- **Try it as a customer:** in the console, open **Demo: create a test shipment**, press **Create and open**, then **Open the customer's chat**, on a phone if you like.
- **Evaluator endpoints:** `POST /api/eval/conversations` with `{"awb", "tms_api_key"}`, then `POST /api/eval/conversations/{id}/messages` with `{"text"}`.

## Test logins

None are needed.
- **Ops console:** open `/ops` on the live app. There is no login (see Known limits).
- **Customer chat:** in the console, create a demo shipment and press **Open the customer's chat**. A chat's long random link is all a customer needs.
- **Voice call:** on a customer chat, press **Talk to our AI agent** and allow the microphone.
- **Evaluator endpoints:** bring your own TMS sandbox key. Make one with `POST <TMS_BASE_URL>/v1/sandbox/tenants`, create an NDR with `POST /v1/sandbox/ndr`, then start a conversation with its AWB and your key.

## Feature status

Phases 0 to 9 of [docs/plan.md](docs/plan.md) are built, and the voice call from Phase 10, the bonus.

| Feature | Status |
|---|---|
| Chat agent in English, Hinglish, Hindi and Tamil, for all five NDR reasons | Live |
| Write-back to the TMS: re-attempt, address, prepaid, return, opt-out, each exactly once | Live |
| Background job: poll the feed, open chats, one reminder, then the desk; retry pending writes | Live |
| Ops console: list and filters, takeover, desk replies and bookings, hand back, review flags, metrics | Live, no login |
| Brand settings: tone, languages, allowed actions | Live, with two demo brands |
| Evaluator endpoints | Live (`EVAL_HOOKS_ENABLED=true`) |
| Voice call with an AI agent in the browser (bonus) | Live (`VOICE_ENABLED=true`); off by default ([step 19](docs/instructions.md)) |
| Calling a phone number, and sending the chat link by SMS or WhatsApp | Not built |
| Native Hindi and Tamil speakers reading every template ([docs/template_review.md](docs/template_review.md)) | Open: needs people |
| Backup demo video | Open |

## How it works

```
                      poll the feed, new NDRs first
   Dellivery TMS  ─────────────────────────────────►  background job (src/jobs.py)
   (sandbox)                                            opens chats, one reminder, then the desk,
      ▲                                                 retries writes left pending
      │ write once, with a saved                           │
      │ idempotency key, after a clear yes                 ▼
   tms_client.py  ◄──────────────────────  handle_message()  (src/conversation.py)
   rate limit per key,                       1. lock the chat, save the message
   retries, lost responses                   2. STOP first, then abuse
                                             3. dates, slots, pincode and address read locally
   customer's phone ── /chat/<token> ──►     4. still unclear: mask, then Gemini returns JSON only
   evaluators ──────── /api/eval/* ────►     5. state machine, brand rules, checks, summary
                                             6. reply from a template, in the customer's language
                                                           │
                                                           ▼
                                        Postgres ──► ops console /ops: takeover, desk bookings,
                                                     review flags, metrics
```

The same system, as I sketched it by hand: the workflow on the left, the path of one customer message on the right.

<p>
  <img src="docs/images/Screenshot_2026-12-27-15-01-20-409_com.miui.creation-edit.jpg" alt="Hand-drawn sketch of the workflow: the background job (jobs.py) polls the TMS sandbox for NDRs, opens chats, sends one reminder and retries pending writes; handle_message() in conversation.py applies the rules and constraints and saves to Postgres; tms_client.py handles the rate limit, retries and lost responses, and writes to the TMS once with a saved idempotency key" width="54%">
  <img src="docs/images/Screenshot_2026-12-27-15-19-20-656_com.miui.creation.jpg" alt="Hand-drawn sketch of the request path: the customer sends a message to main.py, the service entry point, which opens the database (db.py), hands the message to the conversation handler (conversation.py) and schedules outreach through the proactive jobs (jobs.py), which start proactive chats; the handler saves the conversation and resolves the delivery" width="44%">
</p>

The rules that never break:
- **Code decides, the LLM only extracts.** Gemini turns a masked message into JSON. Code validates it, picks the reply from templates and writes to the TMS. Gemini never writes text a customer sees.
- **No customer data reaches the LLM or the logs.** Phone numbers, addresses, names, UPI ids and chat links are parsed or masked locally first, and an answer to an address question never goes to Gemini at all.
- **No write without a clear yes** to the summary just shown, and **no double bookings**: every write is saved with its idempotency key before it is sent, and every retry reuses it.
- **"Done" only once the TMS confirms.** If it does not answer, the bot says the team will confirm, and the job retries.
- **No promises** of a refund, discount or free delivery, from the bot or from the desk.
- **STOP is final**: acted on first, in every state, and that customer gets nothing more.
- **A booking comes before ending a chat.** A rude customer who still names a day, gives an address or asks to pay online is answered, and the chat is flagged for the desk to read. Only abuse with nothing else in it ends the chat.

Stack: Python 3.12, FastAPI, Postgres with plain SQL, Gemini Flash-Lite, and one React app for the customer chat and the ops console. It runs as one container on Railway. No agent framework: the state machine is plain code in one file, so it can be read top to bottom.

## Brand settings

Each brand's tone, languages and allowed actions come from the `brand_config` table ([scripts/brands.sql](scripts/brands.sql)). A brand with no row gets the defaults: friendly, all four languages, every action. The bot never offers an action its brand does not allow; if the customer asks for one, the chat goes to the desk, which may still book anything. Two demo brands behave differently. These are our demo values, not the client's:

| The same customer | Lenskart Lite: formal, no Tamil, no returns by the bot | Sugar Cosmetics: friendly, all languages, cash only |
|---|---|---|
| Opening, cash not ready | "Dear Asha, ... Would you like to pay online instead? Or tell us a day to come again with cash." | "Hi Asha, ... When should we come again with the cash? We can come ..." |
| "Can I pay online?" | "Please confirm: Pay online instead of cash" | "Sure. Someone from our team will contact you." The desk gets the chat. |
| Refused at the door: "I don't want it" | "Certainly. A member of our team will contact you." The desk gets the chat. | "Please confirm: Return the order to the seller" |
| Writes in Tamil | answered in English | answered in Tamil |

The sandbox gives every NDR it creates the brand Wakefit, so to see these live, pick the brand in the console's demo panel: it opens an NDR of that brand from the TMS feed.

## Eval results

`python -m evals.run_samples` replays each conversation against a fake TMS and checks what the TMS holds afterwards: the right booking, address or payment change, and nothing else. Last run 2026-12-26:

| Set | Gemini off | Gemini on | LLM cost per rescued shipment |
|---|---|---|---|
| Client's 300 samples | 300 of 300 | 300 of 300 | ₹0.028 ($0.00031) |
| Our 74 hard cases | 74 of 74 | 74 of 74 | ₹0.023 ($0.00027) |

On 2026-12-27, with 4 more hard cases for customers who are away or outside the service area: 300 of 300 and 78 of 78 with Gemini off. Not run again with Gemini on.

In every run: 0 double bookings, 0 bookings the customer did not agree to, 0 replies with promise words, 0 messages after STOP. "Rescued" means a re-attempt confirmed in the TMS. The cost is Gemini alone; real use would add WhatsApp and staff costs. Gemini was called for 18% of sample messages: the local rules settle the rest.

`python -m evals.run_live <url>` plays the same cases against the deployed app and the real TMS sandbox, through the evaluator endpoints. Last run, Sunday 27 Dec 2026 at 00:01 IST, against the live app as deployed from commit 9e7d49c (before the brand settings and the H49 fix), with its own Gemini setting:

| Set | Passed | Skipped, and why |
|---|---|---|
| Client's 300 samples | 265 of 265 | 35: 21 where the customer never replies, since eval chats get no reminders; 14 that name today or a weekday, which the real clock cannot replay |
| Our 74 hard cases | 55 of 55 | 19: 9 that need the eval's fixed day, 9 brand cases, since the sandbox makes only Wakefit NDRs, and 1 that names a weekday |

Again 0 double bookings, 0 bookings the customer did not agree to, 0 promise words and 0 messages after STOP. The run took 8 minutes; the sandbox's occasional 500s were retried and every one recovered.

What the numbers do not show:
- The samples are not a blind test. The local rules were written against them, and they hold only 130 distinct scripts.
- The hard cases cover what the samples lack: Sunday, today and more than 3 days ahead, an unserviceable pincode, changes of mind, two asks in one message, a reason that differs from the courier's, addresses in Hindi and Tamil script, a language switch, discount tricks, rude customers who still want the parcel, and the two demo brands. The first 56 were written before any fix. The first runs found 6 bugs, and a later run with Gemini on found one more: Gemini sometimes called a refund demand off topic, so the bot did not say it cannot promise one. Each is now fixed with a test.
- The fake TMS answers like the sandbox did when we tested it ([docs/tms_notes.md](docs/tms_notes.md)), not like the real one under load. Retries and lost responses are covered by `tests/test_writes.py`.

## Run it yourself

You need Python 3.12, Node 22, PostgreSQL 17, and the TMS sandbox address from the client pack. Commands are for macOS or Linux; [docs/instructions.md](docs/instructions.md) has the Windows ones and what each command should print.

1. Install:
   ```bash
   python3.12 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   ```
2. In `.env`, set `TMS_BASE_URL` to the sandbox address in the problem statement. Make your own sandbox key there (a key from another sandbox address does not work) and put its `api_key` in `.env` as `TMS_API_KEY`:
   ```bash
   curl -X POST "<TMS_BASE_URL>/v1/sandbox/tenants" -H "Content-Type: application/json" -d '{"name":"ndr-agent-dev"}'
   ```
3. Make a database with `psql -U postgres -c "CREATE DATABASE dellivery_ndr"`, then fill in `.env`:
   - `OWNER_DATABASE_URL`: `postgresql://postgres:<postgres password>@localhost:5432/dellivery_ndr`
   - `DATABASE_URL`: `postgresql://ndr_app:<a new password>@localhost:5432/dellivery_ndr`
   - `TEST_DATABASE_URL`: `postgresql://postgres:<postgres password>@localhost:5432/postgres`
   - `KEY_ENCRYPTION_SECRET`: the output of `python -c "import secrets; print(secrets.token_urlsafe(32))"`
   - `OPS_CONTACT`: the contact shown to customers. `EVAL_HOOKS_ENABLED=true` to turn on `/api/eval/*`.
   - `GEMINI_API_KEY` and `GEMINI_MODEL` are optional. Without them the app runs on its local rules and keyword fallback.

   Then create the tables, the limited `ndr_app` role and the brand settings:
   ```bash
   python -m scripts.setup_db
   ```
   Expected: `Tables and role ready. The app logs in as ndr_app.`
4. Test: `pytest -q`. Expected: every test passes. Without the client's data pack in `client/`, the two tests that need it are skipped. No test calls the real TMS or Gemini.
5. Build the React app and start everything on one URL:
   ```bash
   (cd frontend && npm ci && npm run build)
   uvicorn src.main:app
   ```
   Open http://127.0.0.1:8000/ops and use the demo panel as above. The background job starts with the app: on a new key it first stores the 2,000-NDR feed, which takes about 2.5 minutes.
6. Evals: `python -m evals.run_samples` (add `--gemini` to use Gemini), and `python -m evals.run_live <url>` against a deployed app.

Deploying to Railway: [docs/instructions.md](docs/instructions.md), step 12. GitHub Actions runs `pytest` and the React build on every push ([.github/workflows/tests.yml](.github/workflows/tests.yml)).

## Known limits

- **Web chat, not WhatsApp.** The customer's link would be sent by SMS or WhatsApp; that sending is not built. Proactive messages and reminders are stored and shown in the chat and the console.
- **One process.** The background job and the per-chat locks live in one container with one replica. A second copy would not double-book, because the idempotency keys are in Postgres, but only one copy runs the job.
- **Local address parsing.** Addresses are read by rules, not by Gemini, to keep them away from the LLM. Unusual layouts make the bot ask for each part in turn.
- **No login on the console.** Anyone with the link can read the chats, take one over and book through the desk. That is acceptable only because every shipment is a sandbox one; a real deployment needs the client's single sign-on in front of `/ops`.
- **Templates are not yet checked by native speakers** of Hindi and Tamil.
- **Brand settings are demo values.** The real ones must come from Dellivery and each brand.
- **The sandbox, not production.** Every created sandbox NDR has the same customer and brand, and during one afternoon (2026-12-26) the sandbox refused every write. The bot then left bookings pending and the job retried them. Dellivery then moved the sandbox to a new address, where old keys do not work ([docs/tms_notes.md](docs/tms_notes.md)).
- **Evaluator conversations get no reminders**, as the eval contract does not ask for them. Reminders run only for chats the job opens.

## AI usage log

I built this with Claude Code, Anthropic's coding agent, in VS Code: three sessions and 60 prompts from 22 to 27 Dec 2026. Claude Code wrote nearly all of the code, tests, evals and documents, and ran the checks. I set the rules it had to work inside (`CLAUDE.md`) and the plan, phase by phase (`docs/plan.md`); moved on one phase at a time; made every commit and push; deployed on Railway; used the live app myself; and made the product decisions:
- answer a rude customer who still names a day instead of ending the chat, and flag it for review;
- treat the sandbox outage as normal client work: record it, retry later, report it to Dellivery;
- hand a chat to a person in a few named cases, and keep review flags rare;
- build the bonus voice call on Gemini Live in the browser, as the one agreed exception to "the LLM never writes customer-facing text";
- remove the console login, because the submission has no field for a password.

I also corrected the agent: it committed without my permission, it over-built more than once, and it ended a chat it should have kept. Its work was checked by 557 tests with a fake TMS that fails on purpose, by CI on every push, by evals locally and against the live app, by a restart in the middle of chats, a log search and a fresh setup from this README, and by searching every commit for keys and client data. Where each decision came from, and the prompts in order: [docs/ai_usage.md](docs/ai_usage.md).

Gemini is also part of the product: Flash-Lite reads masked messages into JSON, and Gemini Live runs the voice call ([ARCHITECTURE.md](ARCHITECTURE.md), section 6).

## Documents

- How it is built: the diagrams, the data model and the trade-offs: [ARCHITECTURE.md](ARCHITECTURE.md)
- How AI was used to build it: [docs/ai_usage.md](docs/ai_usage.md)

- The problem, users, metrics, risks and open questions: [docs/discovery.md](docs/discovery.md)
- The plan, phase by phase: [docs/plan.md](docs/plan.md)
- Every command, with what it should print: [docs/instructions.md](docs/instructions.md)
- What the TMS really does: [docs/tms_notes.md](docs/tms_notes.md)
- For the walkthrough: [docs/walkthrough.md](docs/walkthrough.md)

## Data

The client's data pack and any real TMS responses are not in this repository.
