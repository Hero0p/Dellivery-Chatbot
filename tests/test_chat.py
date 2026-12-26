"""The customer's chat screen: its two endpoints, the quick-reply buttons in every language, and
the console's demo button. Against the fake TMS and the test database."""

# ==========================================
# 1. SETUP
# ==========================================
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from src import conversation, db, extract, main, parsing, replies
from tests import fake_tms

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tuesday 10:00 IST, the fake TMS's today
KEY = "secret-chat-test-key-123"
LANGUAGES = ("en", "hinglish", "hi", "ta")


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, clean_db: str, fake: dict[str, Any]) -> TestClient:
    """The app, with an empty database, the fake TMS and the clock at NOW. Not logged in to the console."""
    monkeypatch.setattr(conversation, "utc_now", lambda: NOW)
    monkeypatch.setenv("OPS_PASSWORD", "a-long-test-password")
    monkeypatch.setenv("SESSION_SECRET", "s" * 40)
    return TestClient(main.app, base_url="https://testserver")


def open_chat(fake: dict[str, Any], reason: str = "CUSTOMER_NOT_REACHABLE", language: str | None = "en") -> str:
    """A new NDR, opened as the eval endpoint would, and the token of its chat link."""
    ndr = fake_tms.add_ndr(fake, reason=reason, language=language)
    return token_of(conversation.start_for_eval(ndr["awb"], KEY, NOW)["conversation_id"])


def token_of(conversation_id: int) -> str:
    with db.connection() as conn:
        return conn.execute("SELECT token FROM conversations WHERE id = %s", (conversation_id,)).fetchone()["token"]


def tap(app: TestClient, token: str, text: str) -> dict[str, Any]:
    response = app.post(f"/api/chat/{token}/messages", json={"text": text})
    assert response.status_code == 200
    return response.json()


def state_of(token: str) -> dict[str, Any]:
    return db.get_conversation(db.conversation_for_token(token))


# ==========================================
# 2. THE TWO ENDPOINTS
# ==========================================
def test_a_chat_link_shows_its_own_conversation_and_nothing_private(app: TestClient, fake: dict[str, Any]) -> None:
    mine, other = open_chat(fake), open_chat(fake, reason="ADDRESS_ISSUE")
    tap(app, other, "Hello?")

    view = app.get(f"/api/chat/{mine}").json()
    assert [message["sender"] for message in view["messages"]] == ["bot"]
    assert view["messages"][0]["text"].startswith("Hi Test Customer, this is Dellivery")
    assert view["brand"] == "boAt" and view["labels"]["chat_send"] == "Send"
    # Tuesday 10:00 IST: today's afternoon is still open, so today is offered.
    assert view["quick_replies"] == ["Today", "Tomorrow", "Thursday", "Friday"]
    page = app.get(f"/api/chat/{mine}").text
    assert KEY not in page and fake["ndrs"][0]["customer"]["phone"] not in page and fake["ndrs"][0]["awb"] not in page


@pytest.mark.parametrize("token", ["not-a-real-token-but-long-enough", "short", "x" * 65])
def test_an_unknown_link_is_a_404(app: TestClient, token: str) -> None:
    assert app.get(f"/api/chat/{token}").status_code == 404
    assert app.post(f"/api/chat/{token}/messages", json={"text": "Hi"}).status_code == 404


def test_a_typed_message_goes_through_handle_message_and_books_once(app: TestClient, fake: dict[str, Any]) -> None:
    token = open_chat(fake)
    view = tap(app, token, "Kal shaam aa jao")
    assert (view["messages"][-2]["sender"], view["messages"][-2]["text"]) == ("customer", "Kal shaam aa jao")
    assert view["messages"][-1]["text"].startswith("Please confirm kijiye:")
    assert view["quick_replies"] == ["Haan", "Nahi"]

    assert app.post(f"/api/chat/{token}/messages", json={"text": ""}).status_code == 422
    view = tap(app, token, "Haan")
    assert view["messages"][-1]["text"].startswith("Aapki delivery kal")
    assert view["quick_replies"] == []
    assert fake_tms.bookings(fake, fake["ndrs"][0]["awb"]) == 1


