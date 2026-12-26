"""STOP, abuse, masking and the promise guard."""

# ==========================================
# 1. SETUP
# ==========================================
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from src import safety

TEMPLATES = Path(__file__).resolve().parent.parent / "src" / "templates"


# ==========================================
# 2. STOP AND ABUSE
# ==========================================
@pytest.mark.parametrize(
    "text",
    [
        "STOP", "stop", "Stop please", "stop bhejna band karo", "Please stop sending me messages", "Unsubscribe",
        "I am busy, STOP", "message band karo", "मैसेज मत भेजो", "बंद करो", "மெசேஜ் அனுப்பாதீர்கள்", "நிறுத்து",
    ],
)
def test_opt_outs(text: str) -> None:
    assert safety.is_opt_out(text)


@pytest.mark.parametrize("text", ["Stop wasting my time", "STOP WASTING MY TIME", "You people are useless", "तुम लोग पागल हो", "நீ முட்டாள்", "Bakwas service"])
def test_abuse_is_not_an_opt_out(text: str) -> None:
    assert safety.is_abusive(text)
    assert not safety.is_opt_out(text)


@pytest.mark.parametrize(
    "text",
    ["Don't stop the delivery, I need it", "रुको, मैं घर पर नहीं हूँ", "The product is useless without the charger", "Kal subah aa jao", "I was not at home"],
)
def test_ordinary_messages_are_neither(text: str) -> None:
    assert not safety.is_opt_out(text)
    assert not safety.is_abusive(text)


# ==========================================
# 3. MASKING
# ==========================================
@pytest.mark.parametrize(
    "phone",
    ["9876543210", "+91 98765 43210", "+91-9876543210", "098765 43210", "98765-43210", "987 654 3210", "९८७६५४३२१०", "080-2345 6789"],
)
def test_phone_numbers_are_masked(phone: str) -> None:
    masked = safety.mask(f"Call me on {phone} before coming")
    assert not any(ch.isdigit() for ch in masked)


def test_email_and_order_numbers_are_masked() -> None:
    assert safety.mask("Mail ravi.k@example.com about order 123456789") == "Mail <email> about order <number>"


@pytest.mark.parametrize("text", ["This is Ananya Iyer", "ananya here", "ANANYA IYER", "Ananya's brother", "ananyaiyer@example.com", "AnanyaIyer", "ananya123", "ananya_i"])
def test_the_customer_name_is_masked(text: str) -> None:
    masked = safety.mask(text, "Ananya Iyer")
    assert "ananya" not in masked.lower() and "iyer" not in masked.lower()


@pytest.mark.parametrize("text", ["GurpreetSinghBedi", "SinghBedi here", "gurpreetsingh", "Bedi"])
def test_any_run_of_a_long_name_is_masked(text: str) -> None:
    masked = safety.mask(text, "Gurpreet Singh Bedi").lower()
    assert "gurpreet" not in masked and "singh" not in masked and "bedi" not in masked


def test_a_single_initial_is_not_masked_everywhere() -> None:
    # "S." from "S. Karthik" would otherwise blank out every "s" in the message.
    assert safety.mask("Karthik's parcel, S block", "S. Karthik") == "<name>'s parcel, S block"


@pytest.mark.parametrize(
    "text",
    ["Flat 4, Rose Villa, MG Road, pin 560001", "My address is wrong", "I live behind the market", "My name is Ravi", "मेरा नाम रवि है", "என் பெயர் ரவி"],
)
def test_address_and_name_text_never_goes_to_the_llm(text: str) -> None:
    assert safety.mask_for_llm(text, "Ravi Kumar") is None


def test_other_text_goes_masked() -> None:
    assert safety.mask_for_llm("Ravi here, call 9876543210 before coming?", "Ravi Kumar") == "<name> here, call <phone> before coming?"


def test_the_log_filter_masks_numbers() -> None:
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    handler.addFilter(safety.mask_log_record)
    log = logging.getLogger("test_the_log_filter")
    log.addHandler(handler)
    log.propagate = False
    try:
        log.warning("Customer %s at %s", "98765 43210", "pin 560001")
        log.warning("Bad call %s %s", "only one")  # wrong arguments must not raise
    finally:
        log.removeHandler(handler)
    assert records[0].getMessage() == "Customer <phone> at pin <number>"
    assert "only one" in records[1].getMessage()


