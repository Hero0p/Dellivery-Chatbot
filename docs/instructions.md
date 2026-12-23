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

The app does not read `.env` yet. `scripts/enquiry.py` does.

## 3. Run the tests

```bash
pytest -q
```

Expected: `6 passed, 1 warning`. The warning is Starlette's `StarletteDeprecationWarning` saying its test client wants `httpx2` instead of `httpx`. It is known and harmless for now.

## 4. Build the React app and run everything on one URL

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

## 5. Ask the TMS the Phase 0 questions

```bash
python scripts/enquiry.py
```

Expected: it takes about a minute and a half. It prints the sections Q10, Q6, Q1, Q2, Q3-Q5, Q7 and Q8, and the answers match `docs/tms_notes.md`. A few `500 (Retry-After: none), retrying` lines are normal, because the sandbox is flaky. Write anything new into `docs/tms_notes.md`. To keep the output, redirect it into the gitignored folder: `python scripts/enquiry.py > data/raw/enquiry.txt`.

## 6. Deploy to Railway

The repo has a `Dockerfile` (it builds React, then runs Python) and a `railway.json` (Dockerfile build, `/health` health check, one replica, no sleeping).

1. In Railway, create a project from the GitHub repo, then add a Postgres database to the same project.
2. Variables: none are needed yet. Set them as each phase needs them (the list is in `docs/plan.md`, "Deployment").
3. Under the service's Settings, Networking, generate a public domain.

Expected: the build log shows the `npm run build` step and then the `pip install` step, and the deploy passes the `/health` check. `https://<your-app>/health` returns `{"status":"ok"}`, also from a phone.

Live deployment: https://customer-chatbot-minimizing-rto-production.up.railway.app/health

The container runs `uvicorn src.main:app --host 0.0.0.0 --port $PORT --workers 1`. Leave the start command in Railway empty, so the Dockerfile's command, which fills in `$PORT`, is used.

## 7. Before you commit: keep the data pack and secrets out of git

```bash
git check-ignore -v client/ndr_events.jsonl data/raw/ndr_events.jsonl .env .venv/ frontend/node_modules frontend/dist
```

Expected: six lines, each naming the `.gitignore` rule that matched.

```bash
git status --short --untracked-files=all
```

Expected: no path under `client/`, `data/raw/`, `.venv/`, `frontend/node_modules/` or `frontend/dist/`, and no `.env`.
