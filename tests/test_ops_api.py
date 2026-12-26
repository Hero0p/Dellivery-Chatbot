"""The ops console API: login, the list, one conversation, takeover, desk replies and bookings,
hand back, and the metrics. Against the fake TMS and the test database."""

# ==========================================
# 1. SETUP
# ==========================================
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from src import conversation, db, main, replies
from tests import fake_tms

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tuesday 10:00 IST, the fake TMS's today
KEY = "secret-ops-test-key-123"
PASSWORD = "a-long-test-password"


@pytest.fixture
def ops(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """A client for the console, not logged in. https, because the session cookie is Secure."""
    monkeypatch.setenv("OPS_PASSWORD", PASSWORD)
    monkeypatch.setenv("SESSION_SECRET", "s" * 40)
    monkeypatch.setattr(conversation, "utc_now", lambda: NOW)
    return TestClient(main.app, base_url="https://testserver")


@pytest.fixture
def desk(ops: TestClient, clean_db: str, fake: dict[str, Any]) -> TestClient:
    """A logged-in console, with an empty database and the fake TMS."""
    assert ops.post("/api/ops/login", json={"password": PASSWORD}).status_code == 200
    return ops


def open_chat(fake: dict[str, Any], reason: str = "CUSTOMER_NOT_REACHABLE", city: str = "Bengaluru", language: str | None = None) -> tuple[int, str]:
    """A new NDR, opened as the eval endpoint would: the conversation id and the AWB. With no
    language hint and no city language guessed for Bengaluru, the opening is one English message."""
    ndr = fake_tms.add_ndr(fake, reason=reason, city=city, language=language)
    started = conversation.start_for_eval(ndr["awb"], KEY, NOW)
    return started["conversation_id"], ndr["awb"]


def say(conversation_id: int, text: str) -> list[str]:
    return conversation.handle_message(conversation_id, text, NOW)


def view(desk: TestClient, conversation_id: int) -> dict[str, Any]:
    response = desk.get(f"/api/ops/conversations/{conversation_id}")
    assert response.status_code == 200
    return response.json()


def take_over(desk: TestClient, conversation_id: int) -> None:
    assert desk.post(f"/api/ops/conversations/{conversation_id}/takeover").status_code == 200


def book(desk: TestClient, conversation_id: int, **body: str) -> Any:
    return desk.post(f"/api/ops/conversations/{conversation_id}/book", json=body)


def posts(fake: dict[str, Any]) -> list[str]:
    return [path for method, path, _ in fake["calls"] if method == "POST"]


# ==========================================
# 2. LOGIN
# ==========================================
def test_nothing_without_a_login(ops: TestClient) -> None:
    for path in ("/api/ops/session", "/api/ops/conversations", "/api/ops/conversations/1", "/api/ops/metrics"):
        assert ops.get(path).status_code == 401
    for action in ("takeover", "handback"):
        assert ops.post(f"/api/ops/conversations/1/{action}").status_code == 401
    assert ops.post("/api/ops/conversations/1/messages", json={"text": "Hello"}).status_code == 401
    assert ops.post("/api/ops/conversations/1/book", json={"action": "rto"}).status_code == 401


def test_the_right_password_gives_a_secure_session_cookie(ops: TestClient) -> None:
    assert ops.post("/api/ops/login", json={"password": "wrong"}).status_code == 401
    response = ops.post("/api/ops/login", json={"password": PASSWORD})

    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert cookie.startswith("ops_session=") and "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert PASSWORD not in response.headers["set-cookie"]
    assert ops.get("/api/ops/session").status_code == 200


def test_a_forged_or_expired_session_is_refused(ops: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    ops.cookies.set("ops_session", "9999999999.0123456789abcdef", domain="testserver")
    assert ops.get("/api/ops/session").status_code == 401

    ops.cookies.clear()
    ops.post("/api/ops/login", json={"password": PASSWORD})
    later = main.clock() + main.SESSION_SECONDS + 1
    monkeypatch.setattr(main, "clock", lambda: later)
    assert ops.get("/api/ops/session").status_code == 401


def test_logout_ends_the_session(ops: TestClient) -> None:
    ops.post("/api/ops/login", json={"password": PASSWORD})
    assert ops.post("/api/ops/logout").status_code == 200
    assert ops.get("/api/ops/session").status_code == 401


def test_a_wrong_password_is_not_echoed_or_logged(ops: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    response = ops.post("/api/ops/login", json={"password": "my-secret-guess"})
    assert "my-secret-guess" not in response.text and "my-secret-guess" not in caplog.text


# ==========================================
# 3. THE LIST AND ONE CONVERSATION
# ==========================================
def test_needs_human_comes_first_and_the_filters_work(desk: TestClient, fake: dict[str, Any]) -> None:
    waiting, _ = open_chat(fake, city="Chennai")
    handed, _ = open_chat(fake, reason="ADDRESS_ISSUE")
    newest, _ = open_chat(fake, reason="COD_NOT_READY")
    say(handed, "I want to talk to a human")
    say(waiting, "Kal shaam aa jao")  # newer activity than the handover, and still listed after it

    listed = desk.get("/api/ops/conversations").json()
    assert [row["id"] for row in listed["conversations"]][:2] == [handed, waiting]
    assert listed["conversations"][0]["needs_human"] is True and listed["total"] == 3
    assert listed["options"]["reason"] == ["ADDRESS_ISSUE", "COD_NOT_READY", "CUSTOMER_NOT_REACHABLE"]
    assert listed["options"]["city"] == ["Bengaluru", "Chennai"]

    def ids(**query: str) -> list[int]:
        return [row["id"] for row in desk.get("/api/ops/conversations", params=query).json()["conversations"]]

    assert ids(status="needs_human") == [handed]
    assert ids(reason="COD_NOT_READY") == [newest]
    assert ids(city="Chennai") == [waiting]
    assert ids(language="en") == [handed]  # the other customer wrote in Hinglish, the third not at all
    take_over(desk, handed)
    assert ids(status="needs_human") == [] and ids(status="taken_over") == [handed]


def test_a_flagged_chat_comes_after_needs_human_and_is_marked_reviewed(desk: TestClient, fake: dict[str, Any]) -> None:
    quiet, _ = open_chat(fake)
    flagged, _ = open_chat(fake)
    handed, _ = open_chat(fake)
    say(flagged, "Come tomorrow evening you idiots")  # rude, but the bot goes on and flags it
    say(handed, "I want to talk to a human")
    say(quiet, "Kal shaam aa jao")  # the newest activity, listed after both

    rows = desk.get("/api/ops/conversations").json()["conversations"]
    assert [row["id"] for row in rows] == [handed, flagged, quiet]
    assert (rows[1]["needs_review"], rows[1]["review_reason"]) == (True, "RUDE")
    assert [row["id"] for row in desk.get("/api/ops/conversations", params={"status": "needs_review"}).json()["conversations"]] == [flagged]

    assert desk.post(f"/api/ops/conversations/{flagged}/reviewed").status_code == 200
    assert view(desk, flagged)["needs_review"] is False
    assert desk.post("/api/ops/conversations/999999/reviewed").status_code == 404


def test_an_unknown_filter_value_is_refused(desk: TestClient) -> None:
    assert desk.get("/api/ops/conversations", params={"status": "LOST"}).status_code == 422


def test_one_conversation_shows_chat_shipment_timeline_and_writes(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, awb = open_chat(fake)
    say(chat, "Kal shaam aa jao")
    say(chat, "Haan")

    shown = view(desk, chat)
    assert [message["sender"] for message in shown["messages"]] == ["bot", "customer", "bot", "customer", "bot"]
    assert shown["raw"]["awb"] == awb and shown["state"] == "DONE"
    assert [(write["action"], write["status"]) for write in shown["writes"]] == [("reattempt", "CONFIRMED")]
    assert "TMS_WRITE_CONFIRMED" in [event["type"] for event in shown["timeline"]]
    # Days and slots the desk may book come from the server, so the console has no date rules.
    assert shown["days"][0] == {"date": "2026-12-22", "label": "today (Tue 22 Dec)", "slots": ["afternoon", "evening"]}
    assert shown["can_take_over"] is True and shown["can_book"] == []


def test_no_tms_key_or_idempotency_key_is_returned(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake)
    say(chat, "Kal shaam aa jao")
    say(chat, "Haan")
    with db.connection() as conn:
        idempotency_key = conn.execute("SELECT idempotency_key FROM tms_writes").fetchone()["idempotency_key"]

    for response in (desk.get(f"/api/ops/conversations/{chat}"), desk.get("/api/ops/conversations"), desk.get("/api/ops/metrics")):
        assert KEY not in response.text and idempotency_key not in response.text and "encrypted_key" not in response.text


def test_an_unknown_conversation_is_404(desk: TestClient) -> None:
    assert desk.get("/api/ops/conversations/999").status_code == 404
    assert desk.post("/api/ops/conversations/999/takeover").status_code == 404


# ==========================================
# 4. TAKEOVER: THE BOT STAYS SILENT
# ==========================================
def test_the_bot_stays_silent_during_a_takeover(desk: TestClient, fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    chat, awb = open_chat(fake)
    take_over(desk, chat)

    # The customer writes, even a clear booking and a yes: no reply, no write, still with the desk.
    assert say(chat, "Kal shaam aa jao") == []
    assert say(chat, "Haan") == []
    monkeypatch.setenv("EVAL_HOOKS_ENABLED", "true")
    assert desk.post(f"/api/eval/conversations/{chat}/messages", json={"text": "Hello?"}).json() == {"messages": []}
    assert posts(fake) == [] and fake["shipments"][awb]["next_attempt"] is None

    shown = view(desk, chat)
    assert shown["state"] == "HUMAN" and shown["taken_over"] is True and shown["needs_human"] is False
    assert shown["can_book"] == ["reattempt", "address", "prepaid", "rto"]  # the usual booking first
    assert [message["sender"] for message in shown["messages"]] == ["bot", "customer", "customer", "customer"]
    assert "TAKEN_OVER" in [event["type"] for event in shown["timeline"]]


def test_no_reminder_during_a_takeover(desk: TestClient, fake: dict[str, Any]) -> None:
    ndr = fake_tms.add_ndr(fake)
    db.save_shipments(db.save_tenant(KEY), [ndr])
    chat = db.start_conversation(db.shipment_id_for(db.save_tenant(KEY), ndr["ndr_id"]), proactive=True)
    conversation.open_conversation(chat, NOW)
    assert db.get_conversation(chat)["remind_at"] is not None
    take_over(desk, chat)

    assert db.get_conversation(chat)["remind_at"] is None
    assert db.due_reminders(NOW + timedelta(days=1)) == []
    assert conversation.remind(chat, NOW + timedelta(days=1), may_message=True) == []


def test_stop_during_a_takeover_is_final_for_the_desk_too(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, awb = open_chat(fake)
    take_over(desk, chat)

    assert say(chat, "STOP") == [replies.render("opt_out_done", "en")]
    assert fake["shipments"][awb]["opted_out"] is True
    reply = desk.post(f"/api/ops/conversations/{chat}/messages", json={"text": "Sorry to bother you"})
    assert reply.status_code == 409 and "opted out" in reply.json()["detail"]
    assert book(desk, chat, action="reattempt", date="2026-12-23", slot="evening").status_code == 409
    assert view(desk, chat)["can_take_over"] is False


def test_a_stop_on_another_order_shows_as_opted_out_here(desk: TestClient, fake: dict[str, Any]) -> None:
    # Bug: the list and the view went by this conversation's state only, so a customer who said STOP
    # on another order still showed as "needs human" here, with a Take over button the server refuses.
    first, _ = open_chat(fake)
    ndr = fake_tms.add_ndr(fake, city="Bengaluru")
    ndr["customer"]["phone"] = fake["ndrs"][0]["customer"]["phone"]  # the same customer, a second order
    second = conversation.start_for_eval(ndr["awb"], KEY, NOW)["conversation_id"]
    say(second, "I want to talk to a human")
    say(first, "STOP")

    row = next(row for row in desk.get("/api/ops/conversations").json()["conversations"] if row["id"] == second)
    assert row["opted_out"] is True and row["needs_human"] is False
    shown = view(desk, second)
    assert shown["opted_out"] is True and shown["needs_human"] is False and shown["can_take_over"] is False

    def ids(status: str) -> list[int]:
        return [row["id"] for row in desk.get("/api/ops/conversations", params={"status": status}).json()["conversations"]]

    assert ids("needs_human") == [] and sorted(ids("OPTED_OUT")) == sorted([first, second])


def test_an_opted_out_conversation_cannot_be_taken_over(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake)
    say(chat, "STOP")
    assert desk.post(f"/api/ops/conversations/{chat}/takeover").status_code == 409


def test_taking_over_twice_changes_nothing(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake)
    take_over(desk, chat)
    take_over(desk, chat)
    assert [event["type"] for event in view(desk, chat)["timeline"]].count("TAKEN_OVER") == 1


# ==========================================
# 5. DESK REPLIES
# ==========================================
def test_the_desk_can_reply_once_it_has_taken_over(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake)
    early = desk.post(f"/api/ops/conversations/{chat}/messages", json={"text": "Hi, this is Ritu"})
    assert early.status_code == 409

    take_over(desk, chat)
    assert desk.post(f"/api/ops/conversations/{chat}/messages", json={"text": "Hi, this is Ritu"}).status_code == 200
    assert view(desk, chat)["messages"][-1] | {"sent_at": None} == {"id": 2, "sender": "agent", "text": "Hi, this is Ritu", "sent_at": None}


@pytest.mark.parametrize("promise", ["We will refund you", "You get 20% off", "Free delivery next time", "मैं आपको डिस्काउंट दूँगा"])
def test_the_promise_guard_applies_to_the_desk(desk: TestClient, fake: dict[str, Any], promise: str) -> None:
    chat, _ = open_chat(fake)
    take_over(desk, chat)
    response = desk.post(f"/api/ops/conversations/{chat}/messages", json={"text": promise})
    assert response.status_code == 422
    assert [message["sender"] for message in view(desk, chat)["messages"]] == ["bot"]


# ==========================================
# 6. DESK BOOKINGS, THROUGH THE SAME SAFE WRITE
# ==========================================
def test_a_desk_booking_writes_once_even_on_a_double_click(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, awb = open_chat(fake)
    take_over(desk, chat)

    first = book(desk, chat, action="reattempt", date="2026-12-23", slot="evening")
    second = book(desk, chat, action="reattempt", date="2026-12-23", slot="evening")

    assert first.json()["status"] == second.json()["status"] == "CONFIRMED"
    assert fake_tms.bookings(fake, awb) == 1 and len(posts(fake)) == 1
    assert fake["shipments"][awb]["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM tms_writes").fetchone()["n"] == 1
    assert "DESK_BOOKING" in [event["type"] for event in view(desk, chat)["timeline"]]


def test_a_booking_needs_a_takeover_first(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake)
    response = book(desk, chat, action="reattempt", date="2026-12-23", slot="evening")
    assert response.status_code == 409 and posts(fake) == []


def test_desk_bookings_follow_the_bots_date_rules(desk: TestClient, fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    chat, _ = open_chat(fake)
    take_over(desk, chat)
    # A slot already started today, a past day, beyond today+3, and no date at all.
    for date, slot in (("2026-12-22", "morning"), ("2026-12-21", "evening"), ("2026-12-26", "evening"), ("not-a-date", "evening")):
        assert book(desk, chat, action="reattempt", date=date, slot=slot).status_code == 422
    friday = datetime(2026, 12, 25, 4, 30, tzinfo=timezone.utc)  # so Sunday 27 Dec is inside the window
    monkeypatch.setattr(conversation, "utc_now", lambda: friday)
    assert book(desk, chat, action="reattempt", date="2026-12-27", slot="morning").status_code == 422
    assert "2026-12-27" not in [day["date"] for day in view(desk, chat)["days"]]
    assert posts(fake) == []


def test_an_unserviceable_pincode_is_refused_before_anything_is_saved(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake, reason="ADDRESS_ISSUE")
    take_over(desk, chat)

    assert book(desk, chat, action="address", line1="B-204 Lake View", pincode="12345").status_code == 422
    refused = book(desk, chat, action="address", line1="B-204 Lake View", pincode="999999")
    assert refused.status_code == 200 and refused.json()["status"] == "REJECTED" and "not serviceable" in refused.json()["message"]
    assert posts(fake) == [] and view(desk, chat)["writes"] == []


def test_an_address_then_a_reattempt_by_the_desk(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, awb = open_chat(fake, reason="ADDRESS_ISSUE")
    take_over(desk, chat)

    assert book(desk, chat, action="address", line1="B-204 Lake View", landmark="Near Hanuman mandir", pincode="411014").json()["status"] == "CONFIRMED"
    assert book(desk, chat, action="reattempt", date="2026-12-24", slot="morning").json()["status"] == "CONFIRMED"
    shipment = fake["shipments"][awb]
    assert shipment["address"]["line1"] == "B-204 Lake View" and shipment["address"]["pincode"] == "411014"
    assert shipment["next_attempt"] == {"date": "2026-12-24", "slot": "morning"}


def test_after_a_desk_rto_nothing_more_is_booked(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake, reason="CUSTOMER_REFUSED")
    take_over(desk, chat)

    assert book(desk, chat, action="rto").json()["status"] == "CONFIRMED"
    assert book(desk, chat, action="rto").json()["status"] == "CONFIRMED"  # a second click writes nothing
    assert book(desk, chat, action="reattempt", date="2026-12-23", slot="evening").status_code == 409
    assert len(posts(fake)) == 1 and view(desk, chat)["can_book"] == []


def test_a_pending_write_blocks_the_next_booking_and_the_hand_back(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, awb = open_chat(fake)
    take_over(desk, chat)
    fake["plan"] = ["500"] * 4  # every try of the first booking fails

    pending = book(desk, chat, action="reattempt", date="2026-12-23", slot="evening")
    assert pending.json()["status"] == "PENDING" and "not confirmed it yet" in pending.json()["message"]
    assert book(desk, chat, action="reattempt", date="2026-12-24", slot="morning").status_code == 409
    assert desk.post(f"/api/ops/conversations/{chat}/handback").status_code == 409
    assert view(desk, chat)["write_pending"] is True and fake["shipments"][awb]["next_attempt"] is None


# ==========================================
# 7. HAND BACK
# ==========================================
def test_after_hand_back_the_bot_answers_again(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake)
    say(chat, "Kal shaam aa jao")  # a summary is shown, then the desk takes over
    take_over(desk, chat)
    assert desk.post(f"/api/ops/conversations/{chat}/handback").status_code == 200

    shown = view(desk, chat)
    assert shown["state"] == "COLLECTING" and shown["taken_over"] is False and shown["draft"] == []
    # The old summary was dropped, so a yes now books nothing: it answers no summary just shown.
    assert say(chat, "Haan") != [] and posts(fake) == []
    assert say(chat, "Parso subah aa jao")[0].startswith("Please confirm")


def test_after_a_desk_booking_hand_back_leaves_it_done(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake)
    take_over(desk, chat)
    book(desk, chat, action="reattempt", date="2026-12-23", slot="evening")
    desk.post(f"/api/ops/conversations/{chat}/handback")

    assert view(desk, chat)["state"] == "DONE"
    assert say(chat, "Thanks") == [replies.render("done_ack", "en")]


def test_hand_back_needs_a_takeover(desk: TestClient, fake: dict[str, Any]) -> None:
    chat, _ = open_chat(fake)
    assert desk.post(f"/api/ops/conversations/{chat}/handback").status_code == 409


# ==========================================
# 8. METRICS, AGAINST A DATASET COUNTED BY HAND
# ==========================================
T0 = datetime(2026, 12, 21, 4, 30, tzinfo=timezone.utc)


def add_conversation(tenant_id: int, n: int, state: str, sent: bool = True) -> int:
    """A conversation written straight into the tables, with the bot's first message at T0."""
    with db.connection() as conn:
        shipment_id = conn.execute(
            "INSERT INTO shipments (tenant_id, awb, ndr_id, reason, brand, phone, raw)"
            " VALUES (%s, %s, %s, 'CUSTOMER_NOT_REACHABLE', 'boAt', %s, '{}') RETURNING id",
            (tenant_id, f"M{n}", f"NDR-M{n}", f"90000{n:05d}"),
        ).fetchone()["id"]
        conversation_id = conn.execute(
            "INSERT INTO conversations (shipment_id, state, token) VALUES (%s, %s, %s) RETURNING id",
            (shipment_id, state, f"token-{n}"),
        ).fetchone()["id"]
        if sent:
            conn.execute(
                "INSERT INTO messages (conversation_id, sender, text, sent_at) VALUES (%s, 'bot', 'Hi', %s)",
                (conversation_id, T0),
            )
    return conversation_id


def add_write(conversation_id: int, action: str, status: str, minutes: int) -> None:
    with db.connection() as conn:
        conn.execute(
            "INSERT INTO tms_writes (conversation_id, action, payload, idempotency_key, status, updated_at)"
            " VALUES (%s, %s, '{}', %s, %s, %s)",
            (conversation_id, action, f"key-{conversation_id}-{action}-{minutes}", status, T0 + timedelta(minutes=minutes)),
        )


def test_metrics_match_a_count_by_hand(desk: TestClient) -> None:
    tenant_id = db.save_tenant(KEY)
    one = add_conversation(tenant_id, 1, "DONE")
    add_write(one, "reattempt", "CONFIRMED", 10)  # booked in 10 minutes
    db.save_llm_call(one, "m", 100, 10, 0.001)
    two = add_conversation(tenant_id, 2, "DONE")
    add_write(two, "address", "CONFIRMED", 5)  # not a final outcome on its own
    add_write(two, "reattempt", "CONFIRMED", 30)  # booked in 30 minutes
    add_write(two, "reattempt", "CONFIRMED", 120)  # a later change of mind does not move the time
    three = add_conversation(tenant_id, 3, "DONE")
    add_write(three, "rto", "CONFIRMED", 20)  # resolved by an RTO in 20 minutes, not booked
    four = add_conversation(tenant_id, 4, "OPTED_OUT")
    add_write(four, "opt_out", "PENDING", 1)  # resolved, but no time until the TMS confirms
    five = add_conversation(tenant_id, 5, "COLLECTING")
    add_write(five, "reattempt", "REJECTED", 3)  # contacted only
    db.save_llm_call(five, "m", 100, 10, 0.002)
    add_conversation(tenant_id, 6, "OPTED_OUT", sent=False)  # opted out before: never contacted
    seven = add_conversation(tenant_id, 7, "DONE")
    add_write(seven, "reattempt", "CONFIRMED", 40)
    db.save_llm_call(seven, "m", 100, 10, 0.004)
    eight = add_conversation(tenant_id, 8, "HUMAN")
    add_write(eight, "prepaid", "CONFIRMED", 15)  # paid online but no re-attempt yet: not resolved

    every = desk.get("/api/ops/metrics").json()
    assert {name: every[name] for name in ("contacted", "resolved", "booked", "booked_pct", "median_resolve_seconds")} == {
        "contacted": 7, "resolved": 5, "booked": 3, "booked_pct": 42.9, "median_resolve_seconds": 1500.0,  # 10, 20, 30, 40 min
    }
    assert every["llm_cost_usd"] == pytest.approx(0.007)
    assert every["cost_per_booking_usd"] == pytest.approx(0.007 / 3)
    assert every["cost_per_booking_inr"] == pytest.approx(0.007 / 3 * main.INR_PER_USD)


def test_metrics_with_nothing_yet(desk: TestClient) -> None:
    metrics = desk.get("/api/ops/metrics").json()
    assert metrics["contacted"] == 0 and metrics["booked_pct"] is None and metrics["median_resolve_seconds"] is None
    assert metrics["cost_per_booking_usd"] is None and metrics["llm_cost_usd"] == 0


# ==========================================
# 9. STARTUP REFUSES A WEAK LOGIN
# ==========================================
@pytest.mark.parametrize(
    "password, secret, problem",
    [
        ("change-me", "s" * 40, "OPS_PASSWORD"),
        ("short", "s" * 40, "OPS_PASSWORD"),
        ("a-long-enough-password", "too-short", "SESSION_SECRET"),
    ],
)
def test_startup_refuses_a_weak_login(monkeypatch: pytest.MonkeyPatch, password: str, secret: str, problem: str) -> None:
    monkeypatch.setenv("OPS_PASSWORD", password)
    monkeypatch.setenv("SESSION_SECRET", secret)
    with pytest.raises(RuntimeError, match=problem):
        main.check_ops_settings()
