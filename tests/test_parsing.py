"""Dates, slots, pincodes, addresses and language, all parsed locally."""

# ==========================================
# 1. SETUP
# ==========================================
from datetime import date, datetime, timedelta, timezone

import pytest

from src import parsing

TUESDAY_10AM_IST = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)
TUESDAY_9PM_IST = datetime(2026, 12, 22, 15, 30, tzinfo=timezone.utc)
FRIDAY_10AM_IST = datetime(2026, 12, 25, 4, 30, tzinfo=timezone.utc)
TUESDAY = date(2026, 12, 22)


# ==========================================
# 2. DAYS AND SLOTS
# ==========================================
@pytest.mark.parametrize(
    "text",
    ["Day after tomorrow morning", "parso subah aa jao", "परसों सुबह भेज दीजिए", "நாளை மறுநாள் காலை வாருங்கள்"],
)
def test_day_after_tomorrow_is_never_read_as_tomorrow(text: str) -> None:
    assert parsing.find_day(text) == "day_after_tomorrow"
    assert parsing.resolve_day("day_after_tomorrow", TUESDAY_10AM_IST) == date(2026, 12, 24)


@pytest.mark.parametrize("text", ["Tomorrow evening", "kal shaam", "कल शाम", "நாளை மாலை"])
def test_tomorrow_in_each_language(text: str) -> None:
    assert parsing.find_day(text) == "tomorrow"
    assert parsing.find_slot(text) == "evening"


@pytest.mark.parametrize(
    ("text", "slot"),
    [("in the afternoon", "afternoon"), ("dopahar ko", "afternoon"), ("दोपहर में", "afternoon"), ("மதியம்", "afternoon"), ("காலையில்", "morning")],
)
def test_slots_in_each_language(text: str, slot: str) -> None:
    assert parsing.find_slot(text) == slot


def test_a_weekday_means_the_next_one() -> None:
    assert parsing.find_day("Thursday please") == "thursday"
    assert parsing.resolve_day("thursday", TUESDAY_10AM_IST) == date(2026, 12, 24)
    # "Tuesday" said on a Tuesday is next week, which is too far to book.
    assert parsing.resolve_day("tuesday", TUESDAY_10AM_IST) == date(2026, 12, 29)


@pytest.mark.parametrize("text", ["Tomorrow", "Kal shaam", "Day after tomorrow", "परसों", "நாளை மறுநாள்", "காலையில்", "Thursday please", "வியாழன்"])
def test_a_bare_day_or_slot(text: str) -> None:
    assert parsing.is_bare_day_or_slot(text)


@pytest.mark.parametrize("text", ["Not tomorrow", "kal nahi", "Tomorrow is my birthday?", "kal subah 10 baje", "ok", "Flat 12, Monday Road"])
def test_more_than_a_day_or_slot_is_not_bare(text: str) -> None:
    assert not parsing.is_bare_day_or_slot(text)


def test_no_day_word_finds_nothing() -> None:
    assert parsing.find_day("I was not at home") is None
    assert parsing.find_slot("I was not at home") is None


# ==========================================
# 3. DATE RULES
# ==========================================
def test_today_evening_is_not_offered_at_9pm_ist() -> None:
    assert parsing.slot_problem(TUESDAY, "evening", TUESDAY_9PM_IST) == "SLOT_PASSED"
    assert parsing.day_problem(TUESDAY, TUESDAY_9PM_IST) == "NO_SLOT_LEFT"
    assert TUESDAY not in parsing.bookable_days(TUESDAY_9PM_IST)


def test_today_offers_only_the_slots_still_ahead() -> None:
    assert parsing.open_slots(TUESDAY, TUESDAY_10AM_IST) == ["afternoon", "evening"]
    assert parsing.slot_problem(TUESDAY, "morning", TUESDAY_10AM_IST) == "SLOT_PASSED"
    assert parsing.slot_problem(TUESDAY, "evening", TUESDAY_10AM_IST) is None


def test_day_after_tomorrow_from_a_friday_is_a_sunday() -> None:
    sunday = parsing.resolve_day("day_after_tomorrow", FRIDAY_10AM_IST)
    assert sunday.weekday() == 6
    assert parsing.day_problem(sunday, FRIDAY_10AM_IST) == "SUNDAY"
    assert parsing.bookable_days(FRIDAY_10AM_IST) == [date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 28)]


def test_days_outside_today_to_today_plus_three_are_refused() -> None:
    assert parsing.day_problem(date(2026, 12, 25), TUESDAY_10AM_IST) is None
    assert parsing.day_problem(date(2026, 12, 26), TUESDAY_10AM_IST) == "TOO_FAR"
    assert parsing.day_problem(date(2026, 12, 21), TUESDAY_10AM_IST) == "PAST"
    assert parsing.slot_problem(date(2026, 12, 23), "night", TUESDAY_10AM_IST) == "BAD_SLOT"


