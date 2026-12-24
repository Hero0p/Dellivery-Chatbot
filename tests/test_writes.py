"""The safe write sequence: save the write and its key, commit, call the TMS, retry with the same key.
The rule under test everywhere: one decision, at most one booking."""

# ==========================================
# 1. SETUP
# ==========================================
from datetime import date, timedelta
from typing import Any

from src import db, tms_client
from tests import fake_tms

TOMORROW = date(2026, 12, 23)  # the fake TMS's today is Tuesday 22 December 2026


def write_row(write_id: int) -> dict[str, Any]:
    with db.connection() as conn:
        return conn.execute("SELECT * FROM tms_writes WHERE id = %s", (write_id,)).fetchone()


def our_timeline(shipment_id: int) -> list[str]:
    with db.connection() as conn:
        rows = conn.execute("SELECT type FROM timeline_events WHERE shipment_id = %s ORDER BY id", (shipment_id,)).fetchall()
    return [r["type"] for r in rows]


def posts(fake: dict[str, Any]) -> list[str]:
    """The idempotency key of every write that reached the TMS."""
    return [key for method, _, key in fake["calls"] if method == "POST"]


def save_write_without_sending(conversation: dict[str, Any], day: date, slot: str) -> dict[str, Any]:
    """What safe_write saves in step 1, as if the app then crashed before calling the TMS."""
    details = {"date": day.isoformat(), "slot": slot}
    key = tms_client.make_idempotency_key(conversation["tenant_id"], conversation["awb"], "reattempt", details, 1)
    return db.insert_write(conversation["id"], "reattempt", tms_client.build_payload("reattempt", details, key), key)


