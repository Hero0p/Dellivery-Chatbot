# Instructions

The commands to set up, run and test the project, and what each one should print. This file is updated in the same change as the code.

You need Python 3.12, Node 22 and git. Run every command from the project root (`Dellivery Chatbot/`) unless it says otherwise.

## 1. Create the virtual environment and install

Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS / Linux:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Expected: `python --version` prints `Python 3.12.x`. In VS Code, pick `.venv` as the interpreter, or the editor will flag every import as missing.

## 2. Local settings and a sandbox key

Copy the settings file, then set `TMS_BASE_URL` in `.env` to the sandbox address in the client pack README. Then create your own key, replacing `<TMS_BASE_URL>`.

Windows (PowerShell):

```powershell
copy .env.example .env
Invoke-RestMethod -Method Post -Uri "<TMS_BASE_URL>/v1/sandbox/tenants" -ContentType "application/json" -Body '{"name":"ndr-agent-dev"}'
```

macOS / Linux:

```bash
cp .env.example .env
curl -X POST "<TMS_BASE_URL>/v1/sandbox/tenants" -H "Content-Type: application/json" -d '{"name":"ndr-agent-dev"}'
```

Expected: `tenant_id`, `api_key` and `ndr_events: 2000`. Put the `api_key` in `.env` as `TMS_API_KEY`. Never paste it anywhere else. Every key gets its own copy of the 2,000 NDR events.

The app, the scripts and the tests all read `.env`.

## 3. Set up Postgres

Install PostgreSQL 17. On Windows, use the installer from https://www.postgresql.org/download/windows/. On macOS, `brew install postgresql@17`. Remember the password you give the `postgres` user.

Create the database. Windows (PowerShell):

```powershell
& "C:\Program Files\PostgreSQL\17\bin\psql.exe" -U postgres -c "CREATE DATABASE dellivery_ndr"
```

macOS / Linux:

```bash
psql -U postgres -c "CREATE DATABASE dellivery_ndr"
```

Then fill in four settings in `.env`. Use only letters and digits in the passwords, or they must be URL-encoded.

| Setting | Value |
|---|---|
| `OWNER_DATABASE_URL` | `postgresql://postgres:<postgres password>@localhost:5432/dellivery_ndr` |
| `DATABASE_URL` | `postgresql://ndr_app:<a new password>@localhost:5432/dellivery_ndr` |
| `TEST_DATABASE_URL` | `postgresql://postgres:<postgres password>@localhost:5432/postgres` |
| `KEY_ENCRYPTION_SECRET` | the output of `python -c "import secrets; print(secrets.token_urlsafe(32))"` |

Create the tables and the `ndr_app` role, and give the role the password from `DATABASE_URL`:

```bash
python -m scripts.setup_db
```

Expected: `Tables and role ready. The app logs in as ndr_app.` Running it again changes nothing and prints the same line. `ndr_app` can read, add and update rows, but cannot delete rows, change the schema, or change the timeline.

## 4. Run the tests

```bash
pytest -q
```

Expected: `321 passed, 1 warning`. The warning is Starlette's `StarletteDeprecationWarning` saying its test client wants `httpx2` instead of `httpx`. It is known and harmless for now.

Without `TEST_DATABASE_URL` you get `218 passed, 103 skipped`. The skipped tests need a Postgres server where they may create and drop a database called `ndr_test`.

Without the client data pack in `client/`, as in a fresh clone, `tests/test_samples.py` is skipped too: `212 passed, 104 skipped` with no database.

No test calls the real TMS or Gemini. They use the fake TMS in `tests/fake_tms.py` and the fake Gemini in `tests/conftest.py`, and any other call fails the test.

## 5. Build the React app and run everything on one URL

The app needs four settings in `.env`: `DATABASE_URL`, `KEY_ENCRYPTION_SECRET`, `TMS_BASE_URL` and `OPS_CONTACT` (the contact shown to a customer when a chat is closed for abuse or a return is already final). Without one, it stops at startup with `RuntimeError: Missing settings: ...`, naming each one that is missing.

```bash
cd frontend
npm ci
npm run build
cd ..
uvicorn src.main:app --reload
```

Expected:
- http://127.0.0.1:8000/health shows `{"status":"ok"}`.
- http://127.0.0.1:8000/, `/ops` and `/chat/anything` show the "Dellivery NDR rescue" placeholder page.
- http://127.0.0.1:8000/api/anything returns `404`.