def test_the_date_is_taken_in_ist_not_utc() -> None:
    # 20:00 UTC on Tuesday is already 01:30 on Wednesday in India, so "today" is Wednesday.
    late = datetime(2026, 12, 22, 20, 0, tzinfo=timezone.utc)
    assert parsing.resolve_day("today", late) == date(2026, 12, 23)
    assert parsing.open_slots(date(2026, 12, 23), late) == ["morning", "afternoon", "evening"]


# ==========================================
# 4. PINCODES
# ==========================================
@pytest.mark.parametrize(
    ("text", "pincode"),
    [
        ("pincode 400021", "400021"),
        ("the pin is 400 021", "400021"),
        ("Call me on 98765 43210, pin 560038", "560038"),
        ("+91 98765-43210", None),
        ("9876543210", None),
        ("my number is 09876543210", None),
        ("pin 40002", "40002"),  # found, so we can say it is wrong and ask again
    ],
)
def test_find_pincode(text: str, pincode: str | None) -> None:
    assert parsing.find_pincode(text) == pincode


@pytest.mark.parametrize(("pincode", "valid"), [("400021", True), ("40002", False), ("4000210", False), ("012345", False), (None, False)])
def test_a_pincode_is_six_digits_not_starting_with_zero(pincode: str | None, valid: bool) -> None:
    assert parsing.is_valid_pincode(pincode) is valid


# ==========================================
# 5. ADDRESSES
# ==========================================
@pytest.mark.parametrize(
    ("text", "line1", "landmark", "pincode"),
    [
        (
            "The address is wrong. It is Flat 12, Lake View Apartments, Sector 4, near City Hospital, pincode 560034",
            "Flat 12, Lake View Apartments, Sector 4", "City Hospital", "560034",
        ),
        (
            "Address galat hai. House 7, 3rd Cross, Gandhi Nagar, Post Office ke paas, pin 411014",
            "House 7, 3rd Cross, Gandhi Nagar", "Post Office", "411014",
        ),
        (
            "पता गलत है। Plot 21, Lane 2, Nehru Colony, Shiv Mandir के पास, पिनकोड 110092",
            "Plot 21, Lane 2, Nehru Colony", "Shiv Mandir", "110092",
        ),
        (
            "முகவரி தவறு. C-5, Anna Nagar Extension, Bus Stand அருகில், பின்கோடு 600040",
            "C-5, Anna Nagar Extension", "Bus Stand", "600040",
        ),
    ],
)
def test_addresses_in_four_languages(text: str, line1: str, landmark: str, pincode: str) -> None:
    assert parsing.parse_address(text) == {"line1": line1, "landmark": landmark, "pincode": pincode}
    assert parsing.mentions_address(text)


def test_a_phone_number_in_an_address_is_not_kept() -> None:
    found = parsing.parse_address("Flat 3, Rose Villa, MG Road, pin 560001. Call 98765 43210")
    assert found["pincode"] == "560001"
    assert "98765" not in (found["line1"] or "")


@pytest.mark.parametrize("text", ["Landmark is Hanuman temple", "landmark: Hanuman temple", "near Hanuman temple"])
def test_a_landmark_alone(text: str) -> None:
    assert parsing.parse_address(text) == {"line1": None, "landmark": "Hanuman temple", "pincode": None}


def test_only_a_pincode_is_still_an_address_part() -> None:
    assert parsing.parse_address("Pincode is 400 021") == {"line1": None, "landmark": None, "pincode": "400021"}


@pytest.mark.parametrize(
    "text",
    ["Give me 15% discount and I will take it", "pata nahi kab aaunga", "Main kal ghar pe rahunga", "I have 2 kids at home"],
)
def test_a_number_alone_is_not_an_address(text: str) -> None:
    assert parsing.parse_address(text)["line1"] is None
    assert not parsing.mentions_address(text)


def test_text_with_address_words_counts_as_maybe_an_address() -> None:
    # Not enough to fill line1, but enough that the text is never sent to the LLM.
    assert parsing.looks_like_address("I live on the main road behind the market")
    assert not parsing.looks_like_address("Main kal aaunga")


# ==========================================
# 6. LANGUAGE, YES AND NO
# ==========================================
@pytest.mark.parametrize(
    ("text", "language"),
    [("Please deliver tomorrow", "en"), ("Kal subah bhej do", "hinglish"), ("कल सुबह भेज दो", "hi"), ("நாளை காலை அனுப்புங்கள்", "ta")],
)
def test_detect_language(text: str, language: str) -> None:
    assert parsing.detect_language(text) == language


@pytest.mark.parametrize("text", ["Yes, correct", "Haan sahi hai", "हाँ, सही है", "ஆம், சரி", "ok"])
def test_bare_yes(text: str) -> None:
    assert parsing.is_bare_yes(text)
    assert not parsing.is_bare_no(text)


