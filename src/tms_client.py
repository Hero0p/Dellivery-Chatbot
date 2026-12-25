"""Every call to the Dellivery TMS: rate limit, retries, paging and idempotency.

Writes go through safe_write(): save the write and its idempotency key in Postgres and commit,
then call the TMS, and reuse the saved key on every retry. What the TMS really does is in
docs/tms_notes.md; the question numbers below (Q1-Q10) point there.
"""

# ==========================================
# 1. SETUP
# ==========================================
import hashlib
import json
import logging
import os
import random
import re
import threading
import time
from collections import deque
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, TypedDict

import httpx

from src import db

log = logging.getLogger(__name__)
# httpx logs every URL at INFO, and a pincode URL is part of an address.
logging.getLogger("httpx").setLevel(logging.WARNING)

REQUESTS_PER_MINUTE = 30  # per key, from the TMS docs
WINDOW_SECONDS = 61  # one spare second, because our clock and the TMS clock differ
MAX_TRIES = 4  # one call and three retries: about 7 seconds of backoff in all
BACKOFF_BASE_SECONDS = 1.0
TIMEOUT_SECONDS = 10.0
PAGE_SIZE = 50  # the TMS caps per_page at 50 (Q10)
PENDING_MIN_AGE_SECONDS = 60  # leave a pending write alone this long: a chat may still be sending it

WRITE_PATHS = {
    "reattempt": "reattempt",
    "address": "address",
    "prepaid": "payment-mode",
    "rto": "rto",
    "opt_out": "opt-out",
}
SLOTS = ("morning", "afternoon", "evening")

# Tests swap these, so nothing really waits.
clock = time.monotonic
sleep = time.sleep

HTTP: httpx.Client | None = None
LIMITER_LOCK = threading.Lock()
SENT_AT: dict[str, deque[float]] = {}  # key id -> send times booked in the last window
BLOCKED_UNTIL: dict[str, float] = {}  # key id -> when a 429 lets us send again


class TmsReply(TypedDict):
    status: int | None  # None: no response arrived (a timeout or a connection error)
    body: dict[str, Any]
    replayed: bool  # idempotent-replay: the TMS sent back its first answer for this key (Q4)
    tries: int


class WriteResult(TypedDict):
    write_id: int | None
    status: str  # CONFIRMED, REJECTED or PENDING
    error_code: str | None  # why it was rejected or is still pending, e.g. NOT_SERVICEABLE


def http_client() -> httpx.Client:
    global HTTP
    if HTTP is None:
        base_url = os.environ.get("TMS_BASE_URL", "").rstrip("/")
        if not base_url:
            raise RuntimeError("Set TMS_BASE_URL in .env.")
        HTTP = httpx.Client(base_url=base_url, timeout=TIMEOUT_SECONDS)
    return HTTP


# ==========================================
# 2. RATE LIMIT, ONE PER KEY
# ==========================================
def key_id(api_key: str) -> str:
    """A stand-in for the key in memory. The key itself is never logged."""
    return hashlib.sha256(api_key.encode()).hexdigest()[:16]


def wait_for_turn(api_key: str) -> float:
    """Book the next free send time for this key and sleep until it. Returns the wait in seconds.

    At most REQUESTS_PER_MINUTE sends in any WINDOW_SECONDS. Each key has its own window,
    because the TMS limits each key separately.
    """
    kid = key_id(api_key)
    with LIMITER_LOCK:
        now = clock()
        sent = SENT_AT.setdefault(kid, deque())
        while sent and sent[0] <= now - WINDOW_SECONDS:
            sent.popleft()
        send_at = max(now, BLOCKED_UNTIL.get(kid, 0.0))
        if len(sent) >= REQUESTS_PER_MINUTE:
            send_at = max(send_at, sent[-REQUESTS_PER_MINUTE] + WINDOW_SECONDS)
        sent.append(send_at)
    wait = send_at - now
    if wait > 0:
        sleep(wait)
    return wait


def spare_requests(api_key: str) -> int:
    """How many more requests this key may send now without waiting. The poller asks first, so it
    leaves room for customer writes, which share the same 30 a minute."""
    kid = key_id(api_key)
    with LIMITER_LOCK:
        now = clock()
        if BLOCKED_UNTIL.get(kid, 0.0) > now:
            return 0
        recent = sum(1 for at in SENT_AT.get(kid, ()) if at > now - WINDOW_SECONDS)
    return max(0, REQUESTS_PER_MINUTE - recent)


