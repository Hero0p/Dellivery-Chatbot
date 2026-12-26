"""FastAPI app: chat, ops and eval routes; serves the built React app.
Starts the background jobs (jobs.py) with the app. The ops console needs a login: one shared
password, kept as a signed cookie."""

# ==========================================
# 1. SETUP
# ==========================================
import hashlib
import hmac
import logging
import os
import re
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from src import conversation, db, extract, jobs, safety, voice

ROOT = Path(__file__).resolve().parent.parent
# Built by `npm run build` in frontend/. The Dockerfile copies it to the same place.
FRONTEND_DIST = ROOT / "frontend" / "dist"
REQUIRED_SETTINGS = (
    "DATABASE_URL", "KEY_ENCRYPTION_SECRET", "TMS_BASE_URL", "OPS_CONTACT", "OPS_PASSWORD", "SESSION_SECRET",
)

log = logging.getLogger(__name__)


def start_app() -> None:
    """Read settings, mask the logs, and open the database pool. Fails at once if a setting is missing."""
    load_dotenv(ROOT / ".env")  # a local run; on Railway the variables are already set
    setup_logging()
    missing = [name for name in REQUIRED_SETTINGS if not os.environ.get(name)]
    if missing:
        raise RuntimeError(f"Missing settings: {', '.join(missing)}. Set them in .env or the Railway variables (see .env.example).")
    check_ops_settings()
    jobs.settings()  # a bad REMINDER_AFTER_MINUTES, QUIET_HOURS or MAX_ACTIVE_CONVERSATIONS stops startup here
    db.open_pool()
    log.info("Started. Eval hooks are %s. Polling is %s.", "on" if eval_hooks_enabled() else "off",
             "on" if os.environ.get("TMS_API_KEY") else "off, because TMS_API_KEY is not set")


