"""Templates and the dates, slots and day lists inside them, in all four languages."""

# ==========================================
# 1. SETUP
# ==========================================
from datetime import date, datetime, timezone

import pytest

from scripts import template_sheet
from src import parsing, replies

TUESDAY_10AM_IST = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)
TUESDAY_9PM_IST = datetime(2026, 12, 22, 15, 30, tzinfo=timezone.utc)
FRIDAY_10AM_IST = datetime(2026, 12, 25, 4, 30, tzinfo=timezone.utc)
SAMPLE_VALUES = {
    "greeting": "Hi,", "name": "Asha", "brand": "boAt", "amount": "999", "days": "tomorrow", "date": "tomorrow",
    "slot": "evening", "slots": "morning", "pincode": "411014", "line1": "Flat 12", "landmark": "City Hospital",
    "ops_contact": "ops@example.test",
}


# ==========================================
# 2. TEMPLATES
# ==========================================
def test_every_language_has_the_same_templates_and_placeholders() -> None:
    replies.check_templates()
    for lang in replies.LANGUAGES:
        assert set(replies.TEMPLATES[lang]["words"]["slots"]) == set(parsing.SLOTS)
        assert len(replies.TEMPLATES[lang]["words"]["weekdays"]) == 7
        assert len(replies.TEMPLATES[lang]["words"]["months"]) == 12


@pytest.mark.parametrize("lang", replies.LANGUAGES)
def test_every_template_renders(lang: str) -> None:
    for key in replies.TEMPLATES[lang]["text"]:
        text = replies.render(key, lang, **SAMPLE_VALUES)
        assert text and "{" not in text


def test_greeting_with_and_without_a_name() -> None:
    assert replies.greeting("Asha", "hi") == "नमस्ते Asha,"
    assert replies.greeting(None, "ta") == "வணக்கம்,"


@pytest.mark.parametrize("lang", replies.LANGUAGES)
def test_the_formal_tone_rewords_only_its_own_templates(lang: str) -> None:
    for key in replies.TEMPLATES[lang]["text"]:
        formal, friendly = replies.render(key, lang, "formal", **SAMPLE_VALUES), replies.render(key, lang, **SAMPLE_VALUES)
        assert (formal != friendly) == (key in replies.TONE_KEYS), key
    assert replies.greeting("Asha", "en", "formal") == "Dear Asha,"


# ==========================================
# 3. DATES, SLOTS AND DAY LISTS
# ==========================================
@pytest.mark.parametrize(
    ("lang", "expected"),
    [("en", "tomorrow (Wed 23 Dec)"), ("hinglish", "kal (Wed 23 Dec)"), ("hi", "कल (बुधवार 23 दिसंबर)"), ("ta", "நாளை (புதன் 23 டிசம்பர்)")],
)
def test_format_date_says_tomorrow_and_the_date(lang: str, expected: str) -> None:
    assert replies.format_date(date(2026, 12, 23), TUESDAY_10AM_IST, lang) == expected


def test_a_date_further_ahead_has_no_relative_word() -> None:
    assert replies.format_date(date(2026, 12, 24), TUESDAY_10AM_IST, "en") == "Thu 24 Dec"


def test_the_days_on_offer_skip_sunday_and_a_finished_today() -> None:
    assert replies.format_days(parsing.bookable_days(TUESDAY_10AM_IST), TUESDAY_10AM_IST, "en") == "today, tomorrow, Thu 24 Dec or Fri 25 Dec"
    assert replies.format_days(parsing.bookable_days(TUESDAY_9PM_IST), TUESDAY_9PM_IST, "en") == "tomorrow, Thu 24 Dec or Fri 25 Dec"
    assert replies.format_days(parsing.bookable_days(FRIDAY_10AM_IST), FRIDAY_10AM_IST, "hi") == "आज, कल या सोमवार 28 दिसंबर"


def test_slots_in_each_language() -> None:
    assert replies.format_slots(["afternoon", "evening"], "hinglish") == "dopahar ya shaam"
    assert replies.format_slots(["evening"], "ta") == "மாலை"


# ==========================================
# 4. THE REVIEW SHEET FOR NATIVE SPEAKERS
# ==========================================
def test_the_review_sheet_shows_the_templates_as_they_are() -> None:
    """docs/template_review.md is what native speakers read, so it must match the templates."""
    assert template_sheet.SHEET.read_text(encoding="utf-8") == template_sheet.sheet(), "Run: python -m scripts.template_sheet"
