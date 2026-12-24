"""The background loop: poll the TMS for new NDRs, start their conversations, send the one
reminder, and finish TMS writes left pending. It runs in one thread, started with the app.

Only one process runs it at a time. It holds a Postgres advisory lock, so while Railway runs the
old and the new version side by side during a deploy, only one of them polls and reminds.
"""

# ==========================================
# 1. SETUP
# ==========================================
import logging
import math
import os
import re
import threading
from collections.abc import Callable
from datetime import datetime, time, timedelta
from typing import Any, TypedDict
from zoneinfo import ZoneInfo

import psycopg

from src import conversation, db, tms_client

log = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
TICK_SECONDS = 5  # how often the loop looks for work
POLL_EVERY_SECONDS = 60  # a poll that finds nothing new costs 2 requests
EARLY_POLL_GAP_SECONDS = 15  # the webhook can bring a poll forward at most this often
POLL_RESERVE = 10  # requests a minute the poller leaves for customer writes on the same key
LOCK_RETRY_SECONDS = 30

STOP = threading.Event()
WAKE = threading.Event()
THREAD: threading.Thread | None = None
# Where the walk through the feed has got to. In memory: after a restart, the next walk starts
# again from the newest end, and the shipment count tells it how far back to go (see poll()).
WALK: dict[str, Any] = {"page": None, "next_poll_at": None, "early_poll_at": None}
TENANTS: dict[str, int] = {}  # key id -> tenant id, for the app's own TMS key


class Settings(TypedDict):
    reminder_minutes: float
    quiet_start: time | None
    quiet_end: time | None
    max_active: int


def settings() -> Settings:
    """REMINDER_AFTER_MINUTES, QUIET_HOURS (IST, e.g. 21:00-08:00; empty for none) and
    MAX_ACTIVE_CONVERSATIONS. The app calls this at startup, so a bad value stops it there."""
    try:
        reminder_minutes = float(os.environ.get("REMINDER_AFTER_MINUTES", "60"))
        max_active = int(os.environ.get("MAX_ACTIVE_CONVERSATIONS", "20"))
    except ValueError as error:
        raise RuntimeError(f"REMINDER_AFTER_MINUTES and MAX_ACTIVE_CONVERSATIONS must be numbers: {error}") from None
    quiet = os.environ.get("QUIET_HOURS", "21:00-08:00").strip()
    quiet_start = quiet_end = None
    if quiet:
        match = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", quiet)
        if not match or int(match[1]) > 23 or int(match[3]) > 23 or int(match[2]) > 59 or int(match[4]) > 59:
            raise RuntimeError(f"QUIET_HOURS must look like 21:00-08:00, not {quiet!r}.")
        quiet_start, quiet_end = time(int(match[1]), int(match[2])), time(int(match[3]), int(match[4]))
    if reminder_minutes <= 0 or max_active < 0:
        raise RuntimeError("REMINDER_AFTER_MINUTES must be above 0 and MAX_ACTIVE_CONVERSATIONS 0 or more.")
    return Settings(reminder_minutes=reminder_minutes, quiet_start=quiet_start, quiet_end=quiet_end, max_active=max_active)


# ==========================================
# 2. START AND STOP, WITH THE APP
# ==========================================
def start() -> None:
    global THREAD
    if THREAD is not None and THREAD.is_alive():
        return
    STOP.clear()
    THREAD = threading.Thread(target=run, name="background-jobs", daemon=True)
    THREAD.start()


def stop() -> None:
    STOP.set()
    WAKE.set()
    if THREAD is not None:
        THREAD.join(timeout=30)


def run() -> None:
    """Take the jobs lock, then tick until the app stops. If another process has the lock, wait
    and try again: when that process stops, Postgres frees its lock."""
    while not STOP.is_set():
        try:
            with db.job_lock_connection() as lock_conn:
                if not db.try_job_lock(lock_conn):
                    log.info("Another process runs the background jobs. Trying again in %d s.", LOCK_RETRY_SECONDS)
                    STOP.wait(LOCK_RETRY_SECONDS)
                    continue
                log.info("This process runs the background jobs.")
                while not STOP.is_set():
                    tick(conversation.utc_now())
                    lock_conn.execute("SELECT 1")  # the lock lasts as long as this connection
                    WAKE.wait(TICK_SECONDS)
                    WAKE.clear()
        except psycopg.Error as error:
            log.warning("Background jobs lost their database connection: %s. Retrying in %d s.", error, LOCK_RETRY_SECONDS)
            STOP.wait(LOCK_RETRY_SECONDS)


# ==========================================
# 3. ONE TICK
# ==========================================
def tick(now: datetime) -> None:
    """One round of work. Customer writes go first: they share the rate limit with polling."""
    quiet = quiet_hours(now)
    run_step("finishing pending writes", finish_writes)
    if not quiet:
        # Telling the customer a write went through is a message we start, so not at night.
        run_step("resuming conversations", resume_conversations, now)
    run_step("reminders", send_reminders, now, quiet)
    api_key = os.environ.get("TMS_API_KEY", "")
    if api_key:
        run_step("polling", poll, api_key, now)
        if not quiet:
            run_step("starting conversations", start_conversations, api_key, now)