# ==========================================
# 2. FAILURES ON THE WAY: ONE BOOKING
# ==========================================
def test_500_500_then_success_books_once(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    fake["plan"] = ["500", "500"]
    result = tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    assert result["status"] == "CONFIRMED"
    assert fake_tms.bookings(fake, conversation["awb"]) == 1
    assert len(posts(fake)) == 3 and len(set(posts(fake))) == 1  # three tries, one key
    assert write_row(result["write_id"])["tries"] == 3
    assert our_timeline(conversation["shipment_id"]) == ["TMS_WRITE_CONFIRMED"]


def test_write_applied_but_response_lost_books_once(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    fake["plan"] = ["lose_response"]
    result = tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    # The retry reused the key, so the TMS replayed its first answer instead of booking again.
    assert result["status"] == "CONFIRMED"
    assert fake_tms.bookings(fake, conversation["awb"]) == 1
    assert len(posts(fake)) == 2 and len(set(posts(fake))) == 1


def test_every_response_lost_is_found_in_the_timeline(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    fake["plan"] = ["lose_response"] + ["timeout"] * (tms_client.MAX_TRIES - 1)
    result = tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    assert result["status"] == "CONFIRMED"
    assert fake_tms.bookings(fake, conversation["awb"]) == 1
    with db.connection() as conn:
        event = conn.execute("SELECT details FROM timeline_events WHERE shipment_id = %s", (conversation["shipment_id"],)).fetchone()
    assert event["details"]["found_by"] == "timeline"


def test_tms_down_leaves_the_write_pending_until_the_job_finishes_it(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    # Every try fails, and so does the check of the shipment afterwards.
    fake["plan"] = ["500"] * tms_client.MAX_TRIES * 2
    result = tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    assert result["status"] == "PENDING"
    assert write_row(result["write_id"])["last_error"] == "INTERNAL"
    assert fake_tms.bookings(fake, conversation["awb"]) == 0

    finished = tms_client.finish_pending_writes(min_age_seconds=0)
    assert [r["status"] for r in finished] == ["CONFIRMED"]
    assert tms_client.finish_pending_writes(min_age_seconds=0) == []
    assert fake_tms.bookings(fake, conversation["awb"]) == 1


def test_crash_after_step_1_is_finished_later_once(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    write = save_write_without_sending(conversation, TOMORROW, "morning")
    assert posts(fake) == []

    assert [r["status"] for r in tms_client.finish_pending_writes(min_age_seconds=0)] == ["CONFIRMED"]
    assert tms_client.finish_pending_writes(min_age_seconds=0) == []
    assert fake_tms.bookings(fake, conversation["awb"]) == 1
    assert write_row(write["id"])["status"] == "CONFIRMED"


def test_crash_after_the_tms_call_is_finished_later_once(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    write = save_write_without_sending(conversation, TOMORROW, "morning")
    # The TMS booked it, then the app died before saving the answer.
    tms_client.send_write("test-key-A", write["awb"], write["action"], write["payload"], write["idempotency_key"])

    assert [r["status"] for r in tms_client.finish_pending_writes(min_age_seconds=0)] == ["CONFIRMED"]
    assert fake_tms.bookings(fake, conversation["awb"]) == 1


def test_a_fresh_pending_write_is_left_to_the_chat_sending_it(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    save_write_without_sending(conversation, TOMORROW, "morning")
    assert tms_client.finish_pending_writes(min_age_seconds=60) == []
    assert posts(fake) == []


# ==========================================
# 3. DECISIONS
# ==========================================
def test_a_repeated_yes_sends_nothing_new(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    first = tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    again = tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    assert again == first
    assert len(posts(fake)) == 1


def test_a_change_of_mind_is_a_new_write_that_replaces_the_booking(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    with db.connection() as conn:
        conn.execute("UPDATE conversations SET decision_number = decision_number + 1 WHERE id = %s", (conversation["id"],))
    later = TOMORROW + timedelta(days=1)
    result = tms_client.schedule_reattempt(conversation["id"], later, "morning")
    assert result["status"] == "CONFIRMED"
    assert len(set(posts(fake))) == 2
    assert fake["shipments"][conversation["awb"]]["next_attempt"] == {"date": later.isoformat(), "slot": "morning"}


def test_a_confirmed_rto_is_final(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    assert tms_client.mark_rto(conversation["id"], "Customer refused")["status"] == "CONFIRMED"
    result = tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    assert result == {"write_id": None, "status": "REJECTED", "error_code": "RTO_FINAL"}
    assert len(posts(fake)) == 1


# ==========================================
# 4. REAL ANSWERS FROM THE TMS
# ==========================================
def test_a_bad_date_is_rejected_without_retrying(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    result = tms_client.schedule_reattempt(conversation["id"], TOMORROW + timedelta(days=5), "evening")
    assert result["status"] == "REJECTED" and result["error_code"] == "BAD_DATE"
    assert len(posts(fake)) == 1
    assert our_timeline(conversation["shipment_id"]) == ["TMS_WRITE_REJECTED"]


def test_a_sunday_inside_the_window_gets_its_own_code(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    # Seen on the sandbox on Thursday 2026-12-24: 422 SUNDAY, not BAD_DATE (tms_notes Q7).
    fake["today"] = date(2026, 12, 24)
    result = tms_client.schedule_reattempt(conversation["id"], date(2026, 12, 27), "evening")
    assert result["status"] == "REJECTED" and result["error_code"] == "SUNDAY"


def test_an_opted_out_shipment_is_rejected(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    fake["shipments"][conversation["awb"]]["opted_out"] = True
    result = tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    assert result["status"] == "REJECTED" and result["error_code"] == "OPTED_OUT"


def test_an_unserviceable_pincode_is_refused_before_anything_is_saved(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    result = tms_client.update_address(conversation["id"], "Flat 2, New Road", "near the temple", "Pune", "999999")
    assert result == {"write_id": None, "status": "REJECTED", "error_code": "NOT_SERVICEABLE"}
    assert posts(fake) == []
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM tms_writes").fetchone()["n"] == 0


def test_an_address_update_is_confirmed(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    result = tms_client.update_address(conversation["id"], "Flat 2, New Road", "near the temple", "Pune", "411002")
    assert result["status"] == "CONFIRMED"
    assert fake["shipments"][conversation["awb"]]["address"]["pincode"] == "411002"


def test_a_replay_of_another_outcome_is_never_called_done(conversation: dict[str, Any], fake: dict[str, Any]) -> None:
    """If the TMS answers a key with a booking we did not send (Q5), the write is not confirmed."""
    details = {"date": TOMORROW.isoformat(), "slot": "evening"}
    key = tms_client.make_idempotency_key(conversation["tenant_id"], conversation["awb"], "reattempt", details, 1)
    fake["saved_replies"][key] = (200, {"awb": conversation["awb"], "status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": TOMORROW.isoformat(), "slot": "morning"}})
    result = tms_client.schedule_reattempt(conversation["id"], TOMORROW, "evening")
    assert result["status"] == "REJECTED" and result["error_code"] == "REPLY_MISMATCH"