def block_key(api_key: str, seconds: float) -> None:
    """After a 429, send nothing more with this key until Retry-After has passed."""
    kid = key_id(api_key)
    with LIMITER_LOCK:
        BLOCKED_UNTIL[kid] = max(BLOCKED_UNTIL.get(kid, 0.0), clock() + seconds)


def retry_after_seconds(value: str | None, now: datetime) -> float | None:
    """Retry-After in seconds. The header may be a number of seconds or an HTTP date."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, (parsedate_to_datetime(value) - now).total_seconds())
    except (TypeError, ValueError):
        return None


def backoff_seconds(attempt: int) -> float:
    """About 1, 2, then 4 seconds, with jitter so many retries do not arrive together."""
    base = BACKOFF_BASE_SECONDS * 2 ** (attempt - 1)
    return base / 2 + random.uniform(0, base / 2)


# ==========================================
# 3. ONE REQUEST, WITH RETRIES
# ==========================================
def request(
    api_key: str,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> TmsReply:
    """Call the TMS. Retry timeouts, connection errors, 429 and 5xx, always with the same
    idempotency key. Other 4xx are real answers and come back at once.
    If every try fails, the last reply comes back with its status, or None for no response."""
    headers = {"Authorization": f"Bearer {api_key}"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    safe_path = loggable(path)
    reply = TmsReply(status=None, body={}, replayed=False, tries=0)

    for attempt in range(1, MAX_TRIES + 1):
        wait_for_turn(api_key)
        try:
            response = http_client().request(method, path, params=params, json=body, headers=headers)
        except httpx.TransportError as error:
            # On a write, no answer means "unknown", not "failed". Retry with the same key.
            log.warning("TMS %s %s: %s on try %d", method, safe_path, type(error).__name__, attempt)
            reply = TmsReply(status=None, body={}, replayed=False, tries=attempt)
            if attempt < MAX_TRIES:
                sleep(backoff_seconds(attempt))
            continue

        reply = TmsReply(
            status=response.status_code,
            body=parse_body(response),
            replayed=response.headers.get("idempotent-replay", "").lower() == "true",
            tries=attempt,
        )
        if response.status_code == 429:
            wait = retry_after_seconds(response.headers.get("retry-after"), datetime.now(timezone.utc))
            log.warning("TMS %s %s: 429, Retry-After %s", method, safe_path, wait)
            block_key(api_key, wait if wait is not None else backoff_seconds(attempt))
            continue
        if response.status_code >= 500:
            log.warning("TMS %s %s: %d on try %d", method, safe_path, response.status_code, attempt)
            if attempt < MAX_TRIES:
                sleep(backoff_seconds(attempt))
            continue
        log.info("TMS %s %s: %d after %d tries", method, safe_path, response.status_code, attempt)
        return reply

    log.warning("TMS %s %s: gave up after %d tries, last status %s", method, safe_path, MAX_TRIES, reply["status"])
    return reply


def loggable(path: str) -> str:
    """The path without a pincode, which is part of an address and must not reach the logs."""
    return re.sub(r"/pincodes/[^/]+", "/pincodes/<pincode>", path)


def parse_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def error_code(body: dict[str, Any]) -> str | None:
    """The TMS error code, e.g. BAD_DATE, from {"error": {"code", "message"}}."""
    error = body.get("error")
    return error.get("code") if isinstance(error, dict) else None


def expect_ok(reply: TmsReply, what: str) -> dict[str, Any]:
    if reply["status"] != 200:
        raise RuntimeError(f"TMS {what} failed: {reply['status']} {error_code(reply['body']) or ''}".strip())
    return reply["body"]


# ==========================================
# 4. READS
# ==========================================
def ndr_page(api_key: str, page: int, status: str = "open") -> dict[str, Any]:
    """One page of the feed: {data, page, per_page, total, next_page}."""
    reply = request(api_key, "GET", "/v1/ndr", params={"status": status, "page": page, "per_page": PAGE_SIZE})
    return expect_ok(reply, f"GET /v1/ndr page {page}")


def get_ndr(api_key: str, awb: str) -> dict[str, Any] | None:
    """One NDR by AWB, without paging the whole feed (which would burn the caller's rate limit)."""
    reply = request(api_key, "GET", "/v1/ndr", params={"awb": awb})
    data = expect_ok(reply, "GET /v1/ndr by awb").get("data", [])
    return data[0] if data else None


def get_shipment(api_key: str, awb: str) -> dict[str, Any] | None:
    """Status, address, next attempt and timeline. None if the TMS has no such AWB."""
    reply = request(api_key, "GET", f"/v1/shipments/{awb}")
    if reply["status"] == 404:
        return None
    return expect_ok(reply, "GET /v1/shipments")


def check_pincode(api_key: str, pincode: str) -> dict[str, Any]:
    """{pincode, valid, serviceable}. Always 200, even for an unserviceable pincode (Q6)."""
    return expect_ok(request(api_key, "GET", f"/v1/pincodes/{pincode}"), "GET /v1/pincodes")


# ==========================================
# 5. WRITES, ONE PER OUTCOME
# ==========================================
# Each saves the write before calling the TMS. Dates and slots are checked by the caller,
# because the TMS accepts a slot that has already passed today (Q7).
def schedule_reattempt(conversation_id: int, day: date, slot: str) -> WriteResult:
    return safe_write(conversation_id, "reattempt", {"date": day.isoformat(), "slot": slot})


def update_address(conversation_id: int, line1: str, landmark: str, city: str, pincode: str) -> WriteResult:
    """Check the pincode first. An unserviceable one is refused here, before anything is saved."""
    context = db.get_write_context(conversation_id)
    pin = check_pincode(db.get_tenant_key(context["tenant_id"]), pincode)
    if not pin.get("valid") or not pin.get("serviceable"):
        code = "NOT_SERVICEABLE" if pin.get("valid") else "INVALID_PINCODE"
        return WriteResult(write_id=None, status="REJECTED", error_code=code)
    details = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
    return safe_write(conversation_id, "address", details)


def switch_to_prepaid(conversation_id: int) -> WriteResult:
    """The TMS sends the payment link itself (Q2)."""
    return safe_write(conversation_id, "prepaid", {"mode": "prepaid"})


def mark_rto(conversation_id: int, reason: str) -> WriteResult:
    return safe_write(conversation_id, "rto", {"reason": reason})


def opt_out(conversation_id: int) -> WriteResult:
    return safe_write(conversation_id, "opt_out", {})


def send_write(api_key: str, awb: str, action: str, payload: dict[str, Any], idempotency_key: str) -> TmsReply:
    return request(
        api_key, "POST", f"/v1/shipments/{awb}/{WRITE_PATHS[action]}", body=payload, idempotency_key=idempotency_key
    )


# ==========================================
# 6. SAFE WRITES
# ==========================================
def make_idempotency_key(
    tenant_id: int, awb: str, action: str, details: dict[str, Any], decision_number: int
) -> str:
    """The same decision gives the same key, so a repeated "yes" is not a new write.
    A real change of mind has a new decision number, so it gets a new key. The TMS silently
    ignores a new payload sent with an old key (Q5), so a key must never be reused for one."""
    material = json.dumps(
        [tenant_id, awb, action, details, decision_number], sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return "ndr-" + hashlib.sha256(material.encode()).hexdigest()


def reference(idempotency_key: str) -> str:
    """A short tag from the key. It goes in the re-attempt note or RTO reason, so a write whose
    response was lost can be found in the shipment timeline, which shows no keys (Q9)."""
    return "ref " + idempotency_key.removeprefix("ndr-")[:12]


def build_payload(action: str, details: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
    """The exact body sent to the TMS. It is saved with the write, so every retry sends the same body."""
    ref = reference(idempotency_key)
    if action == "reattempt":
        return {**details, "note": f"NDR agent {ref}"}
    if action == "rto":
        return {"reason": f"{details['reason']} ({ref})"}
    return dict(details)


def safe_write(conversation_id: int, action: str, details: dict[str, Any]) -> WriteResult:
    """Save the write and its key, commit, then call the TMS (the plan's safe write sequence)."""
    context = db.get_write_context(conversation_id)
    # A confirmed RTO is final, although the TMS would accept more writes (Q8).
    if action != "opt_out" and db.rto_confirmed(context["shipment_id"]):
        return WriteResult(write_id=None, status="REJECTED", error_code="RTO_FINAL")

    key = make_idempotency_key(context["tenant_id"], context["awb"], action, details, context["decision_number"])
    # Step 1: saved and committed before the TMS hears of it.
    write = db.insert_write(conversation_id, action, build_payload(action, details, key), key)
    if write["status"] != "PENDING":
        # The same decision again, already settled: send nothing.
        return WriteResult(write_id=write["id"], status=write["status"], error_code=write["last_error"])
    return send_saved_write(write)


def send_saved_write(write: dict[str, Any]) -> WriteResult:
    """Steps 2 to 6 for a saved write. Used by safe_write and by finish_pending_writes."""
    api_key = db.get_tenant_key(write["tenant_id"])
    reply = send_write(api_key, write["awb"], write["action"], write["payload"], write["idempotency_key"])
    status = reply["status"]

    # Step 3: confirmed. A replay counts only if it matches what we sent (Q4, Q5).
    if status is not None and 200 <= status < 300:
        if reply_matches(write["action"], write["payload"], reply["body"]):
            db.confirm_write(write["id"], reply["tries"], found_by="reply")
            return WriteResult(write_id=write["id"], status="CONFIRMED", error_code=None)
        db.reject_write(write["id"], reply["tries"], "REPLY_MISMATCH")
        return WriteResult(write_id=write["id"], status="REJECTED", error_code="REPLY_MISMATCH")

    # Step 6: any other 4xx is a real answer, e.g. BAD_DATE or OPTED_OUT. Retrying will not change it.
    if status is not None and 400 <= status < 500 and status != 429:
        code = error_code(reply["body"]) or f"HTTP_{status}"
        db.reject_write(write["id"], reply["tries"], code)
        return WriteResult(write_id=write["id"], status="REJECTED", error_code=code)

    # Step 5: retries ran out. The TMS may still have applied it, so look before giving up.
    if write_is_in_tms(api_key, write):
        db.confirm_write(write["id"], reply["tries"], found_by="timeline")
        return WriteResult(write_id=write["id"], status="CONFIRMED", error_code=None)
    code = error_code(reply["body"]) or ("NO_RESPONSE" if status is None else f"HTTP_{status}")
    db.note_write_failure(write["id"], reply["tries"], code)
    return WriteResult(write_id=write["id"], status="PENDING", error_code=code)


def reply_matches(action: str, payload: dict[str, Any], body: dict[str, Any]) -> bool:
    """Whether the TMS answer shows the outcome we sent."""
    if action == "reattempt":
        booked = body.get("next_attempt") or {}
        return booked.get("date") == payload["date"] and booked.get("slot") == payload["slot"]
    if action == "address":
        address = body.get("address") or {}
        return address.get("line1") == payload["line1"] and address.get("pincode") == payload["pincode"]
    if action == "prepaid":
        return str(body.get("payment_mode", "")).startswith("PREPAID")
    if action == "rto":
        return body.get("status") == "RTO_CONFIRMED"
    if action == "opt_out":
        return body.get("opted_out") is True
    return False


def write_is_in_tms(api_key: str, write: dict[str, Any]) -> bool:
    """Read the shipment to see whether a write whose response was lost was applied (Q9)."""
    try:
        shipment = get_shipment(api_key, write["awb"])
    except RuntimeError as error:
        log.warning("Could not check write %s in the TMS: %s", write["id"], error)
        return False
    if shipment is None:
        return False
    action, payload = write["action"], write["payload"]
    if action in ("reattempt", "rto"):
        event = "REATTEMPT_SCHEDULED" if action == "reattempt" else "RTO_CONFIRMED"
        ref = reference(write["idempotency_key"])
        return any(e.get("event") == event and ref in str(e.get("detail", "")) for e in shipment.get("timeline", []))
    return reply_matches(action, payload, shipment)


def finish_pending_writes(min_age_seconds: int = PENDING_MIN_AGE_SECONDS) -> list[WriteResult]:
    """Send writes left PENDING by a lost response or a restart, with their saved keys.
    The background job calls this. Each write is confirmed at most once."""
    return [send_saved_write(write) for write in db.pending_writes(min_age_seconds)]


# ==========================================
# 7. SANDBOX: FOR THE DEMO BUTTON AND THE SMOKE CHECK
# ==========================================
def create_sandbox_tenant(name: str) -> str:
    """A fresh sandbox tenant with its own copy of the seeded NDRs. Returns its key, which the
    caller must not log. This call takes no key (tms_notes.md), so it goes around request()."""
    response = None
    for attempt in range(1, MAX_TRIES + 1):
        try:
            response = http_client().post("/v1/sandbox/tenants", json={"name": name})
        except httpx.TransportError:
            response = None
        if response is not None and response.status_code < 500:
            break
        sleep(backoff_seconds(attempt))
    if response is None or response.status_code != 201:
        raise RuntimeError(f"TMS POST /v1/sandbox/tenants failed: {response.status_code if response else 'no response'}")
    return response.json()["api_key"]


def create_sandbox_ndr(api_key: str, reason: str, language: str, customer_name: str) -> dict[str, Any]:
    """A new NDR on this sandbox key, returned whole. A retried 5xx may leave an extra one: harmless here."""
    body = {"reason_code": reason, "language": language, "customer_name": customer_name}
    reply = request(api_key, "POST", "/v1/sandbox/ndr", body=body)
    if reply["status"] != 201:
        raise RuntimeError(f"TMS POST /v1/sandbox/ndr failed: {reply['status']} {error_code(reply['body']) or ''}".strip())
    return reply["body"]