Without the build, `/health` still works and the pages return `404`. The log shows `Started. Eval hooks are off. Polling is off, because TMS_API_KEY is not set` (or `on`), then `This process runs the background jobs.` Every log line, uvicorn's too, goes through the masking filter, so long numbers show as `<number>`, even the client's port.

To work on the frontend with live reload, keep uvicorn running and run `npm run dev` in `frontend/`. Open http://localhost:5173. Vite forwards `/api` and `/health` to port 8000.

## 6. Ask the TMS the Phase 0 questions

```bash
python scripts/enquiry.py
```

Expected: it takes about a minute and a half. It prints the sections Q10, Q6, Q1, Q2, Q3-Q5, Q7 and Q8, and the answers match `docs/tms_notes.md`. A few `500 (Retry-After: none), retrying` lines are normal, because the sandbox is flaky. Write anything new into `docs/tms_notes.md`. To keep the output, redirect it into the gitignored folder: `python scripts/enquiry.py > data/raw/enquiry.txt`.

## 7. Load every NDR into Postgres

```bash
python -m scripts.load_ndrs
```

Expected, after about a minute:

```
open: 2009 NDRs from the TMS, 2009 new in Postgres
closed: 7 NDRs from the TMS, 7 new in Postgres
2016 NDRs stored for this key, in 65 seconds
```

That is the 2,000 seeded events plus those `scripts/enquiry.py` created, so your numbers grow each time you run the enquiry. Run it again and both lines say `0 new`. A few `500 on try 1` lines are normal. If you start a second run within a minute of the first, expect a `429, Retry-After 22.0` line: the TMS counts the limit per key across both runs, and the client waits as asked.

## 8. Check message understanding, and turn on Gemini

Measure the local rules on the client's 300 sample conversations (needs `client/`):

```bash
pytest -q tests/test_samples.py
```

Expected: `6 passed`. Gemini is off in tests, so this is the keyword fallback alone, the floor the app keeps when Gemini is down. The tests check that:
- the first message gets the right intent at least 95% of the time (today 279 of 279);
- every opt-out is caught, and nothing else counts as one;
- the day, slot and address parts match the expected answers;
- nothing that could reach Gemini still holds a phone number, an address or a customer name, over every message of all 300 samples.

The rules were written while reading these samples, so expect lower accuracy on new wording. Our own hard cases come in Phase 5.

To turn on Gemini, create an API key in Google AI Studio on a paid project, then set it in `.env`:

