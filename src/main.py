"""FastAPI app: chat, ops, eval and webhook routes; serves the built React app.
Starts the background jobs (jobs.py) with the app."""

# ==========================================
# 1. SETUP
# ==========================================
import logging
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from src import conversation, db, jobs, safety

ROOT = Path(__file__).resolve().parent.parent
# Built by `npm run build` in frontend/. The Dockerfile copies it to the same place.
FRONTEND_DIST = ROOT / "frontend" / "dist"
REQUIRED_SETTINGS = ("DATABASE_URL", "KEY_ENCRYPTION_SECRET", "TMS_BASE_URL", "OPS_CONTACT")

log = logging.getLogger(__name__)


def start_app() -> None:
    """Read settings, mask the logs, and open the database pool. Fails at once if a setting is missing."""
    load_dotenv(ROOT / ".env")  # a local run; on Railway the variables are already set
    setup_logging()
    missing = [name for name in REQUIRED_SETTINGS if not os.environ.get(name)]
    if missing:
        raise RuntimeError(f"Missing settings: {', '.join(missing)}. Set them in .env or the Railway variables (see .env.example).")
    jobs.settings()  # a bad REMINDER_AFTER_MINUTES, QUIET_HOURS or MAX_ACTIVE_CONVERSATIONS stops startup here
    db.open_pool()
    log.info("Started. Eval hooks are %s. Polling is %s.", "on" if eval_hooks_enabled() else "off",
             "on" if os.environ.get("TMS_API_KEY") else "off, because TMS_API_KEY is not set")


def setup_logging() -> None:
    """Every log line, ours and uvicorn's, passes the masking filter (CLAUDE.md rule 7)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            if safety.mask_log_record not in handler.filters:
                handler.addFilter(safety.mask_log_record)


# Starlette wants an async lifespan. It only calls the plain functions above; the routes stay sync.
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    start_app()
    jobs.start()
    yield
    jobs.stop()
    db.close_pool()


app = FastAPI(title="Dellivery Agent", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    """Say which field is wrong, without echoing the request back: it may hold a TMS key."""
    fields = [{"field": ".".join(str(part) for part in item["loc"]), "problem": item["msg"]} for item in error.errors()]
    return JSONResponse(status_code=422, content={"detail": fields})


# ==========================================
# 2. HEALTH
# ==========================================
@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check for a quick smoke test."""
    return {"status": "ok"}


# ==========================================
# 3. EVAL ENDPOINTS (only with EVAL_HOOKS_ENABLED=true)
# ==========================================
class EvalStartBody(BaseModel):
    awb: str = Field(min_length=1, max_length=64)
    tms_api_key: str = Field(min_length=1, max_length=512)


class EvalMessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def eval_hooks_enabled() -> bool:
    return os.environ.get("EVAL_HOOKS_ENABLED", "").strip().lower() == "true"


def require_eval_hooks() -> None:
    # Off, the endpoints answer as if they did not exist.
    if not eval_hooks_enabled():
        raise HTTPException(status_code=404)


@app.post("/api/eval/conversations")
def eval_start(body: EvalStartBody) -> dict[str, Any]:
    """Start a conversation for one AWB, with the caller's own TMS key. Quiet hours do not apply."""
    require_eval_hooks()
    started = conversation.start_for_eval(body.awb.strip(), body.tms_api_key.strip())
    if started["error"] == "NDR_NOT_FOUND":
        raise HTTPException(status_code=404, detail="No NDR with this AWB for this TMS key.")
    if started["error"] == "TMS_UNAVAILABLE":
        raise HTTPException(status_code=502, detail="Could not read this AWB from the TMS. Try again.")
    return {"conversation_id": started["conversation_id"], "messages": [{"text": text} for text in started["messages"]]}


@app.post("/api/eval/conversations/{conversation_id}/messages")
def eval_message(conversation_id: int, body: EvalMessageBody) -> dict[str, Any]:
    """One customer message. Returns only after any TMS write it caused has finished."""
    require_eval_hooks()
    if db.get_conversation(conversation_id) is None:
        raise HTTPException(status_code=404, detail="No such conversation.")
    return {"messages": [{"text": text} for text in conversation.handle_message(conversation_id, body.text)]}


# ==========================================
# 4. TMS WEBHOOK
# ==========================================
@app.post("/api/webhooks/ndr", status_code=202)
def ndr_webhook() -> dict[str, str]:
    """The TMS says an NDR was created. We only bring the next poll forward: the webhook drops
    events, so the feed stays the source of truth. The body is never read, so nothing in it is
    trusted or logged."""
    jobs.request_early_poll(conversation.utc_now())
    return {"status": "accepted"}


# ==========================================
# 5. REACT APP
# ==========================================
# Registered last, so every API route above wins over this catch-all.
@app.get("/{path:path}", include_in_schema=False)
def react_app(path: str) -> FileResponse:
    """Serve a built file if there is one, else index.html so React routes /chat/:token and /ops."""
    # An unknown API path is a 404, not the React page.
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status_code=404)

    dist = FRONTEND_DIST.resolve()
    requested = (dist / path).resolve()
    # is_relative_to stops "../" paths from reading files outside the build folder.
    if path and requested.is_relative_to(dist) and requested.is_file():
        return FileResponse(requested)

    index = dist / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(index)