# ==========================================
# 3. QUICK REPLIES
# ==========================================
@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_button_is_read_back_locally_as_what_it_says(lang: str) -> None:
    """Every day of the week, as "now": each day button names its own date, each slot button its slot,
    and yes and no are bare answers. All local, so a tap never needs Gemini."""
    for days_later in range(7):
        now = NOW + timedelta(days=days_later)
        for day in parsing.bookable_days(now):
            found = extract.understand(replies.day_button(day, now, lang))
            assert (found["source"], found["intent"]) == ("local", "reschedule")
            assert parsing.resolve_day(found["day"], now) == day
    for slot in parsing.SLOTS:
        found = extract.understand(replies.slot_button(slot, lang))
        assert (found["source"], found["intent"], found["slot"]) == ("local", "reschedule", slot)
    assert extract.understand(replies.render("button_yes", lang))["intent"] == "confirm"
    assert extract.understand(replies.render("button_no", lang))["intent"] == "deny"


@pytest.mark.parametrize("lang", LANGUAGES)
def test_buttons_alone_book_a_delivery_in_every_language(app: TestClient, fake: dict[str, Any], fake_gemini: dict[str, Any], lang: str) -> None:
    token = open_chat(fake, language=lang)
    first = app.get(f"/api/chat/{token}").json()["quick_replies"]
    assert first[0] == replies.day_button(NOW.astimezone(parsing.IST).date(), NOW, lang)

    slots = tap(app, token, first[0])["quick_replies"]  # today
    assert slots == [replies.slot_button("afternoon", lang), replies.slot_button("evening", lang)]
    yes_no = tap(app, token, slots[-1])["quick_replies"]  # evening
    assert yes_no == [replies.render("button_yes", lang), replies.render("button_no", lang)]
    done = tap(app, token, yes_no[0])

    shipment = fake["shipments"][fake["ndrs"][0]["awb"]]
    assert shipment["next_attempt"] == {"date": "2026-12-22", "slot": "evening"}
    assert done["quick_replies"] == [] and state_of(token)["state"] == "DONE"
    assert done["labels"]["chat_send"] == replies.render("chat_send", lang)
    assert state_of(token)["language"] == lang  # a tap never switched the chat to another language
    assert fake_gemini["sent"] == []


def test_yes_and_no_buttons_answer_the_cash_and_refusal_questions(app: TestClient, fake: dict[str, Any]) -> None:
    cod = open_chat(fake, reason="COD_NOT_READY", language="hi")
    assert app.get(f"/api/chat/{cod}").json()["quick_replies"] == ["हाँ", "नहीं"]
    assert tap(app, cod, "हाँ")["quick_replies"] == ["हाँ", "नहीं"]  # yes, pay online: the summary to confirm
    assert tap(app, cod, "हाँ")["quick_replies"][0] == "आज"  # prepaid is written, and a day is still needed
    assert fake["shipments"][fake["ndrs"][0]["awb"]]["payment_mode"] == "PREPAID_PENDING"

    refused = open_chat(fake, reason="CUSTOMER_REFUSED", language="ta")
    summary = tap(app, refused, "இல்லை")  # no, I do not want it: confirm the return once
    assert summary["quick_replies"] == ["ஆம்", "இல்லை"]
    tap(app, refused, "ஆம்")
    assert fake["shipments"][fake["ndrs"][1]["awb"]]["status"] == "RTO_CONFIRMED"


def test_the_no_button_answers_the_landmark_question(app: TestClient, fake: dict[str, Any]) -> None:
    token = open_chat(fake, reason="ADDRESS_ISSUE")
    assert tap(app, token, "Flat 12, MG Road")["quick_replies"] == ["No"]
    view = tap(app, token, "No")
    assert view["messages"][-1]["text"] == replies.render("ask_pincode", "en")
    assert view["quick_replies"] == []