def check_ops_settings() -> None:
    """The console shows customers' phone numbers and addresses, so a weak login stops startup."""
    password = os.environ["OPS_PASSWORD"]
    if password == "change-me" or len(password) < 12:
        raise RuntimeError("OPS_PASSWORD is the example value or shorter than 12 characters. Choose a long one (see .env.example).")
    if len(os.environ["SESSION_SECRET"]) < 32:
        raise RuntimeError(
            "SESSION_SECRET must be at least 32 characters. Make one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )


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


class MessageBody(BaseModel):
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
def eval_message(conversation_id: int, body: MessageBody) -> dict[str, Any]:
    """One customer message. Returns only after any TMS write it caused has finished."""
    require_eval_hooks()
    if db.get_conversation(conversation_id) is None:
        raise HTTPException(status_code=404, detail="No such conversation.")
    return {"messages": [{"text": text} for text in conversation.handle_message(conversation_id, body.text)]}


# ==========================================
# 4. OPS CONSOLE: LOGIN
# ==========================================
SESSION_COOKIE = "ops_session"
SESSION_SECONDS = 12 * 3600  # one working day


class LoginBody(BaseModel):
    password: str = Field(min_length=1, max_length=200)


def clock() -> float:
    return time.time()


def session_signature(expires: int) -> str:
    """The cookie is "expires.signature", signed with SESSION_SECRET. A new secret ends every session."""
    return hmac.new(os.environ.get("SESSION_SECRET", "").encode(), str(expires).encode(), hashlib.sha256).hexdigest()


def new_session(now: float) -> str:
    expires = int(now) + SESSION_SECONDS
    return f"{expires}.{session_signature(expires)}"


def session_is_valid(cookie: str | None, now: float) -> bool:
    if not cookie or not os.environ.get("SESSION_SECRET"):
        return False
    expires, _, signature = cookie.partition(".")
    if not re.fullmatch(r"[0-9]{1,12}", expires) or int(expires) <= now:
        return False
    return hmac.compare_digest(signature, session_signature(int(expires)))


def password_matches(password: str) -> bool:
    expected = os.environ.get("OPS_PASSWORD", "")
    return bool(expected) and hmac.compare_digest(password.encode(), expected.encode())


def require_ops(request: Request) -> None:
    if not session_is_valid(request.cookies.get(SESSION_COOKIE), clock()):
        raise HTTPException(status_code=401, detail="Log in to the ops console.")


@app.post("/api/ops/login")
def ops_login(body: LoginBody, response: Response) -> dict[str, bool]:
    if not password_matches(body.password):
        log.warning("Ops console: wrong password")
        raise HTTPException(status_code=401, detail="Wrong password.")
    # HttpOnly: page scripts cannot read it. Secure: sent over HTTPS only (browsers allow localhost).
    # SameSite=Strict: another site cannot make the browser send it, which also stops cross-site posts.
    response.set_cookie(
        SESSION_COOKIE, new_session(clock()), max_age=SESSION_SECONDS, httponly=True, secure=True, samesite="strict"
    )
    return {"ok": True}


@app.post("/api/ops/logout")
def ops_logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(SESSION_COOKIE, httponly=True, secure=True, samesite="strict")
    return {"ok": True}


@app.get("/api/ops/session")
def ops_session(request: Request) -> dict[str, bool]:
    """200 when logged in, 401 when not. The console asks this before it shows anything."""
    require_ops(request)
    return {"ok": True}


# ==========================================
# 5. OPS CONSOLE: CONVERSATIONS, TAKEOVER AND METRICS
# ==========================================
Status = Literal[
    "needs_human", "needs_review", "taken_over", "OPENED", "COLLECTING", "CONFIRMING", "WRITING", "DONE", "OPTED_OUT", "CLOSED", "HUMAN"
]
INR_PER_USD = 88.0  # a fixed rate, for display only. LLM costs are stored in USD.
# Why the desk's request was refused: the HTTP status, and what the console shows.
DESK_REFUSALS = {
    "NOT_FOUND": (404, "No such conversation."),
    "OPTED_OUT": (409, "The customer opted out. Nothing more can be sent or booked."),
    "NOT_TAKEN_OVER": (409, "Take over the chat first."),
    "WRITE_PENDING": (409, "A write is still waiting for the TMS. The background job retries it with its saved key. Try again in a minute."),
    "RTO_FINAL": (409, "The return to origin is confirmed. Nothing more can be booked."),
    "TMS_UNAVAILABLE": (502, "Could not reach the TMS. It has not confirmed anything. Try again in a minute."),
    "EMPTY": (422, "Type a message first."),
    "PROMISE": (422, "Replies cannot mention refunds, discounts, free delivery or a percentage off."),
    "BAD_ACTION": (422, "Choose re-attempt, address, prepaid or return."),
    "BAD_DAY": (422, "That day and slot cannot be booked. Choose one from the list."),
    "NO_LINE1": (422, "Enter the house and street."),
    "BAD_PINCODE": (422, "A pincode is six digits and does not start with 0."),
    "NOT_COD": (422, "This order is not cash on delivery, or is already prepaid."),
}
BOOKING_RESULTS = {
    "CONFIRMED": "Confirmed in the TMS.",
    "PENDING": "Saved, but the TMS has not confirmed it yet. The background job retries it with the same key.",
    "NOT_SERVICEABLE": "The TMS says this pincode is not serviceable. Nothing was booked.",
    "INVALID_PINCODE": "The TMS does not know this pincode. Nothing was booked.",
}


class DemoBody(BaseModel):
    reason: Literal["CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED", "ADDRESS_ISSUE", "COD_NOT_READY", "CUSTOMER_REFUSED"]
    language: Literal["en", "hinglish", "hi", "ta"]
    brand: str | None = Field(default=None, max_length=64)  # one from brand_config, or None for a sandbox NDR


class DeskMessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class DeskBookingBody(BaseModel):
    action: Literal["reattempt", "address", "prepaid", "rto"]
    date: str | None = Field(default=None, max_length=10)
    slot: Literal["morning", "afternoon", "evening"] | None = None
    line1: str | None = Field(default=None, max_length=200)
    landmark: str | None = Field(default=None, max_length=200)
    pincode: str | None = Field(default=None, max_length=10)


def desk_reply(answer: conversation.DeskAnswer) -> dict[str, Any]:
    if answer["refused"]:
        status, message = DESK_REFUSALS.get(answer["refused"], (409, "That is not possible right now."))
        raise HTTPException(status_code=status, detail=message)
    if answer["status"] is None:
        return {"ok": True}
    message = BOOKING_RESULTS.get(answer["status"]) or BOOKING_RESULTS.get(answer["error_code"] or "")
    return {
        "status": answer["status"],
        "error_code": answer["error_code"],
        "message": message or f"The TMS refused it ({answer['error_code']}). Nothing was booked.",
    }


@app.get("/api/ops/conversations")
def ops_conversations(
    request: Request,
    status: Status | None = None,
    reason: str | None = Query(default=None, max_length=64),
    brand: str | None = Query(default=None, max_length=64),
    city: str | None = Query(default=None, max_length=64),
    language: str | None = Query(default=None, max_length=16),
) -> dict[str, Any]:
    """The list, "needs human" first, with the values each filter can take."""
    require_ops(request)
    filters = {"status": status, "reason": reason, "brand": brand, "city": city, "language": language}
    return {**db.console_list(filters), "options": db.console_filter_options(), "demo_brands": db.configured_brands()}


@app.get("/api/ops/conversations/{conversation_id}")
def ops_conversation(request: Request, conversation_id: int) -> dict[str, Any]:
    require_ops(request)
    view = conversation.desk_view(conversation_id)
    if view is None:
        raise HTTPException(status_code=404, detail="No such conversation.")
    return view


@app.post("/api/ops/conversations/{conversation_id}/takeover")
def ops_take_over(request: Request, conversation_id: int) -> dict[str, Any]:
    require_ops(request)
    return desk_reply(conversation.take_over(conversation_id))


@app.post("/api/ops/conversations/{conversation_id}/messages")
def ops_message(request: Request, conversation_id: int, body: DeskMessageBody) -> dict[str, Any]:
    require_ops(request)
    return desk_reply(conversation.desk_message(conversation_id, body.text))


@app.post("/api/ops/conversations/{conversation_id}/book")
def ops_book(request: Request, conversation_id: int, body: DeskBookingBody) -> dict[str, Any]:
    """A booking by the desk, through the same safe write as the bot's."""
    require_ops(request)
    details = body.model_dump(exclude={"action"}, exclude_none=True)
    return desk_reply(conversation.desk_booking(conversation_id, body.action, details))


@app.post("/api/ops/conversations/{conversation_id}/handback")
def ops_hand_back(request: Request, conversation_id: int) -> dict[str, Any]:
    require_ops(request)
    return desk_reply(conversation.hand_back(conversation_id))


@app.post("/api/ops/conversations/{conversation_id}/reviewed")
def ops_reviewed(request: Request, conversation_id: int) -> dict[str, Any]:
    """The desk has read a chat the bot flagged for review."""
    require_ops(request)
    return desk_reply(conversation.mark_reviewed(conversation_id))


@app.post("/api/ops/demo")
def ops_demo(request: Request, body: DemoBody) -> dict[str, Any]:
    """Demo: a test shipment on a fresh sandbox tenant, opened as a chat. Its page in the console
    shows the customer's chat link."""
    require_ops(request)
    started = conversation.start_demo(body.reason, body.language, body.brand)
    if started["error"] == "NO_SHIPMENT":
        raise HTTPException(
            status_code=409,
            detail="No saved NDR of this brand and reason is left without a chat. The background job saves them from the TMS feed.",
        )
    if started["error"]:
        raise HTTPException(status_code=502, detail="Could not create a test shipment in the TMS sandbox. Try again in a minute.")
    return {"conversation_id": started["conversation_id"]}


@app.get("/api/ops/metrics")
def ops_metrics(request: Request) -> dict[str, Any]:
    """The metrics as docs/plan.md defines them. A rescue is labelled "booked": the sandbox cannot
    show whether the parcel was then delivered."""
    require_ops(request)
    counts = db.console_metrics()
    contacted, booked = counts["contacted"], counts["booked"]
    cost = float(counts["llm_cost_usd"])
    per_booking = cost / booked if booked else None
    return {
        "contacted": contacted,
        "resolved": counts["resolved"],
        "booked": booked,
        "booked_pct": round(100 * booked / contacted, 1) if contacted else None,
        "median_resolve_seconds": counts["median_resolve_seconds"],
        "llm_cost_usd": cost,
        "cost_per_booking_usd": per_booking,
        "cost_per_booking_inr": per_booking * INR_PER_USD if per_booking is not None else None,
        "inr_per_usd": INR_PER_USD,
    }


# ==========================================
# 6. THE CUSTOMER'S CHAT
# ==========================================
# Open to anyone with the link. The token is long and random, and opens only its own conversation.
def chat_conversation(token: str) -> int:
    conversation_id = db.conversation_for_token(token)
    if conversation_id is None:
        raise HTTPException(status_code=404, detail="This chat link is not valid.")
    return conversation_id


@app.get("/api/chat/{token}")
def chat(token: str) -> dict[str, Any]:
    """The messages and the buttons to show. The chat screen asks again every few seconds."""
    return conversation.chat_view(chat_conversation(token))


@app.post("/api/chat/{token}/messages")
def chat_message(token: str, body: MessageBody) -> dict[str, Any]:
    """One customer message, typed or from a button, through the same handle_message() as the eval
    endpoint. Answers once any TMS write it caused has finished."""
    conversation_id = chat_conversation(token)
    conversation.handle_message(conversation_id, body.text)
    return conversation.chat_view(conversation_id)


# ==========================================
# 7. THE CUSTOMER'S VOICE CALL (only with VOICE_ENABLED=true)
# ==========================================
class VoiceLineBody(BaseModel):
    sender: Literal["customer", "bot"]
    text: str = Field(min_length=1, max_length=2000)


class VoiceActionBody(BaseModel):
    action: Literal["offer_delivery", "offer_prepaid", "offer_return", "confirm", "stop_messages", "ask_for_person"]
    day: extract.Day | None = None
    slot: extract.Slot | None = None
    heard: str = Field(default="", max_length=2000)


def voice_conversation(token: str) -> int:
    if not voice.enabled():
        raise HTTPException(status_code=404)
    return chat_conversation(token)


@app.post("/api/chat/{token}/voice/start")
def voice_start(token: str) -> dict[str, Any]:
    """A short-lived Gemini Live token for one call, locked to our prompt. Never the Gemini key."""
    started = conversation.start_voice(voice_conversation(token))
    if started is None:
        raise HTTPException(status_code=409, detail="A call is not possible right now. Please use the chat.")
    return started


@app.post("/api/chat/{token}/voice/line")
def voice_line(token: str, body: VoiceLineBody) -> dict[str, Any]:
    return conversation.voice_line(voice_conversation(token), body.sender, body.text)


@app.post("/api/chat/{token}/voice/action")
def voice_action(token: str, body: VoiceActionBody) -> dict[str, Any]:
    """What the voice agent asks for. Answers once any TMS write has finished."""
    return conversation.voice_action(voice_conversation(token), body.action, body.day, body.slot, body.heard)


@app.post("/api/chat/{token}/voice/end")
def voice_end(token: str) -> dict[str, bool]:
    conversation.end_voice(voice_conversation(token))
    return {"ok": True}


# ==========================================
# 8. REACT APP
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
