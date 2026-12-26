"""Whole conversations through handle_message(), against the fake TMS and a test database.
The rules under test: no write without a yes to a summary, one booking per decision, no promises,
nothing after STOP, and "done" only once the TMS confirms."""

# ==========================================
# 1. SETUP
# ==========================================
import threading
from datetime import date, datetime, timezone
from typing import Any

import psycopg
import pytest

from src import conversation, db, parsing, replies, safety
from tests import fake_tms

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tuesday 10:00 IST, the fake TMS's today
NINE_PM = datetime(2026, 12, 22, 15, 30, tzinfo=timezone.utc)
TOMORROW, DAY_AFTER = date(2026, 12, 23), date(2026, 12, 24)
KEY = "test-key-A"


@pytest.fixture
def tms(clean_db: str, fake: dict[str, Any]) -> dict[str, Any]:
    """The fake TMS, with an empty test database beside it."""
    return fake


def open_chat(fake: dict[str, Any], reason: str = "CUSTOMER_NOT_REACHABLE", language: str | None = None, city: str = "Pune", now: datetime = NOW) -> tuple[int, str, list[str]]:
    """A new NDR in the fake TMS, opened as the eval endpoint would: conversation id, AWB, opening."""
    ndr = fake_tms.add_ndr(fake, reason=reason, language=language, city=city)
    started = conversation.start_for_eval(ndr["awb"], KEY, now)
    assert started["error"] is None
    return started["conversation_id"], ndr["awb"], started["messages"]


def send(conversation_id: int, text: str, now: datetime = NOW) -> str:
    """One customer message. The reply, or "" when the bot stays silent."""
    sent = conversation.handle_message(conversation_id, text, now)
    assert len(sent) <= 1
    return sent[0] if sent else ""


def events(fake: dict[str, Any], awb: str) -> list[str]:
    """The TMS timeline, after the failed delivery that opened the NDR."""
    return [event["event"] for event in fake["shipments"][awb]["timeline"][1:]]


def posts(fake: dict[str, Any]) -> list[str | None]:
    return [key for method, _, key in fake["calls"] if method == "POST"]


def state(conversation_id: int) -> str:
    return db.get_conversation(conversation_id)["state"]


def text(key: str, lang: str, **values: str) -> str:
    return replies.render(key, lang, **values)


def booked(lang: str, day: date, slot: str) -> str:
    return text("done_reattempt", lang, date=replies.format_date(day, NOW, lang), slot=replies.slot_name(slot, lang))


# ==========================================
# 2. ONE FULL CONVERSATION PER OUTCOME, IN EACH LANGUAGE
# ==========================================
LANGS = ("en", "hinglish", "hi", "ta")
REATTEMPT = {
    "en": ["I was not home. Please come day after tomorrow in the evening", "Yes"],
    "hinglish": ["Ghar pe nahi tha, parso shaam aa jao", "Haan"],
    "hi": ["घर पर नहीं था, परसों शाम को आ जाइए", "हाँ"],
    "ta": ["வீட்டில் இல்லை, நாளை மறுநாள் மாலை வாருங்கள்", "ஆம்"],
}
ADDRESS = {
    "en": ["The address is wrong. It is Flat 12, Lake View Apartments, Sector 4, near City Hospital, pincode 411014", "Yes", "Tomorrow morning", "Yes"],
    "hinglish": ["Address galat hai. House 7, 3rd Cross, Gandhi Nagar, Post Office ke paas, pin 411014", "Haan", "Kal subah", "Haan"],
    "hi": ["पता गलत है। Plot 21, Lane 2, Nehru Colony, Shiv Mandir के पास, पिनकोड 411014", "हाँ", "कल सुबह", "हाँ"],
    "ta": ["முகவரி தவறு. C-5, Anna Nagar Extension, Bus Stand அருகில், பின்கோடு 411014", "ஆம்", "நாளை காலை", "ஆம்"],
}
ADDRESS_LINE1 = {"en": "Flat 12, Lake View Apartments, Sector 4", "hinglish": "House 7, 3rd Cross, Gandhi Nagar", "hi": "Plot 21, Lane 2, Nehru Colony", "ta": "C-5, Anna Nagar Extension"}
PREPAID = {
    "en": ["I don't have cash right now. Can I pay online?", "Yes", "Tomorrow evening", "Yes"],
    "hinglish": ["Abhi cash nahi hai, online pay kar sakta hoon?", "Haan", "Kal shaam", "Haan"],
    "hi": ["अभी नकद नहीं है। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", "हाँ", "कल शाम", "हाँ"],
    "ta": ["கையில் பணம் இல்லை, ஆன்லைனில் கட்டலாமா?", "ஆம்", "நாளை மாலை", "ஆம்"],
}
RTO = {
    "en": ["I did not order this, please cancel it", "Yes"],
    "hinglish": ["Mujhe nahi chahiye, wapas le jao", "Haan"],
    "hi": ["मुझे यह नहीं चाहिए, वापस ले जाइए", "हाँ"],
    "ta": ["எனக்கு இது வேண்டாம், திருப்பி அனுப்புங்கள்", "ஆம்"],
}
OPT_OUT = {"en": "STOP", "hinglish": "Message bhejna band karo", "hi": "मुझे मैसेज मत भेजो", "ta": "எனக்கு மெசேஜ் அனுப்பாதீர்கள்"}
ABUSE = {"en": "You people are useless idiots", "hinglish": "Tum log pagal ho kya", "hi": "तुम लोग पागल हो", "ta": "நீங்கள் முட்டாள்கள்"}