| Setting | Value |
|---|---|
| `GEMINI_API_KEY` | the key |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` |

Then send it one message that the local rules cannot settle:

```bash
python -c "from dotenv import load_dotenv; load_dotenv(); from src import extract; print(extract.understand('Can the delivery boy come when my brother is around?'))"
```

Expected: `'source': 'gemini'` and `input_tokens` above 0. If it says `'source': 'keywords'`, a warning line above it says why, such as `Gemini answered 400`.

First real run, 2026-12-24 with `gemini-3.5-flash-lite`: `'source': 'gemini'`, intent `reschedule`, 647 input and 23 output tokens, about 0.02 rupees.

## 9. Talk to the bot through the eval endpoints

These are the two endpoints the client's evaluators call. Turn them on in `.env` with `EVAL_HOOKS_ENABLED=true`, then start the app as in step 5. Each call brings its own TMS key, so the app's own `TMS_API_KEY` is not used here.

Make a fresh NDR on your key, start a conversation for it, and answer it. Windows (PowerShell):

```powershell
$key = "<your TMS_API_KEY>"
$ndr = Invoke-RestMethod -Method Post -Uri "<TMS_BASE_URL>/v1/sandbox/ndr" -Headers @{Authorization = "Bearer $key"} -ContentType "application/json" -Body '{"reason_code":"CUSTOMER_NOT_REACHABLE","language":"en","customer_name":"Test Customer"}'
$chat = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/eval/conversations" -ContentType "application/json" -Body (@{awb = $ndr.awb; tms_api_key = $key} | ConvertTo-Json)
$chat.messages.text
$url = "http://127.0.0.1:8000/api/eval/conversations/$($chat.conversation_id)/messages"
(Invoke-RestMethod -Method Post -Uri $url -ContentType "application/json" -Body '{"text":"Please come tomorrow evening"}').messages.text
(Invoke-RestMethod -Method Post -Uri $url -ContentType "application/json" -Body '{"text":"Yes"}').messages.text
```

macOS / Linux:

```bash
KEY="<your TMS_API_KEY>"
AWB=$(curl -s -X POST "<TMS_BASE_URL>/v1/sandbox/ndr" -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"reason_code":"CUSTOMER_NOT_REACHABLE","language":"en","customer_name":"Test Customer"}' | python -c "import json, sys; print(json.load(sys.stdin)['awb'])")
curl -s -X POST http://127.0.0.1:8000/api/eval/conversations -H "Content-Type: application/json" -d "{\"awb\": \"$AWB\", \"tms_api_key\": \"$KEY\"}"
curl -s -X POST http://127.0.0.1:8000/api/eval/conversations/<conversation_id>/messages -H "Content-Type: application/json" -d '{"text": "Please come tomorrow evening"}'
curl -s -X POST http://127.0.0.1:8000/api/eval/conversations/<conversation_id>/messages -H "Content-Type: application/json" -d '{"text": "Yes"}'
```

Expected:
- The start returns a `conversation_id` and the opening: "Hi Test Customer, this is Dellivery, about your ... order. Our courier could not reach you today. When should we come again? ...". The key is never in a response.
- The first answer returns a summary that starts "Please confirm:" and nothing is written yet.
- "Yes" returns "Your delivery is booked for tomorrow (...), evening." only after the TMS has confirmed it. `GET <TMS_BASE_URL>/v1/shipments/<awb>` then shows that `next_attempt`. If tomorrow is a Sunday, the bot says it does not deliver on Sundays and asks for another day.
- With `EVAL_HOOKS_ENABLED` not `true`, both endpoints return `404`. An unknown AWB returns `404` with `NDR_NOT_FOUND`, and a TMS that does not answer returns `502` with `TMS_UNAVAILABLE`.

To check every outcome at once, run the smoke check. It makes its own fresh sandbox tenant, so it does not touch your key:

```bash
python -m scripts.eval_smoke http://127.0.0.1:8000
```

Expected: about two minutes. It prints 7 conversations with the shipment after each: a re-attempt with two "yes" messages sent at the same moment, an address with an unserviceable pincode first, prepaid, a refusal then RTO, a discount request, abuse, and an opt-out. It ends with `7 of 7 cases passed.` For each case it checks that the TMS timeline gained exactly the agreed events, at most one booking, no reply with promise wording, and no reply after abuse or STOP. A few `500 on try 1` lines are normal. Last run: `7 of 7` on 2026-12-24, with the app running locally on the keyword fallback (no Gemini key).

The same command checks the live app: `python -m scripts.eval_smoke https://<your-app>`. The app and the script must use the same `TMS_BASE_URL`.

## 10. Watch the background job

The app runs one background loop beside the web server. Every few seconds it:
1. retries TMS writes left `PENDING`, with their saved keys, and tells the customer once the TMS confirms;
2. sends the one reminder to a customer who has not answered for `REMINDER_AFTER_MINUTES`, and after the same wait again hands the chat to the desk (state `HUMAN`, no message);
3. polls the NDR feed of `TMS_API_KEY` once a minute, or sooner when the webhook calls;
4. opens a conversation for each new NDR, newest first, keeping at most `MAX_ACTIVE_CONVERSATIONS` open at once.

Openings and reminders wait while `QUIET_HOURS` (IST) lasts. Replies to the customer never wait, and the eval endpoints ignore quiet hours. A conversation started through `/api/eval/*` gets no reminder, because its caller drives it.

The job only contacts customers whose delivery failed **after it first saw your key**. NDRs already in the feed then, such as the 2,000 seeded ones, are stored but left to the desk as the backlog. That is our assumption, to confirm with the client.

If your database was set up before Phase 5, run `python -m scripts.setup_db` again first. It adds two columns and changes nothing else.

To see it work, set these in `.env` and start the app as in step 5:

| Setting | Value |
|---|---|
| `TMS_API_KEY` | your sandbox key |
| `REMINDER_AFTER_MINUTES` | `1`, so the reminder and the handover come quickly |

Expected in the log:
- `Started. Eval hooks are off. Polling is on.`, then `This process runs the background jobs.`
- The first time a key is seen, `Poll: ... new NDRs` lines for about 2.5 minutes while it stores the whole feed. It starts no conversations for them.

Then make a new NDR on your key (the command is in step 9). Within about a minute the log says `Poll: 1 new NDRs` and `Started 1 conversations`, and the opening is in the `messages` table. With no reply, a reminder follows after a minute, and the conversation is `HUMAN` a minute after that. The ops console in Phase 6 will show this without SQL.

If two copies of the app share one database, only one runs the loop: the other logs `Another process runs the background jobs.` and takes over when the first stops.

The TMS can also call the app when an NDR is created, which brings the next poll forward. Polling works without it. Register the live app once:

