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

The app does not read `.env` yet. The scripts and the tests do.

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

Expected: `44 passed, 1 warning`. The warning is Starlette's `StarletteDeprecationWarning` saying its test client wants `httpx2` instead of `httpx`. It is known and harmless for now.

Without `TEST_DATABASE_URL` you get `18 passed, 26 skipped`. The skipped tests need a Postgres server where they may create and drop a database called `ndr_test`. No test calls the real TMS: they use the fake one in `tests/fake_tms.py`.

## 5. Build the React app and run everything on one URL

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

Without the build, `/health` still works and the pages return `404`.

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

## 8. Deploy to Railway

The repo has a `Dockerfile` (it builds React, then runs Python) and a `railway.json` (Dockerfile build, `/health` health check, one replica, no sleeping).

1. In Railway, create a project from the GitHub repo, then add a Postgres database to the same project.
2. Variables: none are needed yet. Set them as each phase needs them (the list is in `docs/plan.md`, "Deployment").
3. Under the service's Settings, Networking, generate a public domain.

Expected: the build log shows the `npm run build` step and then the `pip install` step, and the deploy passes the `/health` check. `https://<your-app>/health` returns `{"status":"ok"}`, also from a phone.

Live deployment: https://customer-chatbot-minimizing-rto-production.up.railway.app/health

The container runs `uvicorn src.main:app --host 0.0.0.0 --port $PORT --workers 1`. Leave the start command in Railway empty, so the Dockerfile's command, which fills in `$PORT`, is used.

The app does not use the database yet. Before it does (Phase 4), set up the Railway database once, from your machine. This has not been tried on Railway yet.

1. In the Postgres service's Variables, copy `DATABASE_PUBLIC_URL`.
2. In PowerShell, point the setup at it, then run it. These override `.env` for this terminal only:

   ```powershell
   $env:OWNER_DATABASE_URL = "<DATABASE_PUBLIC_URL>"
   $env:DATABASE_URL = "<the same URL, with ndr_app:<a new password> as the login>"
   python -m scripts.setup_db
   ```

3. In the app service's Variables, set `KEY_ENCRYPTION_SECRET` and `DATABASE_URL`. Use the `ndr_app` login with the private host from the Postgres service's `DATABASE_URL`, not the public one.

## 9. Before you commit: keep the data pack and secrets out of git

```bash
git check-ignore -v client/ndr_events.jsonl data/raw/ndr_events.jsonl .env .venv/ frontend/node_modules frontend/dist
```

Expected: six lines, each naming the `.gitignore` rule that matched.

```bash
git status --short --untracked-files=all
```

Expected: no path under `client/`, `data/raw/`, `.venv/`, `frontend/node_modules/` or `frontend/dist/`, and no `.env`.