def test_no_buttons_after_a_stop_or_a_takeover(app: TestClient, fake: dict[str, Any]) -> None:
    stopped, taken = open_chat(fake), open_chat(fake)
    assert tap(app, stopped, "STOP")["quick_replies"] == []
    conversation.take_over(db.conversation_for_token(taken), NOW)
    assert app.get(f"/api/chat/{taken}").json()["quick_replies"] == []


# ==========================================
# 4. THE CONSOLE'S DEMO BUTTON
# ==========================================
def test_the_demo_button_opens_a_chat_on_a_fresh_sandbox_tenant(app: TestClient, fake: dict[str, Any]) -> None:
    assert app.post("/api/ops/demo", json={"reason": "COD_NOT_READY", "language": "hi"}).status_code == 401
    app.post("/api/ops/login", json={"password": "a-long-test-password"})
    assert app.post("/api/ops/demo", json={"reason": "LOST", "language": "hi"}).status_code == 422

    started = app.post("/api/ops/demo", json={"reason": "COD_NOT_READY", "language": "hi"})
    assert started.status_code == 200 and "sandbox-key" not in started.text
    view = app.get(f"/api/ops/conversations/{started.json()['conversation_id']}").json()
    assert view["chat_path"].startswith("/chat/") and "token" not in view

    chat = app.get(f"/api/{view['chat_path'][1:]}").json()
    assert chat["messages"][0]["text"].startswith("नमस्ते Test Customer")
    assert [path for method, path, _ in fake["calls"] if method == "POST"] == ["/v1/sandbox/tenants", "/v1/sandbox/ndr"]


def test_the_demo_button_says_so_when_the_sandbox_is_down(app: TestClient, fake: dict[str, Any]) -> None:
    app.post("/api/ops/login", json={"password": "a-long-test-password"})
    fake["plan"] = ["500"] * 10
    response = app.post("/api/ops/demo", json={"reason": "CUSTOMER_NOT_REACHABLE", "language": "en"})
    assert response.status_code == 502 and "sandbox" in response.json()["detail"]


def test_the_demo_button_shows_a_brand_with_its_own_settings_on_an_ndr_from_the_feed(
    app: TestClient, fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sandbox gives every NDR it creates one brand, so a configured brand is demoed on an NDR
    the job saved from our own key's feed: one nobody has opened yet."""
    monkeypatch.setenv("TMS_API_KEY", "our-own-key")
    with db.connection() as conn:
        conn.execute("INSERT INTO brand_config (brand, tone, allowed_actions) VALUES ('Cash Co', 'formal', '{reattempt,address,rto}')")
    feed = [fake_tms.add_ndr(fake, reason="COD_NOT_READY", language=language) for language in ("en", "hi", "hi")]
    for ndr in feed:
        ndr["brand"] = fake["shipments"][ndr["awb"]]["brand"] = "Cash Co"
    db.save_shipments(db.save_tenant("our-own-key"), feed)
    app.post("/api/ops/login", json={"password": "a-long-test-password"})
    assert app.get("/api/ops/conversations").json()["demo_brands"] == ["Cash Co"]

    body = {"reason": "COD_NOT_READY", "language": "hi", "brand": "Cash Co"}
    first, second = app.post("/api/ops/demo", json=body).json(), app.post("/api/ops/demo", json=body).json()
    views = [app.get(f"/api/ops/conversations/{started['conversation_id']}").json() for started in (first, second)]
    assert [view["awb"] for view in views] == [feed[1]["awb"], feed[2]["awb"]]  # Hindi first, never the same one twice
    assert views[0]["brand_settings"]["tone"] == "formal"
    assert views[0]["messages"][0]["text"].startswith("नमस्ते Test Customer जी,") and "ऑनलाइन" not in views[0]["messages"][0]["text"]
    assert not [path for method, path, _ in fake["calls"] if method == "POST"]  # no sandbox NDR was made

    app.post("/api/ops/demo", json=body)  # the English one is the last left
    response = app.post("/api/ops/demo", json=body)
    assert response.status_code == 409 and "feed" in response.json()["detail"]