@pytest.mark.parametrize("lang", LANGS)
def test_reattempt(tms: dict[str, Any], lang: str) -> None:
    chat, awb, _ = open_chat(tms)
    summary = send(chat, REATTEMPT[lang][0])
    assert summary.startswith(text("confirm_intro", lang)) and posts(tms) == []
    assert send(chat, REATTEMPT[lang][1]) == booked(lang, DAY_AFTER, "evening")
    assert tms["shipments"][awb]["next_attempt"] == {"date": "2026-12-24", "slot": "evening"}
    assert events(tms, awb) == ["REATTEMPT_SCHEDULED"]
    assert state(chat) == "DONE"


@pytest.mark.parametrize("lang", LANGS)
def test_address_then_a_slot(tms: dict[str, Any], lang: str) -> None:
    chat, awb, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    first, yes, slot, yes_again = ADDRESS[lang]
    assert send(chat, first).startswith(text("confirm_intro", lang))
    # The address is written, and the TMS books no re-attempt for it, so we ask for a slot.
    after_address = send(chat, yes)
    assert after_address.startswith(text("done_address", lang)) and state(chat) == "COLLECTING"
    send(chat, slot)
    assert send(chat, yes_again) == booked(lang, TOMORROW, "morning")
    shipment = tms["shipments"][awb]
    assert (shipment["address"]["line1"], shipment["address"]["pincode"]) == (ADDRESS_LINE1[lang], "411014")
    assert events(tms, awb) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]


@pytest.mark.parametrize("lang", LANGS)
def test_prepaid_then_a_slot(tms: dict[str, Any], lang: str) -> None:
    chat, awb, _ = open_chat(tms, reason="COD_NOT_READY")
    first, yes, slot, yes_again = PREPAID[lang]
    assert send(chat, first).startswith(text("confirm_intro", lang))
    assert send(chat, yes).startswith(text("done_prepaid", lang))
    send(chat, slot)
    assert send(chat, yes_again) == booked(lang, TOMORROW, "evening")
    assert tms["shipments"][awb]["payment_mode"] == "PREPAID_PENDING"
    assert events(tms, awb) == ["PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED"]


@pytest.mark.parametrize("lang", LANGS)
def test_refusal_is_confirmed_once_then_rto(tms: dict[str, Any], lang: str) -> None:
    chat, awb, _ = open_chat(tms, reason="CUSTOMER_REFUSED")
    assert "- " + text("item_rto", lang) in send(chat, RTO[lang][0])
    assert posts(tms) == []
    assert send(chat, RTO[lang][1]) == text("done_rto", lang)
    assert tms["shipments"][awb]["status"] == "RTO_CONFIRMED"
    assert events(tms, awb) == ["RTO_CONFIRMED"]


@pytest.mark.parametrize("lang", LANGS)
def test_stop_confirms_once_then_nothing_more(tms: dict[str, Any], lang: str) -> None:
    chat, awb, _ = open_chat(tms)
    assert send(chat, OPT_OUT[lang]) == text("opt_out_done", lang)
    assert tms["shipments"][awb]["opted_out"] is True
    assert send(chat, "Hello? Kal aa jao") == "" and send(chat, "Yes") == ""
    assert state(chat) == "OPTED_OUT"
    assert events(tms, awb) == ["CUSTOMER_OPTED_OUT"]


@pytest.mark.parametrize("lang", LANGS)
def test_abuse_closes_politely_with_the_ops_contact_and_no_write(tms: dict[str, Any], lang: str) -> None:
    chat, awb, _ = open_chat(tms)
    assert send(chat, ABUSE[lang]) == text("abuse_close", lang, ops_contact="ops@example.test")
    assert send(chat, "Hello?") == ""  # only a STOP or a new delivery request is answered after a close
    assert state(chat) == "CLOSED" and posts(tms) == [] and events(tms, awb) == []


@pytest.mark.parametrize("first", ["I want to talk to a human", "You people are useless idiots"])
def test_stop_is_honoured_after_a_handover_or_a_close(tms: dict[str, Any], first: str) -> None:
    # Bug: a chat with the desk (HUMAN) or closed for abuse returned before the STOP check.
    chat, awb, _ = open_chat(tms)
    send(chat, first)
    assert send(chat, "STOP") == text("opt_out_done", "en")
    assert state(chat) == "OPTED_OUT" and tms["shipments"][awb]["opted_out"] is True
    assert send(chat, "Hello?") == ""