def run_step(name: str, step: Callable[..., Any], *args: Any) -> None:
    """One failed step must not stop the loop. The error is logged with its traceback, masked."""
    try:
        step(*args)
    except Exception:
        log.exception("Background job: %s failed", name)


def finish_writes() -> None:
    results = tms_client.finish_pending_writes(tms_client.PENDING_MIN_AGE_SECONDS)
    if results:
        statuses = [result["status"] for result in results]
        log.info("Pending writes retried: %d confirmed, %d rejected, %d still pending",
                 statuses.count("CONFIRMED"), statuses.count("REJECTED"), statuses.count("PENDING"))


def resume_conversations(now: datetime) -> None:
    for conversation_id in db.conversations_to_resume(tms_client.PENDING_MIN_AGE_SECONDS):
        conversation.resume_writing(conversation_id, now)


def send_reminders(now: datetime, quiet: bool) -> None:
    for conversation_id in db.due_reminders(now):
        conversation.remind(conversation_id, now, may_message=not quiet)


# ==========================================
# 4. POLL THE FEED
# ==========================================
def poll(api_key: str, now: datetime) -> int:
    """Store new NDRs. Returns how many were new.

    The feed is oldest first and a new NDR goes at the end (tms_notes.md), so we read page 1 only
    to learn the total, then walk back from the last page until a page brings nothing new and we
    hold at least as many NDRs as the feed. Walking back also misses nothing if an NDR closes
    meanwhile and the rows after it move back a page: they move to a page not read yet.
    The walk pauses while the key has POLL_RESERVE requests or fewer to spare, so customer writes
    go first, and carries on from the same page next tick."""
    tenant_id = own_tenant(api_key)
    new = 0
    try:
        if WALK["page"] is None:
            if WALK["next_poll_at"] is not None and now < WALK["next_poll_at"]:
                return 0
            if tms_client.spare_requests(api_key) <= POLL_RESERVE:
                return 0
            first = tms_client.ndr_page(api_key, 1)
            new += db.save_shipments(tenant_id, first["data"])
            last_page = math.ceil(first["total"] / tms_client.PAGE_SIZE)
            WALK["page"] = last_page if last_page > 1 else None
        while WALK["page"] is not None and tms_client.spare_requests(api_key) > POLL_RESERVE:
            page = WALK["page"]
            body = tms_client.ndr_page(api_key, page)
            added = db.save_shipments(tenant_id, body["data"])
            new += added
            caught_up = added == 0 and db.count_shipments(tenant_id) >= body["total"]
            WALK["page"] = None if caught_up or page <= 2 else page - 1
    except RuntimeError as error:
        # The TMS did not answer after its retries. Start again from the newest end in a minute.
        log.warning("Poll: %s", error)
        WALK["page"] = None
        WALK["next_poll_at"] = now + timedelta(seconds=POLL_EVERY_SECONDS)
        return new
    if WALK["page"] is None:
        WALK["next_poll_at"] = now + timedelta(seconds=POLL_EVERY_SECONDS)
    if new:
        log.info("Poll: %d new NDRs", new)
    return new


def request_early_poll(now: datetime) -> bool:
    """For the TMS webhook: poll now, not at the next minute. At most one early poll every
    EARLY_POLL_GAP_SECONDS, so calls to the webhook cannot use up our rate limit."""
    last = WALK["early_poll_at"]
    if last is not None and now - last < timedelta(seconds=EARLY_POLL_GAP_SECONDS):
        return False
    WALK["early_poll_at"] = now
    WALK["next_poll_at"] = now
    WAKE.set()
    return True


def own_tenant(api_key: str) -> int:
    kid = tms_client.key_id(api_key)
    if kid not in TENANTS:
        TENANTS[kid] = db.save_tenant(api_key)
    return TENANTS[kid]


# ==========================================
# 5. START CONVERSATIONS
# ==========================================
def start_conversations(api_key: str, now: datetime) -> int:
    """Open conversations for stored NDRs, newest failed attempt first, keeping at most
    MAX_ACTIVE_CONVERSATIONS open at once. Opted-out customers are skipped.

    Only deliveries that failed after we first saw this TMS key: the brief wants each customer
    reached within 30 minutes, and the NDRs already in the feed at go-live are the desk's backlog.
    In the sandbox that backlog is the 2,000 seeded NDRs, spread over the 5 days before the key
    was made. Our assumption, to confirm with the client."""
    tenant_id = own_tenant(api_key)
    room = settings()["max_active"] - db.active_proactive_count(tenant_id)
    started = 0
    for shipment_id in db.shipments_to_contact(tenant_id, room):
        if conversation.start_proactive(shipment_id, now):
            started += 1
    if started:
        log.info("Started %d conversations", started)
    return started


# ==========================================
# 6. QUIET HOURS
# ==========================================
def quiet_hours(now: datetime) -> bool:
    """No message we start (an opening, a reminder) goes out in this IST window. Replies to the
    customer always go out, and the eval endpoints ignore quiet hours."""
    config = settings()
    start_at, end_at = config["quiet_start"], config["quiet_end"]
    if start_at is None or end_at is None:
        return False
    clock = now.astimezone(IST).time()
    if start_at <= end_at:
        return start_at <= clock < end_at
    return clock >= start_at or clock < end_at  # the window crosses midnight
