"""The voice call: what the browser gets, and what the voice agent's function calls may do.
Gemini Live itself is not here: it runs in the browser, so these tests play its part."""

# ==========================================
# 1. SETUP
# ==========================================
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from src import conversation, db, extract, main, replies, voice
from tests import fake_tms

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tuesday 10:00 IST
YES = {"en": "Yes please", "hinglish": "Haan theek hai", "hi": "हाँ, ठीक है", "ta": "ஆம், சரி"}


@pytest.fixture
def minted(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Voice switched on, with a fake Gemini that gives a token. Collects what it was asked."""
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"name": "auth_tokens/short-lived"})

    monkeypatch.setattr(extract, "HTTP", httpx.Client(transport=httpx.MockTransport(handle)))
    monkeypatch.setenv("GEMINI_API_KEY", "the-real-gemini-key")
    monkeypatch.setenv("VOICE_ENABLED", "true")
    return requests


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, clean_db: str, fake: dict[str, Any], minted: list[httpx.Request]) -> TestClient:
    monkeypatch.setattr(conversation, "utc_now", lambda: NOW)
    return TestClient(main.app, base_url="https://testserver")


def open_call(app: TestClient, fake: dict[str, Any], reason: str = "CUSTOMER_NOT_REACHABLE", language: str = "en") -> tuple[str, str, int]:
    """A chat with a call started: its API path, AWB and conversation id."""
    ndr = fake_tms.add_ndr(fake, reason=reason, language=language)
    chat = conversation.start_for_eval(ndr["awb"], "voice-test-key", NOW)["conversation_id"]
    with db.connection() as conn:
        token = conn.execute("SELECT token FROM conversations WHERE id = %s", (chat,)).fetchone()["token"]
    assert app.post(f"/api/chat/{token}/voice/start").status_code == 200
    return f"/api/chat/{token}", ndr["awb"], chat


def act(app: TestClient, path: str, action: str, heard: str = "", **details: str) -> dict[str, Any]:
    response = app.post(f"{path}/voice/action", json={"action": action, "heard": heard, **details})
    assert response.status_code == 200
    return response.json()


def line(app: TestClient, path: str, sender: str, text: str) -> dict[str, Any]:
    return app.post(f"{path}/voice/line", json={"sender": sender, "text": text}).json()


def events(fake: dict[str, Any], awb: str) -> list[str]:
    return [event["event"] for event in fake["shipments"][awb]["timeline"][1:]]


# ==========================================
# 2. STARTING A CALL
# ==========================================
def test_the_browser_gets_a_locked_token_and_never_the_key(app: TestClient, fake: dict[str, Any], minted: list[httpx.Request]) -> None:
    path, awb, chat = open_call(app, fake)
    started = app.post(f"{path}/voice/start")
    assert started.json()["token"] == "auth_tokens/short-lived" and "the-real-gemini-key" not in started.text
    sent = json.loads(minted[-1].content)
    assert sent["uses"] == 1 and sent["bidiGenerateContentSetup"]["systemInstruction"]
    assert "the-real-gemini-key" not in str(minted[-1].url)
    # What Gemini is told holds nothing personal (CLAUDE.md rule 7).
    convo = db.get_conversation(chat)
    for private in (awb, convo["phone"], convo["raw"]["customer"]["name"], convo["raw"]["address"]["line1"], convo["raw"]["address"]["pincode"]):
        assert str(private) not in minted[-1].content.decode()


def test_voice_is_off_by_default(app: TestClient, fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    path, _, _ = open_call(app, fake)
    assert app.get(path).json()["voice"] is True
    monkeypatch.delenv("VOICE_ENABLED")
    assert app.get(path).json()["voice"] is False
    for route, body in (("start", None), ("end", None), ("line", {"sender": "bot", "text": "x"}), ("action", {"action": "confirm"})):
        assert app.post(f"{path}/voice/{route}", json=body).status_code == 404


def test_calls_are_limited_and_refused_after_stop(app: TestClient, fake: dict[str, Any]) -> None:
    path, _, _ = open_call(app, fake)
    for _ in range(voice.MAX_CALLS - 1):
        assert app.post(f"{path}/voice/start").status_code == 200
    assert app.post(f"{path}/voice/start").status_code == 409
    other, _, _ = open_call(app, fake)
    app.post(f"{other}/messages", json={"text": "STOP"})
    assert app.post(f"{other}/voice/start").status_code == 409 and app.get(other).json()["voice"] is False


def test_no_token_from_gemini_starts_no_call(app: TestClient, fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    path, _, chat = open_call(app, fake)
    monkeypatch.setattr(extract, "HTTP", httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503))))
    assert app.post(f"{path}/voice/start").status_code == 409
    assert db.count_timeline_events(db.get_conversation(chat)["shipment_id"], "VOICE_CALL_STARTED") == 1


def test_a_brand_without_prepaid_gives_the_agent_no_such_function() -> None:
    setup = voice.session_setup("Sugar", "COD_NOT_READY", "en", ["reattempt"], "tomorrow", "Tuesday")
    names = [function["name"] for function in setup["tools"][0]["functionDeclarations"]]
    assert "offer_delivery" in names and "offer_prepaid" not in names and "offer_return" not in names


# ==========================================
# 3. BOOKING
# ==========================================
@pytest.mark.parametrize("lang", ["en", "hinglish", "hi", "ta"])
def test_a_yes_to_the_summary_books_once(app: TestClient, fake: dict[str, Any], lang: str) -> None:
    path, awb, _ = open_call(app, fake, language="en")
    app.post(f"{path}/messages", json={"text": {"en": "hello there", "hinglish": "haan bhaiya kya hua", "hi": "नमस्ते", "ta": "வணக்கம்"}[lang]})
    offer = act(app, path, "offer_delivery", day="tomorrow", slot="evening")
    assert offer["tell_customer"].startswith(replies.render("confirm_intro", lang)) and events(fake, awb) == []
    assert offer["confirmed"] is False
    done = act(app, path, "confirm", heard=YES[lang])
    assert done["confirmed"] is True and done["state"] == "DONE"
    again = act(app, path, "confirm", heard=YES[lang])  # e.g. after a Yes tapped on the screen
    assert again["confirmed"] is True and again["tell_customer"] == replies.render("done_ack", lang)
    assert events(fake, awb) == ["REATTEMPT_SCHEDULED"]
    assert fake["shipments"][awb]["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}


@pytest.mark.parametrize("heard", ["", "no", "hmm what", "yes but Friday", "yes in the morning", "nahi haan", "not ok"])
def test_the_agent_cannot_confirm_without_a_clear_yes(app: TestClient, fake: dict[str, Any], heard: str) -> None:
    path, awb, _ = open_call(app, fake)
    act(app, path, "offer_delivery", day="tomorrow", slot="evening")
    answer = act(app, path, "confirm", heard=heard)
    assert answer["confirmed"] is False and events(fake, awb) == []


def test_a_tamil_yes_written_in_latin_letters_counts_only_in_tamil() -> None:
    # Heard on a real call: "ஆம்" came back as "am", and the booking was not confirmed.
    assert voice.says_yes("am", "ta", None, NOW) and voice.says_yes("sari", "ta", None, NOW)
    assert not voice.says_yes("am", "en", None, NOW)


def test_the_summary_is_worded_for_speaking(app: TestClient, fake: dict[str, Any]) -> None:
    path, _, _ = open_call(app, fake)
    told = act(app, path, "offer_delivery", day="tomorrow", slot="evening")["tell_customer"]
    assert told.endswith(replies.render("call_confirm_ask", "en")) and "Reply" not in told


def test_a_yes_before_any_summary_books_nothing(app: TestClient, fake: dict[str, Any]) -> None:
    path, awb, _ = open_call(app, fake)
    assert act(app, path, "confirm", heard="yes yes")["confirmed"] is False
    assert events(fake, awb) == []


def test_a_day_we_cannot_book_is_refused(app: TestClient, fake: dict[str, Any]) -> None:
    path, awb, _ = open_call(app, fake)
    answer = act(app, path, "offer_delivery", day="sunday", slot="evening")
    assert answer["tell_customer"].startswith(replies.render("day_too_far", "en")) and answer["state"] == "COLLECTING"


def test_return_and_prepaid_go_through_the_same_summary(app: TestClient, fake: dict[str, Any]) -> None:
    path, awb, _ = open_call(app, fake, reason="CUSTOMER_REFUSED")
    assert act(app, path, "offer_return")["state"] == "CONFIRMING"
    act(app, path, "confirm", heard="yes")
    assert events(fake, awb) == ["RTO_CONFIRMED"]
    other, other_awb, _ = open_call(app, fake, reason="COD_NOT_READY")
    act(app, other, "offer_prepaid")
    answer = act(app, other, "confirm", heard="yes")
    assert answer["confirmed"] is True and answer["state"] == "COLLECTING"  # a day and slot are still needed
    assert events(fake, other_awb) == ["PAYMENT_LINK_SENT"]


def test_a_write_the_tms_never_answers_is_not_called_confirmed(app: TestClient, fake: dict[str, Any]) -> None:
    path, _, _ = open_call(app, fake)
    act(app, path, "offer_delivery", day="tomorrow", slot="evening")
    fake["plan"] = ["500"] * 10
    answer = act(app, path, "confirm", heard="yes")
    assert answer["confirmed"] is False and answer["tell_customer"] == replies.render("pending", "en")


# ==========================================
# 4. STOP, PROMISES, THE DESK AND THE RECORD
# ==========================================
def test_stop_ends_the_call_even_if_the_agent_misses_it(app: TestClient, fake: dict[str, Any]) -> None:
    path, awb, _ = open_call(app, fake)
    answer = line(app, path, "customer", "Stop messaging me")
    assert answer["end"] is True and events(fake, awb) == ["CUSTOMER_OPTED_OUT"]
    assert act(app, path, "offer_delivery", day="tomorrow", slot="evening")["end"] is True
    assert events(fake, awb) == ["CUSTOMER_OPTED_OUT"]


def test_a_spoken_promise_is_corrected_and_flagged(app: TestClient, fake: dict[str, Any]) -> None:
    path, _, chat = open_call(app, fake)
    assert line(app, path, "bot", "Sorry, I can not offer a discount.")["tell_customer"] == ""
    assert line(app, path, "bot", "I will give you a full refund.")["tell_customer"] == replies.render("no_promise", "en")
    assert db.console_conversation(chat)["review_reason"] == "PROMISE"


@pytest.mark.parametrize("text, promise", [
    ("आपकी boAt पार्सल की डिलीवरी छूट गई थी। क्या आप इसे वापस करना चाहेंगे?", False),  # said on a real call
    ("When are you free?", False), ("Aap kab free hain?", False), ("We will do free delivery", True),
    ("आपको 100 रुपये की छूट मिलेगी", True), ("मैं छूट नहीं दे सकता", False), ("Your delivery is booked for tomorrow", False),
])
def test_what_counts_as_a_spoken_promise(text: str, promise: bool) -> None:
    assert voice.sounds_like_promise(text) is promise


def test_asking_for_a_person_ends_the_call_with_the_desk(app: TestClient, fake: dict[str, Any]) -> None:
    path, _, chat = open_call(app, fake)
    answer = act(app, path, "ask_for_person", heard="let me talk to someone")
    assert answer["end"] is True and answer["tell_customer"] == replies.render("handover", "en")
    assert conversation.desk_view(chat, NOW)["needs_human"]


def test_the_call_is_in_the_chat_and_its_cost_is_recorded_once(app: TestClient, fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    path, _, chat = open_call(app, fake)
    line(app, path, "customer", "Come tomorrow")
    assert app.get(path).json()["messages"][-1]["text"] == "Come tomorrow"
    started = db.open_voice_call(db.get_conversation(chat)["shipment_id"])
    monkeypatch.setattr(conversation, "utc_now", lambda: started + timedelta(minutes=2))
    app.post(f"{path}/voice/end")
    app.post(f"{path}/voice/end")
    with db.connection() as conn:
        assert [float(row["cost_usd"]) for row in conn.execute("SELECT cost_usd FROM llm_calls").fetchall()] == [0.046]
