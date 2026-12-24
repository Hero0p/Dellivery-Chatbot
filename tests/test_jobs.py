"""The background loop: polling, starting conversations, the one reminder, quiet hours and pending
writes. Each test calls jobs.tick() with a fixed time instead of running the thread."""

# ==========================================
# 1. SETUP
# ==========================================
from collections import deque
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from src import conversation, db, jobs, main, replies, tms_client
from tests import fake_tms

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tuesday 10:00 IST
NIGHT = datetime(2026, 12, 22, 17, 0, tzinfo=timezone.utc)  # 22:30 IST, inside quiet hours
NEXT_MORNING = datetime(2026, 12, 23, 2, 31, tzinfo=timezone.utc)  # 08:01 IST
TOMORROW = date(2026, 12, 23)
KEY = "own-tms-key"
WATCHING_SINCE = datetime(2026, 12, 22, 0, 0, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)


class ProcessStopped(BaseException):
    """Stands in for the app being stopped mid-request, e.g. by a deploy."""


@pytest.fixture
def tms(clean_db: str, fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The fake TMS, an empty test database, the app's own key set, and a fresh loop state."""
    monkeypatch.setenv("TMS_API_KEY", KEY)
    monkeypatch.setenv("REMINDER_AFTER_MINUTES", "60")
    monkeypatch.setenv("QUIET_HOURS", "21:00-08:00")
    monkeypatch.setenv("MAX_ACTIVE_CONVERSATIONS", "20")
    monkeypatch.setattr(jobs, "WALK", {"page": None, "next_poll_at": None, "early_poll_at": None})
    monkeypatch.setattr(jobs, "TENANTS", {})
    monkeypatch.setattr(tms_client, "PENDING_MIN_AGE_SECONDS", 0)
    # We first saw the app's key at midnight UTC on the test day. Deliveries that failed before
    # that are the desk's backlog.
    tenant_id = db.save_tenant(KEY)
    with db.connection() as conn:
        conn.execute("UPDATE tenants SET created_at = %s WHERE id = %s", (WATCHING_SINCE, tenant_id))
    return fake


def chats() -> list[dict[str, Any]]:
    with db.connection() as conn:
        return conn.execute(
            "SELECT c.id, c.state, c.proactive, s.awb FROM conversations c JOIN shipments s ON s.id = c.shipment_id ORDER BY c.id"
        ).fetchall()


def bot_said(conversation_id: int) -> list[str]:
    return [m["text"] for m in db.get_messages(conversation_id) if m["sender"] == "bot"]


def feed_requests(fake: dict[str, Any]) -> int:
    return sum(1 for method, path, _ in fake["calls"] if method == "GET" and path == "/v1/ndr")


def posts(fake: dict[str, Any]) -> int:
    return sum(1 for method, _, _ in fake["calls"] if method == "POST")


def stored() -> int:
    with db.connection() as conn:
        return conn.execute("SELECT count(*) AS n FROM shipments").fetchone()["n"]


def text(key: str, lang: str, **values: str) -> str:
    return replies.render(key, lang, **values)


def booked_tomorrow_evening() -> str:
    return text("done_reattempt", "en", date=replies.format_date(TOMORROW, NOW, "en"), slot=replies.slot_name("evening", "en"))


# ==========================================
# 2. POLLING AND STARTING CONVERSATIONS
# ==========================================
def test_a_new_ndr_becomes_a_conversation_without_manual_steps(tms: dict[str, Any]) -> None:
    ndr = fake_tms.add_ndr(tms, city="Bengaluru")
    jobs.tick(NOW)
    [chat] = chats()
    assert (chat["awb"], chat["state"], chat["proactive"]) == (ndr["awb"], "OPENED", True)
    assert bot_said(chat["id"])[0].startswith(text("greet_name", "en", name="Test Customer"))


def test_polling_twice_creates_no_duplicate_conversations(tms: dict[str, Any]) -> None:
    for _ in range(3):
        fake_tms.add_ndr(tms)
    jobs.tick(NOW)
    jobs.tick(NOW + 2 * MINUTE)
    assert feed_requests(tms) == 2  # one page, read once per poll
    assert len(chats()) == 3
    # Pune opens in English and Hinglish, once each.
    assert all(len(bot_said(chat["id"])) == 2 for chat in chats())


def test_the_walk_starts_at_the_newest_end_and_stops_when_caught_up(tms: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_ACTIVE_CONVERSATIONS", "0")  # this test is about the feed only
    for _ in range(120):
        fake_tms.add_ndr(tms)
    jobs.tick(NOW)
    assert (feed_requests(tms), stored()) == (3, 120)  # page 1 for the total, then pages 3 and 2
    fake_tms.add_ndr(tms)  # the sandbox puts a new NDR at the end of the last page
    jobs.tick(NOW + 2 * MINUTE)
    assert (feed_requests(tms), stored()) == (6, 121)  # pages 1, 3 (one new), then 2 (nothing new)
    jobs.tick(NOW + 4 * MINUTE)
    assert feed_requests(tms) == 8  # pages 1 and 3: nothing new, caught up


def test_polling_leaves_requests_for_customer_writes(tms: dict[str, Any], clock: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_ACTIVE_CONVERSATIONS", "0")
    for _ in range(120):
        fake_tms.add_ndr(tms)
    # 18 of the key's 30 requests this minute are already used, so polling may use only 2 more.
    tms_client.SENT_AT[tms_client.key_id(KEY)] = deque([clock["now"]] * 18)
    jobs.tick(NOW)
    assert (feed_requests(tms), jobs.WALK["page"]) == (2, 2)  # pages 1 and 3 read, page 2 next
    clock["now"] += 62  # the minute has passed
    jobs.tick(NOW + 5 / 60 * MINUTE)
    assert (feed_requests(tms), stored(), jobs.WALK["page"]) == (3, 120, None)


def test_the_backlog_is_stored_but_left_to_the_desk(tms: dict[str, Any]) -> None:
    fake_tms.add_ndr(tms, attempted_at="2026-12-21T23:59:00Z")  # failed just before we started watching
    fresh = fake_tms.add_ndr(tms, attempted_at="2026-12-22T00:01:00Z")
    jobs.tick(NOW)
    assert stored() == 2 and [chat["awb"] for chat in chats()] == [fresh["awb"]]


def test_a_customer_who_opted_out_is_not_contacted(tms: dict[str, Any]) -> None:
    ndr = fake_tms.add_ndr(tms)
    db.save_opt_out(db.save_tenant(KEY), ndr["customer"]["phone"])
    jobs.tick(NOW)
    assert stored() == 1 and chats() == []


def test_at_most_max_active_conversations_newest_first(tms: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_ACTIVE_CONVERSATIONS", "2")
    oldest = fake_tms.add_ndr(tms, attempted_at="2026-12-22T03:00:00Z")
    middle = fake_tms.add_ndr(tms, attempted_at="2026-12-22T03:10:00Z")
    newest = fake_tms.add_ndr(tms, attempted_at="2026-12-22T03:20:00Z")
    jobs.tick(NOW)
    assert [chat["awb"] for chat in chats()] == [newest["awb"], middle["awb"]]
    # One goes to the desk, which makes room for the next.
    convo = db.get_conversation(chats()[0]["id"])
    convo["state"] = "HUMAN"
    db.save_conversation(convo)
    jobs.tick(NOW + 2 * MINUTE)
    assert [chat["awb"] for chat in chats()][-1] == oldest["awb"]


# ==========================================
# 3. ONE REMINDER, THEN THE DESK
# ==========================================
def test_exactly_one_reminder_then_handover(tms: dict[str, Any]) -> None:
    fake_tms.add_ndr(tms, city="Bengaluru")  # English only, so one message each time
    jobs.tick(NOW)
    [chat] = chats()
    opening = bot_said(chat["id"])
    jobs.tick(NOW + 59 * MINUTE)
    assert bot_said(chat["id"]) == opening
    jobs.tick(NOW + 61 * MINUTE)
    assert bot_said(chat["id"]) == opening + [text("reminder", "en", brand="boAt")]
    jobs.tick(NOW + 90 * MINUTE)
    assert len(bot_said(chat["id"])) == 2
    jobs.tick(NOW + 122 * MINUTE)
    assert chats()[0]["state"] == "HUMAN" and len(bot_said(chat["id"])) == 2  # the handover sends nothing
    jobs.tick(NOW + 300 * MINUTE)
    assert len(bot_said(chat["id"])) == 2


def test_a_reply_starts_a_new_wait(tms: dict[str, Any]) -> None:
    fake_tms.add_ndr(tms, city="Bengaluru")
    jobs.tick(NOW)
    [chat] = chats()
    conversation.handle_message(chat["id"], "Please come tomorrow evening", NOW + 30 * MINUTE)
    said = bot_said(chat["id"])
    jobs.tick(NOW + 61 * MINUTE)
    assert bot_said(chat["id"]) == said  # the wait restarted at the reply
    jobs.tick(NOW + 91 * MINUTE)
    assert bot_said(chat["id"])[-1] == text("reminder", "en", brand="boAt")


def test_an_eval_conversation_gets_no_reminder(tms: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TMS_API_KEY")  # no polling: the caller of the eval endpoint drives this chat
    ndr = fake_tms.add_ndr(tms)
    started = conversation.start_for_eval(ndr["awb"], "evaluator-key", NOW)
    jobs.tick(NOW + 3 * 60 * MINUTE)
    assert bot_said(started["conversation_id"]) == started["messages"]
    assert chats()[0]["state"] == "OPENED"


# ==========================================
# 4. QUIET HOURS
# ==========================================
def test_no_conversation_starts_in_quiet_hours(tms: dict[str, Any]) -> None:
    fake_tms.add_ndr(tms, attempted_at="2026-12-22T16:30:00Z")  # 22:00 IST
    jobs.tick(NIGHT)
    assert stored() == 1 and chats() == []  # polled and stored, but nobody messaged at night
    jobs.tick(NEXT_MORNING)
    assert len(chats()) == 1


def test_a_reminder_due_at_night_waits_for_the_morning(tms: dict[str, Any]) -> None:
    evening = datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)  # 20:00 IST
    fake_tms.add_ndr(tms, city="Bengaluru", attempted_at="2026-12-22T14:00:00Z")
    jobs.tick(evening)
    [chat] = chats()
    jobs.tick(NIGHT)  # the reminder was due at 21:00 IST
    assert len(bot_said(chat["id"])) == 1
    jobs.tick(NEXT_MORNING)
    assert bot_said(chat["id"])[-1] == text("reminder", "en", brand="boAt")


@pytest.mark.parametrize(
    ("ist_time", "quiet"),
    [("20:59", False), ("21:00", True), ("02:00", True), ("07:59", True), ("08:00", False)],
)
def test_the_quiet_hours_window_crosses_midnight(ist_time: str, quiet: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUIET_HOURS", "21:00-08:00")
    hour, minute = map(int, ist_time.split(":"))
    at = datetime(2026, 12, 22, hour, minute, tzinfo=jobs.IST)
    assert jobs.quiet_hours(at) is quiet


def test_quiet_hours_can_be_off_and_a_bad_value_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUIET_HOURS", "")
    assert jobs.quiet_hours(NIGHT) is False
    monkeypatch.setenv("QUIET_HOURS", "9pm to 8am")
    with pytest.raises(RuntimeError, match="QUIET_HOURS must look like 21:00-08:00"):
        jobs.settings()


# ==========================================
# 5. WRITES LEFT PENDING
# ==========================================
def stop_mid_write(chat_id: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Say yes to a summary, and stop the app after the write is saved but before it is sent."""
    real_send = tms_client.send_saved_write

    def stopped(write: dict[str, Any]) -> tms_client.WriteResult:
        raise ProcessStopped

    monkeypatch.setattr(tms_client, "send_saved_write", stopped)
    with pytest.raises(ProcessStopped):
        conversation.handle_message(chat_id, "Yes", NOW + 3 * MINUTE)
    monkeypatch.setattr(tms_client, "send_saved_write", real_send)


def test_a_write_left_pending_by_a_restart_is_completed_once(tms: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    ndr = fake_tms.add_ndr(tms, city="Bengaluru")
    jobs.tick(NOW)
    [chat] = chats()
    conversation.handle_message(chat["id"], "Please come tomorrow evening", NOW + 2 * MINUTE)
    stop_mid_write(chat["id"], monkeypatch)
    assert chats()[0]["state"] == "WRITING" and posts(tms) == 0

    jobs.tick(NOW + 5 * MINUTE)  # after the restart
    booked = booked_tomorrow_evening()
    assert fake_tms.bookings(tms, ndr["awb"]) == 1 and posts(tms) == 1
    assert bot_said(chat["id"])[-1] == booked and chats()[0]["state"] == "DONE"

    jobs.tick(NOW + 10 * MINUTE)
    assert posts(tms) == 1 and bot_said(chat["id"]).count(booked) == 1


def test_the_job_finishes_an_eval_write_and_the_next_message_hears_it(tms: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TMS_API_KEY")
    ndr = fake_tms.add_ndr(tms, city="Bengaluru")
    chat_id = conversation.start_for_eval(ndr["awb"], "evaluator-key", NOW)["conversation_id"]
    conversation.handle_message(chat_id, "Please come tomorrow evening", NOW + 2 * MINUTE)
    stop_mid_write(chat_id, monkeypatch)
    said = bot_said(chat_id)

    jobs.tick(NOW + 5 * MINUTE)
    assert fake_tms.bookings(tms, ndr["awb"]) == 1
    assert bot_said(chat_id) == said  # nothing sent to a chat the caller drives
    reply = conversation.handle_message(chat_id, "Is it booked?", NOW + 6 * MINUTE)
    assert reply == [booked_tomorrow_evening()] and posts(tms) == 1


# ==========================================
# 6. THE WEBHOOK AND THE LOCK
# ==========================================
def test_the_webhook_brings_the_next_poll_forward(tms: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    fake_tms.add_ndr(tms)
    jobs.tick(NOW)
    assert feed_requests(tms) == 1
    fake_tms.add_ndr(tms)
    monkeypatch.setattr(conversation, "utc_now", lambda: NOW + 10 / 60 * MINUTE)
    response = TestClient(main.app).post("/api/webhooks/ndr", json={"event": "ndr.created"})
    assert response.status_code == 202
    jobs.tick(NOW + 10 / 60 * MINUTE)  # well before the next minute
    assert feed_requests(tms) == 2 and len(chats()) == 2
    # A second call within 15 seconds changes nothing, so the webhook cannot use up the rate limit.
    assert jobs.request_early_poll(NOW + 20 / 60 * MINUTE) is False


def test_only_one_process_runs_the_jobs(clean_db: str) -> None:
    first, second = db.job_lock_connection(), db.job_lock_connection()
    try:
        assert db.try_job_lock(first) is True
        assert db.try_job_lock(second) is False
        first.close()  # the first process stops: Postgres frees its lock
        assert db.try_job_lock(second) is True
    finally:
        first.close()
        second.close()