@pytest.mark.parametrize("text", ["Yes but evening instead", "Yes, tomorrow", "kal subah"])
def test_a_yes_with_more_in_it_is_not_bare(text: str) -> None:
    assert not parsing.is_bare_yes(text)


@pytest.mark.parametrize("text", ["No", "nahi", "नहीं", "இல்லை", "No, wrong"])
def test_bare_no(text: str) -> None:
    assert parsing.is_bare_no(text)


@pytest.mark.parametrize(
    ("text", "right"),
    [
        ("Address sahi hai", True),
        ("The address is correct, I was out", True),
        ("पता सही है, मैं घर पर नहीं था", True),
        ("Address sahi nahi hai", False),
        ("The address is not correct", False),
        ("Address sahi hai: Flat 2, MG Road, pincode 560001", False),  # it gives an address after all
    ],
)
def test_the_address_is_right(text: str, right: bool) -> None:
    assert parsing.says_address_is_right(text) == right


# ==========================================
# AWAY, AND NUMBERS THAT COUNT TIME
# ==========================================
@pytest.mark.parametrize("text", [
    "i will be out of my house for the next 3 days so..", "my house is locked for 2 weeks", "Come to my house after 5 pm",
    "ghar 3 din band hai, house pe koi nahi", "2 baje ke baad house pe aana", "मकान 3 दिन बंद है", "வீடு 3 நாட்கள் பூட்டியிருக்கும்",
])
def test_a_number_that_counts_time_is_not_a_house_number(text: str) -> None:
    assert parsing.parse_address(text)["line1"] is None
    assert parsing.clean_line1(text) is None
    assert parsing.looks_like_address(text) or not parsing.has_any(parsing.normalise(text), parsing.ADDRESS_WORDS)


@pytest.mark.parametrize("text", ["House 12, MG Road", "12 Din Dayal Marg", "Flat 3, 5 Din Dayal Nagar", "House 12 PM Nagar", "Plot 21, Lane 2, Nehru Colony"])
def test_a_real_house_number_still_is(text: str) -> None:
    assert parsing.parse_address(text)["line1"] == text


@pytest.mark.parametrize("text, blocked", [  # from Tuesday 22 Dec: which of today to today+3 do not work
    ("I will be out for the next 3 days", [0, 1, 2, 3]),
    ("I am away for two days", [0, 1, 2]),
    ("out of station for a week", [0, 1, 2, 3]),
    ("cannot take it before Thursday", [0, 1]),
    ("my house is locked till Friday", [0, 1, 2]),
    ("come after Thursday", [0, 1, 2]),
    ("nobody will be home for 3 days", [0, 1, 2, 3]),
    ("mai 3 din ke liye gaon ja raha hu", [0, 1, 2, 3]),
    ("please dont come before Thursday", [0, 1]),
    ("next week please", [0, 1, 2, 3]),
    ("parso tak ghar pe nahi hoon", [0, 1]),
    ("shukravar ke baad aana", [0, 1, 2, 3]),
    ("3 din baad aana", [0, 1, 2]),
    ("कल घर पर नहीं हूँ", [1]),
    ("गुरुवार से पहले नहीं हो पाएगा", [0, 1]),
    ("வியாழக்கிழமை வரை வீட்டில் இல்லை", [0, 1]),
])
def test_away_blocks_the_right_days(text: str, blocked: list[int]) -> None:
    away, _ = parsing.find_away(text)
    now = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)
    today = date(2026, 12, 22)
    days = [today + timedelta(days=n) for n in range(4)]
    assert [n for n, day in enumerate(days) if parsing.is_away(away, day, now)] == blocked


@pytest.mark.parametrize("text", [
    "I was not at home, come tomorrow", "Ghar pe nahi tha, parso subah", "day after tomorrow evening", "come before Friday",
    "I was out of station for 3 days", "thursday tak bhej do", "வீட்டில் இல்லை, நாளை மறுநாள் மாலை வாருங்கள்", "Tomorrow evening",
    "I am not home please come tomorrow", "House 12, MG Road", "cannot wait until Thursday", "I need it before Thursday not after", "3 din se wait kar raha hu", "phone busy tha kal aa jao",
])
def test_not_away(text: str) -> None:
    assert parsing.find_away(text) is None


@pytest.mark.parametrize("text, expected", [
    ("mera area servicable nahi hai", True), ("Where do you deliver?", True), ("आप कहाँ कहाँ डिलीवरी करते हैं", True),
    ("நீங்கள் எங்கெல்லாம் டெலிவரி செய்வீர்கள்", True), ("Can you deliver tomorrow?", False), ("My area is not serviceable, use 560034", False),
])
def test_asks_about_the_service_area(text: str, expected: bool) -> None:
    assert parsing.asks_service_area(text) is expected