```bash
python -m scripts.register_webhook https://customer-chatbot-minimizing-rto-production.up.railway.app
```

Expected: `The TMS will send ndr.created events to https://.../api/webhooks/ndr`. The endpoint never reads what the TMS sends. Calls closer than 15 seconds apart change nothing, so nobody can use it to burn the rate limit.

## 11. Deploy to Railway

The repo has a `Dockerfile` (it builds React, then runs Python) and a `railway.json` (Dockerfile build, `/health` health check, one replica, no sleeping).

1. In Railway, create a project from the GitHub repo, then add a Postgres database to the same project.
2. Variables: set them as below, before the first push of Phase 4. The full list for later phases is in `docs/plan.md`, "Deployment".
3. Under the service's Settings, Networking, generate a public domain.

Expected: the build log shows the `npm run build` step and then the `pip install` step, and the deploy passes the `/health` check. `https://<your-app>/health` returns `{"status":"ok"}`, also from a phone.

Live deployment: https://customer-chatbot-minimizing-rto-production.up.railway.app/health

The container runs `uvicorn src.main:app --host 0.0.0.0 --port $PORT --workers 1`. Leave the start command in Railway empty, so the Dockerfile's command, which fills in `$PORT`, is used.

From Phase 4 the app uses the database and **stops at startup without its settings**. So do these steps before you push the Phase 4 code, or the new deploy fails its `/health` check. None of this has been tried on Railway yet.

1. In the Postgres service's Variables, copy `DATABASE_PUBLIC_URL`.
2. Set up the Railway database from your machine. In PowerShell, point the setup at it, then run it. These override `.env` for this terminal only:

   ```powershell
   $env:OWNER_DATABASE_URL = "<DATABASE_PUBLIC_URL>"
   $env:DATABASE_URL = "<the same URL, with ndr_app:<a new password> as the login>"
   python -m scripts.setup_db
   ```

   Expected: `Tables and role ready. The app logs in as ndr_app.` It is safe to run again, and it adds anything new, such as the `asking` column from Phase 4.

3. In the app service's Variables, set:

   | Variable | Value |
   |---|---|
   | `DATABASE_URL` | The `ndr_app` login and password from step 2, with the private host from the Postgres service's `DATABASE_URL`, not the public one |
   | `KEY_ENCRYPTION_SECRET` | A new long random string, as in step 3. Keep it: if it changes, the TMS keys already stored cannot be read |
   | `TMS_BASE_URL` | The sandbox address, as in `.env` |
   | `OPS_CONTACT` | The contact shown to customers, e.g. an email |
   | `EVAL_HOOKS_ENABLED` | `true`, so the evaluators can call `/api/eval/*` |
   | `GEMINI_API_KEY`, `GEMINI_MODEL` | Optional. Without them the app runs on the keyword fallback |

   `TMS_API_KEY` is not needed yet: each eval call brings its own key. The background job needs it in Phase 5.

4. Push. Expected: the deploy log shows `Started. Eval hooks are on.` and the deploy passes `/health`. Then run the smoke check against it:

   ```bash
   python -m scripts.eval_smoke https://customer-chatbot-minimizing-rto-production.up.railway.app
   ```

   Expected: `7 of 7 cases passed.`

**Phase 5 (the background job)** adds two columns and starts polling. Before you push it:

1. Run `python -m scripts.setup_db` against the Railway database again, as in step 2 above. It adds the `proactive` and `reminded` columns; without them the job fails.
2. In the app service's Variables, add `TMS_API_KEY` (your own sandbox key). Optionally set `REMINDER_AFTER_MINUTES` (`1` for a demo, `60` by default), `QUIET_HOURS` (`21:00-08:00` by default) and `MAX_ACTIVE_CONVERSATIONS` (`20` by default).
3. Push. Expected in the deploy log: `Polling is on.`, `This process runs the background jobs.`, and for about 2.5 minutes `Poll: ... new NDRs` while it stores your key's feed. No conversations start for those.
4. Register the webhook (step 10), make a new NDR on your key (step 9), and within about a minute the log says `Started 1 conversations`.

## 12. Before you commit: keep the data pack and secrets out of git

```bash
git check-ignore -v client/ndr_events.jsonl data/raw/ndr_events.jsonl .env .venv/ frontend/node_modules frontend/dist
```

Expected: six lines, each naming the `.gitignore` rule that matched.

```bash
git status --short --untracked-files=all
```

Expected: no path under `client/`, `data/raw/`, `.venv/`, `frontend/node_modules/` or `frontend/dist/`, and no `.env`.