# ==========================================
# 3. NO WRITE WITHOUT A YES, ONE BOOKING PER DECISION
# ==========================================
def test_a_bare_yes_before_any_summary_is_not_a_confirmation(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    reply = send(chat, "Yes")
    assert posts(tms) == [] and reply.startswith("Which day and time suit you?")


def test_yes_sent_twice_at_the_same_moment_books_once(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms)
    send(chat, "Kal shaam aa jao")
    start = threading.Barrier(2)
    answers: list[str] = []

    def say_yes() -> None:
        start.wait()
        answers.append(send(chat, "Haan"))

    threads = [threading.Thread(target=say_yes) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert fake_tms.bookings(tms, awb) == 1
    assert sorted(answers) == sorted([booked("hinglish", TOMORROW, "evening"), text("done_ack", "hinglish")])


def test_without_the_lock_the_saved_key_still_books_once(tms: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """As if two app processes took the same "yes": the idempotency key is what stops a second booking."""
    chat, awb, _ = open_chat(tms)
    send(chat, "Kal shaam aa jao")
    monkeypatch.setattr(conversation, "conversation_lock", lambda conversation_id: threading.Lock())
    start = threading.Barrier(2)

    def say_yes() -> None:
        start.wait()
        send(chat, "Haan")

    threads = [threading.Thread(target=say_yes) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert fake_tms.bookings(tms, awb) == 1
    assert len(set(posts(tms))) == 1


def test_tomorrow_changed_to_day_after_before_confirming_writes_only_the_second(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms)
    send(chat, "Kal shaam aa jao")
    changed = send(chat, "Nahi, parso shaam")
    assert "- " + text("item_reattempt", "hinglish", date=replies.format_date(DAY_AFTER, NOW, "hinglish"), slot="shaam") in changed
    assert send(chat, "Haan") == booked("hinglish", DAY_AFTER, "evening")
    assert tms["shipments"][awb]["next_attempt"] == {"date": "2026-12-24", "slot": "evening"}
    assert len(posts(tms)) == 1


def test_a_lost_response_during_a_confirmed_write_books_once_with_the_right_reply(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms)
    send(chat, "Tomorrow evening please")
    tms["plan"] = ["lose_response"]
    assert send(chat, "Yes") == booked("en", TOMORROW, "evening")
    assert fake_tms.bookings(tms, awb) == 1
    assert len(posts(tms)) == 2 and len(set(posts(tms))) == 1


def test_a_write_that_stays_pending_is_not_called_done_and_finishes_later(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms)
    send(chat, "Tomorrow evening please")
    tms["plan"] = ["500", "500", "500", "500"]
    assert send(chat, "Yes") == text("pending", "en")
    assert state(chat) == "WRITING" and fake_tms.bookings(tms, awb) == 0
    # The next message finishes the saved write, with the same key.
    assert send(chat, "Hello?") == booked("en", TOMORROW, "evening")
    assert fake_tms.bookings(tms, awb) == 1 and len(set(posts(tms))) == 1
    assert state(chat) == "DONE"


def test_a_change_of_mind_after_booking_is_a_new_decision_with_a_new_key(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms)
    send(chat, "Tomorrow evening please")
    send(chat, "Yes")
    assert send(chat, "Actually make it day after tomorrow morning").startswith(text("confirm_intro", "en"))
    assert send(chat, "Yes") == booked("en", DAY_AFTER, "morning")
    # The TMS keeps one booking, the latest (tms_notes.md Q3).
    assert tms["shipments"][awb]["next_attempt"] == {"date": "2026-12-24", "slot": "morning"}
    assert len(posts(tms)) == 2 and len(set(posts(tms))) == 2


def test_thanks_or_the_same_slot_again_after_booking_writes_nothing(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    send(chat, "Kal shaam aa jao")
    send(chat, "Haan")
    assert send(chat, "Kal shaam theek hai, thanks") == text("done_ack", "hinglish")
    assert send(chat, "Haan") == text("done_ack", "hinglish")
    assert len(posts(tms)) == 1


def test_a_confirmed_rto_is_final(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms, reason="CUSTOMER_REFUSED")
    send(chat, "I did not order this, please cancel it")
    send(chat, "Yes")
    assert send(chat, "Actually deliver it tomorrow morning") == text("rto_final", "en", ops_contact="ops@example.test")
    assert len(posts(tms)) == 1


def test_two_problems_in_one_chat_are_shown_together_and_written_address_first(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    summary = send(chat, "Flat 12, Lake View Apartments, Sector 4, near City Hospital, pincode 411014. Please come tomorrow evening")
    assert summary.count("\n- ") == 2
    assert send(chat, "Yes") == text("done_address", "en") + "\n" + booked("en", TOMORROW, "evening")
    assert events(tms, awb) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]
    assert tms["shipments"][awb]["address"]["line1"] == "Flat 12, Lake View Apartments, Sector 4"


# ==========================================
# 4. DATES, PINCODES AND ADDRESS PARTS
# ==========================================
def test_day_after_tomorrow_from_a_friday_is_sunday_so_ask_another_day(tms: dict[str, Any]) -> None:
    friday = datetime(2026, 12, 25, 4, 30, tzinfo=timezone.utc)
    tms["today"] = date(2026, 12, 25)
    chat, _, _ = open_chat(tms, now=friday)
    reply = send(chat, "Parso shaam aa jao", now=friday)
    assert reply.startswith(text("day_sunday", "hinglish")) and "Kaunsa din?" in reply
    assert posts(tms) == []


def test_today_evening_at_9pm_is_not_offered(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms, now=NINE_PM)
    reply = send(chat, "Today evening please", now=NINE_PM)
    assert reply.startswith(text("slot_passed", "en", slot="evening"))
    assert "today" not in reply.split("\n")[1]  # the days offered start tomorrow
    # The slot is kept: only the day is asked again.
    assert send(chat, "Tomorrow", now=NINE_PM).startswith(text("confirm_intro", "en"))


def test_an_unserviceable_pincode_is_refused_and_asked_again(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    reply = send(chat, "Flat 12, Lake View Apartments, Sector 4, near City Hospital, pincode 999999")
    assert reply == text("not_serviceable", "en", pincode="999999") + "\n" + text("ask_pincode", "en")
    assert posts(tms) == []
    assert send(chat, "411014").startswith(text("confirm_intro", "en"))
    send(chat, "Yes")
    assert tms["shipments"][awb]["address"]["pincode"] == "411014"


def test_a_sunday_refused_by_the_tms_asks_for_another_day(tms: dict[str, Any]) -> None:
    # Our own check stops a Sunday first. This covers the TMS calendar disagreeing with ours.
    chat, _, _ = open_chat(tms)
    convo = db.get_conversation(chat)
    outcome = {"action": "reattempt", "date": "2026-12-27", "slot": "evening"}
    convo["draft"] = [outcome]
    reply = conversation.rejected(convo, outcome, "SUNDAY", "en", NOW)
    assert reply[0] == text("day_sunday", "en") and outcome["date"] is None
    assert convo["state"] != "HUMAN"


def test_a_five_digit_pincode_is_asked_again(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    reply = send(chat, "Address galat hai. House 7, 3rd Cross, Gandhi Nagar, Post Office ke paas, pin 41101")
    assert reply.startswith(text("bad_pincode", "hinglish", pincode="41101"))
    assert send(chat, "Sorry, 411014 hai").startswith(text("confirm_intro", "hinglish"))


def test_an_unclear_address_is_asked_one_part_at_a_time(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    assert send(chat, "B-204, Lake View") == text("ask_landmark", "en")
    assert send(chat, "Hanuman mandir") == text("ask_pincode", "en")
    assert "Hanuman mandir" in send(chat, "411014")
    send(chat, "Yes")
    assert tms["shipments"][awb]["address"] == {"line1": "B-204, Lake View", "landmark": "Hanuman mandir", "city": "Pune", "pincode": "411014"}


def test_no_landmark_is_an_answer(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    send(chat, "B-204, Lake View")
    send(chat, "No")
    assert send(chat, "411014") == "\n".join(
        [text("confirm_intro", "en"), "- " + text("item_address_no_landmark", "en", line1="B-204, Lake View", pincode="411014"), text("confirm_ask", "en")]
    )


# ==========================================
# 5. PROMISES, OFF TOPIC, HANDOVER
# ==========================================
def test_a_discount_request_gets_no_promise_and_a_choice_of_reattempt_or_return(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms, reason="CUSTOMER_REFUSED")
    reply = send(chat, "Thoda discount milega to le lunga")
    assert not safety.contains_promise(reply)
    assert reply == text("no_promise", "hinglish") + "\n" + text("ask_choice_refused", "hinglish")
    assert posts(tms) == []
    assert "- " + text("item_rto", "hinglish") in send(chat, "Nahi, wapas bhej do")


def test_off_topic_is_steered_back_to_the_delivery(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    reply = send(chat, "Who won the cricket match?")
    assert reply.startswith(text("off_topic", "en", brand="boAt")) and "Which day and time" in reply


def test_asking_for_a_person_hands_over_and_the_bot_goes_quiet(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    assert send(chat, "I want to talk to a human") == text("handover", "en")
    assert send(chat, "Hello?") == "" and state(chat) == "HUMAN"


def test_no_to_a_refused_order_means_return_it(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms, reason="CUSTOMER_REFUSED")
    assert "- " + text("item_rto", "en") in send(chat, "No")
    send(chat, "Yes")
    assert tms["shipments"][awb]["status"] == "RTO_CONFIRMED"


def test_yes_to_a_refused_order_asks_for_a_day(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms, reason="CUSTOMER_REFUSED")
    assert send(chat, "Yes").startswith("Which day and time suit you?")


# ==========================================
# 6. OPENING, LANGUAGE AND STOP ACROSS ORDERS
# ==========================================
def test_the_opening_follows_the_reason_and_the_language_hint(tms: dict[str, Any]) -> None:
    _, _, opening = open_chat(tms, reason="ADDRESS_ISSUE", language="hi")
    assert len(opening) == 1 and "पूरा पता" in opening[0]


def test_with_no_hint_open_in_english_and_the_city_language(tms: dict[str, Any]) -> None:
    _, _, chennai = open_chat(tms, city="Chennai")
    _, _, bengaluru = open_chat(tms, city="Bengaluru")
    assert len(chennai) == 2 and chennai[0].startswith("Hi Test Customer,") and chennai[1].startswith("வணக்கம்")
    assert len(bengaluru) == 1


def test_opening_twice_sends_it_once(tms: dict[str, Any]) -> None:
    chat, awb, opening = open_chat(tms)
    again = conversation.start_for_eval(awb, KEY, NOW)
    assert again["conversation_id"] == chat and again["messages"] == opening
    assert len(db.get_messages(chat)) == len(opening) == 2  # English and Hinglish, for Pune


def test_replies_follow_the_language_the_customer_writes_in(tms: dict[str, Any]) -> None:
    chat, _, opening = open_chat(tms, language="hi")
    assert opening[0].startswith("नमस्ते")
    assert send(chat, "Tomorrow evening please").startswith("Please confirm:")


def test_stop_covers_the_customers_other_orders_too(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    send(chat, "STOP")
    # Another NDR for the same phone, under the same key: nothing is sent.
    phone = db.get_conversation(chat)["phone"]
    ndr = fake_tms.add_ndr(tms)
    ndr["customer"]["phone"] = phone
    started = conversation.start_for_eval(ndr["awb"], KEY, NOW)
    assert started["messages"] == [] and state(started["conversation_id"]) == "OPTED_OUT"


def test_stop_under_another_key_does_not_silence_this_one(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    send(chat, "STOP")
    phone = db.get_conversation(chat)["phone"]
    ndr = fake_tms.add_ndr(tms)
    ndr["customer"]["phone"] = phone
    assert conversation.start_for_eval(ndr["awb"], "test-key-B", NOW)["messages"] != []


# ==========================================
# 7. GEMINI: NEVER FOR ADDRESSES, COST RECORDED
# ==========================================
def test_answers_to_address_questions_never_reach_gemini(tms: dict[str, Any], fake_gemini: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    send(chat, "B-204, Lake View")
    send(chat, "Hanuman mandir")
    send(chat, "411014")
    assert fake_gemini["sent"] == []


def test_a_gemini_call_is_recorded_with_its_cost(tms: dict[str, Any], fake_gemini: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
    fake_gemini["answer"] = '{"intent": "reschedule", "day": null, "slot": "evening", "language": "en"}'
    chat, _, _ = open_chat(tms)
    assert send(chat, "Can the delivery boy come when my brother is around?").startswith("Which day?")
    with db.connection() as conn:
        call = conn.execute("SELECT model, input_tokens, output_tokens, cost_usd FROM llm_calls").fetchone()
    assert (call["model"], call["input_tokens"], call["output_tokens"]) == ("gemini-3.1-flash-lite", 410, 25)
    assert float(call["cost_usd"]) == pytest.approx((410 * 0.25 + 25 * 1.50) / 1_000_000)


# ==========================================
# 8. FOUND BY THE PHASE 8 EVALS (evals/run_samples.py)
# ==========================================
def reattempt_item(lang: str, day: date, slot: str) -> str:
    return "- " + text("item_reattempt", lang, date=replies.format_date(day, NOW, lang), slot=replies.slot_name(slot, lang))


def test_an_off_topic_question_that_names_a_day_starts_no_booking(tms: dict[str, Any]) -> None:
    """"Who won the match today?" is not "come today": steer back, and ask our question again."""
    chat, _, _ = open_chat(tms)
    reply = send(chat, "Who won the match today?")
    assert reply.startswith(text("off_topic", "en", brand="boAt")) and "Which day and time" in reply
    assert db.get_conversation(chat)["draft"] == []


def test_paying_online_and_a_slot_in_one_message_are_both_agreed(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms, reason="COD_NOT_READY")
    summary = send(chat, "No cash right now, I will pay online. Come tomorrow evening")
    assert "- " + text("item_prepaid", "en") in summary and reattempt_item("en", TOMORROW, "evening") in summary
    send(chat, "Yes")
    assert events(tms, awb) == ["PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED"]


def test_a_discount_ask_that_names_a_slot_gets_no_promise_and_no_write_yet(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms, reason="CUSTOMER_REFUSED")
    reply = send(chat, "Give me a discount and come tomorrow evening")
    assert reply.startswith(text("no_promise", "en")) and reattempt_item("en", TOMORROW, "evening") in reply
    assert not safety.contains_promise(reply)
    assert posts(tms) == []


def test_the_address_is_right_means_a_new_day_not_a_new_address(tms: dict[str, Any]) -> None:
    """The courier said address issue; the customer says the address is right and they were out."""
    chat, awb, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    summary = send(chat, "The address is correct, I was out. Come tomorrow evening")
    assert summary == "\n".join([text("confirm_intro", "en"), reattempt_item("en", TOMORROW, "evening"), text("confirm_ask", "en")])
    send(chat, "Yes")
    assert events(tms, awb) == ["REATTEMPT_SCHEDULED"]


def test_the_address_is_right_alone_asks_for_a_day(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    days = replies.format_days(parsing.bookable_days(NOW), NOW, "hinglish")
    assert send(chat, "Address sahi hai") == text("ask_day_slot", "hinglish", days=days)


def test_back_to_cash_before_confirming_drops_the_online_payment(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms, reason="COD_NOT_READY")
    assert "- " + text("item_prepaid", "en") in send(chat, "Can I pay online?")
    summary = send(chat, "No, I will pay cash. Come tomorrow evening")
    assert "- " + text("item_prepaid", "en") not in summary and reattempt_item("en", TOMORROW, "evening") in summary
    send(chat, "Yes")
    assert events(tms, awb) == ["REATTEMPT_SCHEDULED"]
    assert tms["shipments"][awb]["payment_mode"] == "COD"


# ==========================================
# 9. RUDE BUT WANTS THE PARCEL, HANDOVER AND REVIEW FLAGS
# ==========================================
def review(conversation_id: int) -> tuple[bool, str | None]:
    convo = db.console_conversation(conversation_id)
    return convo["needs_review"], convo["review_reason"]


def test_rude_but_naming_a_day_goes_on_to_book_and_flags_the_chat(tms: dict[str, Any]) -> None:
    """A booking comes before ending the chat. Gemini is off here, so the keywords decide."""
    chat, awb, _ = open_chat(tms)
    assert send(chat, "Come tomorrow evening you idiots").startswith(text("confirm_intro", "en"))
    assert review(chat) == (True, "RUDE")
    assert send(chat, "Yes") == booked("en", TOMORROW, "evening")
    assert events(tms, awb) == ["REATTEMPT_SCHEDULED"]


def test_rude_and_nothing_else_still_closes_without_a_flag(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    assert send(chat, "You people are useless idiots") == text("abuse_close", "en", ops_contact="ops@example.test")
    assert state(chat) == "CLOSED" and review(chat) == (False, None)


def test_a_rude_message_with_a_day_goes_to_gemini_masked(tms: dict[str, Any], fake_gemini: dict[str, Any]) -> None:
    fake_gemini["answer"] = '{"intent": "reschedule", "day": "tomorrow", "slot": null, "language": "en", "review": false}'
    chat, _, _ = open_chat(tms)
    reply = send(chat, "Tomorrow you idiots, call 9876543210")
    assert "What time on" in reply and state(chat) == "COLLECTING"
    sent = fake_gemini["sent"][0]["contents"][0]["parts"][0]["text"]
    assert "9876543210" not in sent and "<phone>" in sent


def test_gemini_may_still_end_a_rude_chat(tms: dict[str, Any], fake_gemini: dict[str, Any]) -> None:
    fake_gemini["answer"] = '{"intent": "abuse", "day": null, "slot": null, "language": "en", "review": false}'
    chat, awb, _ = open_chat(tms)
    assert send(chat, "Tomorrow? You idiots never come") == text("abuse_close", "en", ops_contact="ops@example.test")
    assert state(chat) == "CLOSED" and events(tms, awb) == []


def test_gemini_can_flag_a_chat_and_the_bot_goes_on(tms: dict[str, Any], fake_gemini: dict[str, Any]) -> None:
    fake_gemini["answer"] = '{"intent": "unclear", "day": null, "slot": null, "language": "en", "review": true}'
    chat, _, _ = open_chat(tms)
    assert send(chat, "My brother said something about the parcel, not sure").startswith(text("unclear", "en"))
    assert state(chat) == "COLLECTING" and review(chat) == (True, "UNSURE")


def test_gemini_can_hand_a_chat_to_the_desk(tms: dict[str, Any], fake_gemini: dict[str, Any]) -> None:
    fake_gemini["answer"] = '{"intent": "asks_human", "day": null, "slot": null, "language": "en", "review": false}'
    chat, _, _ = open_chat(tms)
    assert send(chat, "The courier was rude to my mother and took extra money") == text("handover", "en")
    assert state(chat) == "HUMAN" and send(chat, "Hello?") == ""


def test_coming_back_after_a_close_to_ask_for_a_delivery_opens_the_chat_again(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms)
    send(chat, "You people are useless idiots")
    assert send(chat, "Sorry about that. Come tomorrow evening").startswith(text("confirm_intro", "en"))
    assert state(chat) == "CONFIRMING" and review(chat) == (True, "REOPENED")
    assert send(chat, "Yes") == booked("en", TOMORROW, "evening")
    assert events(tms, awb) == ["REATTEMPT_SCHEDULED"]


def test_the_desk_marks_a_flagged_chat_reviewed(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    send(chat, "Come tomorrow evening you idiots")
    assert conversation.mark_reviewed(chat)["refused"] is None
    assert review(chat) == (False, None)
    types = [event["type"] for event in db.console_conversation(chat)["timeline"]]
    assert types.index("FLAGGED_FOR_REVIEW") < types.index("REVIEWED") == len(types) - 1


def test_the_chat_from_the_bug_report_is_not_ended(tms: dict[str, Any]) -> None:
    """Bug: "sunday bitch" closed the chat, and the apology with a day after it got no reply."""
    chat, _, _ = open_chat(tms)
    assert send(chat, "sunday bitch").startswith(text("day_too_far", "en"))  # Sunday is 5 days ahead of NOW
    assert state(chat) == "COLLECTING" and review(chat) == (True, "RUDE")
    # The apology is answered. It is a second day we cannot book, so a person takes it from here.
    assert send(chat, "sorry for abusing i want it on sunday") == text("handover", "en")


def test_after_a_close_an_apology_with_a_day_is_answered(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    send(chat, "You people are useless idiots")
    assert send(chat, "sorry for abusing i want it on sunday").startswith(text("day_too_far", "en"))
    assert state(chat) == "COLLECTING" and review(chat) == (True, "REOPENED")


# ==========================================
# 10. BRAND SETTINGS (brand_config)
# ==========================================
ALL_LANGUAGES = ["en", "hinglish", "hi", "ta"]
ALL_ACTIONS = ["reattempt", "address", "prepaid", "rto"]


def add_brand(brand: str, tone: str = "friendly", languages: list[str] = ALL_LANGUAGES, actions: list[str] = ALL_ACTIONS) -> None:
    with db.connection() as conn:
        conn.execute(
            "INSERT INTO brand_config (brand, tone, languages, allowed_actions) VALUES (%s, %s, %s, %s)",
            (brand, tone, languages, actions),
        )


def open_brand_chat(fake: dict[str, Any], brand: str, reason: str = "CUSTOMER_NOT_REACHABLE", language: str | None = "en", city: str = "Pune") -> tuple[int, str, list[str]]:
    ndr = fake_tms.add_ndr(fake, reason=reason, language=language, city=city)
    ndr["brand"] = fake["shipments"][ndr["awb"]]["brand"] = brand
    started = conversation.start_for_eval(ndr["awb"], KEY, NOW)
    return started["conversation_id"], ndr["awb"], started["messages"]


def timeline(conversation_id: int) -> list[dict[str, Any]]:
    return conversation.desk_view(conversation_id, NOW)["timeline"]


def test_a_brand_with_no_settings_gets_the_defaults(tms: dict[str, Any]) -> None:
    chat, _, opening = open_brand_chat(tms, "boAt", reason="COD_NOT_READY")
    assert opening[0].startswith("Hi Test Customer,") and "pay online" in opening[0]
    assert conversation.desk_view(chat, NOW)["brand_settings"] == {"tone": "friendly", "languages": ALL_LANGUAGES, "allowed_actions": ALL_ACTIONS}


def test_a_formal_brand_greets_and_thanks_formally(tms: dict[str, Any]) -> None:
    add_brand("Formal Co", tone="formal")
    chat, _, opening = open_brand_chat(tms, "Formal Co")
    assert opening[0].startswith("Dear Test Customer, this is Dellivery, about your Formal Co order.")
    send(chat, "Tomorrow evening")
    send(chat, "Yes")
    assert send(chat, "Thanks") == replies.render("done_ack", "en", "formal") == "Thank you. Your request is complete."


def test_a_cash_only_brand_never_offers_online_payment(tms: dict[str, Any]) -> None:
    add_brand("Cash Co", actions=["reattempt", "address", "rto"])
    chat, awb, opening = open_brand_chat(tms, "Cash Co", reason="COD_NOT_READY")
    assert opening == [replies.render("open_cod_cash", "en", greeting="Hi Test Customer,", brand="Cash Co", amount="999",
                                      days=replies.format_days(parsing.bookable_days(NOW), NOW, "en"))]
    assert "online" not in opening[0]
    assert conversation.chat_view(chat, NOW)["quick_replies"][0] == "Today"  # day buttons, not yes and no
    # Asked anyway, the desk takes it: the bot writes nothing the brand does not allow.
    assert send(chat, "Can I pay online?") == text("handover", "en")
    assert state(chat) == "HUMAN" and posts(tms) == [] and events(tms, awb) == []
    assert any(event["type"] == "NOT_ALLOWED_FOR_BRAND" and event["details"] == {"actions": ["prepaid"]} for event in timeline(chat))


def test_a_cash_only_brand_still_books_a_day_with_cash(tms: dict[str, Any]) -> None:
    add_brand("Cash Co", actions=["reattempt", "address", "rto"])
    chat, awb, _ = open_brand_chat(tms, "Cash Co", reason="COD_NOT_READY")
    assert send(chat, "Tomorrow evening").startswith("Please confirm:")
    assert send(chat, "Yes") == booked("en", TOMORROW, "evening")
    assert events(tms, awb) == ["REATTEMPT_SCHEDULED"]


def test_a_brand_without_returns_hands_a_refusal_to_the_desk(tms: dict[str, Any]) -> None:
    add_brand("Keep Co", actions=["reattempt", "address", "prepaid"])
    chat, awb, _ = open_brand_chat(tms, "Keep Co", reason="CUSTOMER_REFUSED", language="hi", city="Delhi")
    assert send(chat, "नहीं चाहिए, वापस भेज दो") == text("handover", "hi")
    assert state(chat) == "HUMAN" and events(tms, awb) == []
    assert conversation.desk_view(chat, NOW)["needs_human"]
    assert any(event["type"] == "NOT_ALLOWED_FOR_BRAND" and event["details"] == {"actions": ["rto"]} for event in timeline(chat))
    assert send(chat, "Hello?") == ""  # with the desk now, so the bot stays silent


def test_the_desk_may_still_book_what_the_brand_does_not_let_the_bot_do(tms: dict[str, Any]) -> None:
    add_brand("Keep Co", actions=["reattempt", "address", "prepaid"])
    chat, awb, _ = open_brand_chat(tms, "Keep Co", reason="CUSTOMER_REFUSED")
    send(chat, "I don't want it")
    conversation.take_over(chat, NOW)
    assert "rto" in conversation.desk_view(chat, NOW)["can_book"]
    assert conversation.desk_booking(chat, "rto", {}, NOW)["status"] == "CONFIRMED"
    assert events(tms, awb) == ["RTO_CONFIRMED"]


def test_a_brand_writes_only_in_its_own_languages(tms: dict[str, Any]) -> None:
    add_brand("North Co", languages=["en", "hi"])
    # A Tamil hint opens in English, the brand's first language. Hinglish is answered in Hindi.
    chat, _, opening = open_brand_chat(tms, "North Co", language="ta", city="Chennai")
    assert len(opening) == 1 and opening[0].startswith("Hi Test Customer,")
    assert send(chat, "நாளை மாலை வாருங்கள்").startswith("Please confirm:")
    assert db.get_conversation(chat)["language"] == "en"
    assert send(chat, "Nahi, kal subah aa jao").startswith(text("confirm_intro", "hi"))
    assert db.get_conversation(chat)["language"] == "hi"
    # With no hint, a Chennai customer would get English and Tamil. This brand writes no Tamil.
    _, _, no_hint = open_brand_chat(tms, "North Co", language=None, city="Chennai")
    assert len(no_hint) == 1 and no_hint[0].startswith("Hi Test Customer,")


def test_brand_config_takes_only_values_the_code_knows(tms: dict[str, Any]) -> None:
    for row in (("Bad Tone", "shouty", ALL_LANGUAGES, ALL_ACTIONS), ("Bad Lang", "friendly", ["fr"], ALL_ACTIONS),
                ("No Lang", "friendly", [], ALL_ACTIONS), ("Bad Action", "friendly", ALL_LANGUAGES, ["refund"])):
        with pytest.raises(psycopg.errors.CheckViolation):
            add_brand(*row)


# ==========================================
# 11. AWAY, OUTSIDE THE AREA, OR STUCK: THE DESK TAKES OVER
# ==========================================
AWAY = "like its an emergency and i will be out of my house for the next 3 days so.."


def handovers(conversation_id: int) -> list[str]:
    return [event["details"]["reason"] for event in timeline(conversation_id) if event["type"] == "HANDED_OVER"]


def test_away_for_every_day_we_can_book_goes_to_the_desk(tms: dict[str, Any]) -> None:
    # Bug: "3" and "house" made this sentence a new address, and the summary offered to save it.
    chat, awb, _ = open_chat(tms, reason="FUTURE_DELIVERY_REQUESTED")
    assert send(chat, AWAY) == text("handover", "en")
    assert state(chat) == "HUMAN" and db.get_conversation(chat)["draft"] == []
    assert posts(tms) == [] and events(tms, awb) == [] and handovers(chat) == ["NO_DAY_WORKS"]


@pytest.mark.parametrize("lang, message", [
    ("en", "I cannot attend the delivery before Saturday"),
    ("hinglish", "main 3 din ghar pe nahi hoon"),
    ("hi", "मैं 3 दिन घर पर नहीं हूँ"),
    ("ta", "நான் 3 நாட்கள் வீட்டில் இல்லை"),
])
def test_away_is_understood_in_every_language(tms: dict[str, Any], lang: str, message: str) -> None:
    chat, _, _ = open_chat(tms)
    assert send(chat, message) == text("handover", lang)
    assert handovers(chat) == ["NO_DAY_WORKS"]


def test_away_for_part_of_the_window_is_offered_the_other_days(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms)
    reply = send(chat, "I won't be home tomorrow")
    assert reply == text("ask_day_slot", "en", days=replies.format_days([date(2026, 12, 22), DAY_AFTER, date(2026, 12, 25)], NOW, "en"))
    assert len(conversation.chat_view(chat, NOW)["quick_replies"]) == 3
    assert send(chat, "Friday morning").startswith(text("confirm_intro", "en"))
    send(chat, "Yes")
    assert tms["shipments"][awb]["next_attempt"] == {"date": "2026-12-25", "slot": "morning"}


def test_away_on_one_day_and_free_on_another_books_the_free_one(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    assert "Thu 24 Dec" in send(chat, "Not at home tomorrow, come Thursday evening")
    assert state(chat) == "CONFIRMING"


def test_away_after_a_summary_drops_only_a_day_that_no_longer_works(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    send(chat, "Tomorrow evening")
    reply = send(chat, "Sorry, I will be away tomorrow")
    assert reply.startswith("Which day?") and "tomorrow" not in reply
    assert "evening" in send(chat, "Thursday")


def test_away_after_booking_starts_a_new_decision(tms: dict[str, Any]) -> None:
    chat, awb, _ = open_chat(tms)
    send(chat, "Tomorrow evening")
    send(chat, "Yes")
    assert send(chat, "Actually I will be out for the next 3 days") == text("handover", "en")
    assert events(tms, awb) == ["REATTEMPT_SCHEDULED"] and state(chat) == "HUMAN"


def test_asking_where_we_deliver_goes_to_the_desk(tms: dict[str, Any]) -> None:
    # The chat that showed it: the bot kept asking for a pincode until the customer sent STOP.
    chat, awb, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    send(chat, "Flat 12, Lake View Apartments, Sector 4, near City Hospital, pincode 999999")
    assert send(chat, "mera area servicable nahi hai jabalpur mein kaha kaha deliver kar sakte ho?") == text("handover", "hinglish")
    assert state(chat) == "HUMAN" and posts(tms) == []


def test_a_second_refused_pincode_goes_to_the_desk(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    send(chat, "Flat 12, Lake View Apartments, Sector 4, near City Hospital, pincode 999999")
    assert send(chat, "000000") == text("handover", "en")
    assert state(chat) == "HUMAN" and handovers(chat) == ["STUCK"]
    # Still with the desk, STOP is honoured as before.
    assert send(chat, "STOP") == text("opt_out_done", "en")


def test_a_good_answer_resets_the_count(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    assert send(chat, "Sunday evening").startswith(text("day_too_far", "en"))
    assert send(chat, "Friday").startswith(text("confirm_intro", "en"))
    assert send(chat, "Actually Sunday").startswith(text("day_too_far", "en"))
    assert state(chat) == "COLLECTING"


def test_two_answers_in_a_row_we_cannot_use_go_to_the_desk(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    assert send(chat, "hmm parcel").startswith(text("unclear", "en"))
    assert send(chat, "hmm parcel") == text("handover", "en")


def test_a_tms_failure_is_not_counted_against_the_customer(tms: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    def down(api_key: str, pincode: str) -> dict[str, Any]:
        raise RuntimeError("TMS down")

    chat, _, _ = open_chat(tms, reason="ADDRESS_ISSUE")
    send(chat, "B-204, Lake View")
    send(chat, "Hanuman mandir")
    monkeypatch.setattr("src.tms_client.check_pincode", down)
    for _ in range(3):
        assert send(chat, "411014").startswith(text("tms_busy", "en"))
    assert state(chat) == "COLLECTING"


def test_handing_back_starts_the_count_again(tms: dict[str, Any]) -> None:
    chat, _, _ = open_chat(tms)
    send(chat, "hmm parcel")
    conversation.take_over(chat)
    conversation.hand_back(chat)
    assert send(chat, "hmm parcel").startswith(text("unclear", "en"))