def test_the_log_filter_masks_tracebacks_too() -> None:
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    handler.addFilter(safety.mask_log_record)
    log = logging.getLogger("test_the_log_filter_masks_tracebacks")
    log.addHandler(handler)
    log.propagate = False
    try:
        try:
            raise ValueError("duplicate key: Key (phone)=(9876543210) already exists")
        except ValueError:
            log.exception("Saving failed")
    finally:
        log.removeHandler(handler)
    formatted = logging.Formatter().format(records[0])
    assert "Saving failed" in formatted and "9876543210" not in formatted and "<phone>" in formatted


def test_uvicorn_can_still_format_an_access_line_after_the_filter() -> None:
    # Bug seen in a local run: the filter set record.args to None, and uvicorn's access formatter
    # unpacks record.args, so every request printed a "Logging error" traceback.
    from uvicorn.logging import AccessFormatter

    args = ("127.0.0.1:52344", "GET", "/api/x?phone=9876543210", "1.1", 200)
    record = logging.makeLogRecord({"name": "uvicorn.access", "levelno": logging.INFO, "levelname": "INFO",
                                    "msg": '%s - "%s %s HTTP/%s" %d', "args": args})
    assert safety.mask_log_record(record)
    line = AccessFormatter(use_colors=False).format(record)
    assert '"GET /api/x?phone=<phone> HTTP/1.1" 200' in line and "9876543210" not in line


def test_a_chat_link_token_never_reaches_the_logs() -> None:
    # Seen in a local run: uvicorn's access line held the token, and the token opens the customer's chat.
    from uvicorn.logging import AccessFormatter

    token = "made-up-token_0123456789abcdefghijABCDEFGHIJ"
    args = ("127.0.0.1:52344", "POST", f"/api/chat/{token}/messages", "1.1", 200)
    record = logging.makeLogRecord({"name": "uvicorn.access", "levelno": logging.INFO, "levelname": "INFO",
                                    "msg": '%s - "%s %s HTTP/%s" %d', "args": args})
    safety.mask_log_record(record)
    line = AccessFormatter(use_colors=False).format(record)
    assert '"POST /api/chat/<token>/messages HTTP/1.1" 200' in line and token not in line


def test_a_number_argument_is_masked_too() -> None:
    record = logging.makeLogRecord({"msg": "Customer %d called", "args": (9876543210,)})
    safety.mask_log_record(record)
    assert record.getMessage() == "Customer <phone> called"


# ==========================================
# 4. PROMISE GUARD
# ==========================================
@pytest.mark.parametrize(
    "text",
    ["We cannot offer a discount", "Free delivery on your next order", "आपको रिफंड मिलेगा", "मुफ्त डिलीवरी", "இலவச டெலிவரி", "Get 10% off"],
)
def test_promise_wording_is_caught(text: str) -> None:
    assert safety.contains_promise(text)


@pytest.mark.parametrize("text", ["Your delivery is booked for tomorrow evening", "कल शाम डिलीवरी होगी", "Thank you"])
def test_ordinary_replies_pass(text: str) -> None:
    assert not safety.contains_promise(text)


def all_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in all_strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in all_strings(item)]
    return []


def test_no_template_promises_anything() -> None:
    """Customers only see templates, so every template string is checked."""
    files = sorted(TEMPLATES.glob("*.json"))
    if not files:
        pytest.skip("No templates yet: they arrive in Phase 4")
    for path in files:
        for text in all_strings(json.loads(path.read_text(encoding="utf-8"))):
            assert not safety.contains_promise(text), f"{path.name}: {text}"



def test_a_upi_id_and_a_chat_link_never_reach_the_llm() -> None:
    masked = safety.mask_for_llm("Send it tomorrow, I paid from ravi.k@okaxis, see /chat/AbC123xyz_-9")
    assert masked is not None
    assert "ravi.k@okaxis" not in masked and "okaxis" not in masked and "AbC123xyz" not in masked


@pytest.mark.parametrize("text", ["स्टॉप", "स्टॉप।", "ஸ்டாப்", "ஸ்டாப்.", "please स्टॉप"])
def test_stop_in_hindi_or_tamil_letters_is_an_opt_out(text: str) -> None:
    # Bug found on a voice call: a spoken "STOP" was written down as "ஸ்டாப்" and missed.
    assert safety.is_opt_out(text)


def test_a_bus_stop_is_not_an_opt_out() -> None:
    assert not safety.is_opt_out("बस स्टॉप के पास") and not safety.is_opt_out("பஸ் ஸ்டாப் அருகில்")
