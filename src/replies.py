"""Customer-facing text. Every reply is a template from src/templates/, in the customer's language.
The LLM never writes text a customer sees, and a test checks every template for promises."""

# ==========================================
# 1. SETUP
# ==========================================
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from string import Formatter
from typing import Any

from src import parsing

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
LANGUAGES = ("en", "hinglish", "hi", "ta")
TEMPLATES = {lang: json.loads((TEMPLATE_DIR / f"{lang}.json").read_text(encoding="utf-8")) for lang in LANGUAGES}
# A brand's tone (brand_config). Friendly is the "text" section as written. Formal rewords only the
# greeting, the closing thanks and the handover, so every other template reads the same in both.
TONES = ("friendly", "formal")
TONE_KEYS = ("greet", "greet_name", "done_ack", "handover")


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(text) if name}


def check_templates() -> None:
    """Every language has the same templates with the same placeholders, or the app does not start."""
    english = TEMPLATES["en"]["text"]
    for lang in LANGUAGES[1:]:
        texts = TEMPLATES[lang]["text"]
        if texts.keys() != english.keys():
            raise RuntimeError(f"templates/{lang}.json and en.json have different keys: {sorted(texts.keys() ^ english.keys())}")
        for key, text in english.items():
            if placeholders(texts[key]) != placeholders(text):
                raise RuntimeError(f"templates/{lang}.json: {key} has placeholders {placeholders(texts[key])}, en.json has {placeholders(text)}")
    for lang in LANGUAGES:
        tones = TEMPLATES[lang].get("tones", {})
        if set(tones) != set(TONES[1:]):
            raise RuntimeError(f"templates/{lang}.json has tones {sorted(tones)}, expected {list(TONES[1:])}")
        for tone, texts in tones.items():
            if set(texts) != set(TONE_KEYS):
                raise RuntimeError(f"templates/{lang}.json: the {tone} tone rewords {sorted(texts)}, expected {list(TONE_KEYS)}")
            for key, text in texts.items():
                if placeholders(text) != placeholders(TEMPLATES[lang]["text"][key]):
                    raise RuntimeError(f"templates/{lang}.json: {tone} {key} has other placeholders than the text section")


check_templates()


# ==========================================
# 2. RENDER
# ==========================================
def render(key: str, language: str, tone: str = "friendly", **values: str) -> str:
    """One template in the brand's tone, filled in. Values are already in the reply language."""
    return template(key, language, tone).format(**values)


def template(key: str, language: str, tone: str = "friendly") -> str:
    if tone != "friendly" and key in TONE_KEYS:
        return TEMPLATES[language]["tones"][tone][key]
    return TEMPLATES[language]["text"][key]


def greeting(name: str | None, language: str, tone: str = "friendly") -> str:
    return render("greet_name", language, tone, name=name) if name else render("greet", language, tone)


# ==========================================
# 3. DATES AND SLOTS IN EACH LANGUAGE
# ==========================================
def words(language: str) -> dict[str, Any]:
    return TEMPLATES[language]["words"]


def slot_name(slot: str, language: str) -> str:
    return words(language)["slots"][slot]


def join_or(items: list[str], language: str) -> str:
    """"a, b or c" in the reply language."""
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} {words(language)['or']} {items[-1]}"


def date_label(day: date, language: str) -> str:
    """"Thu 24 Dec", "गुरुवार 24 दिसंबर"."""
    vocab = words(language)
    return f"{vocab['weekdays'][day.weekday()]} {day.day} {vocab['months'][day.month - 1]}"


def format_date(day: date, now: datetime, language: str) -> str:
    """The date for a summary: "tomorrow (Wed 23 Dec)", or "Thu 24 Dec" further ahead."""
    today = now.astimezone(parsing.IST).date()
    relative = {today: "today", today + timedelta(days=1): "tomorrow"}.get(day)
    return f"{words(language)[relative]} ({date_label(day, language)})" if relative else date_label(day, language)


def format_days(days: list[date], now: datetime, language: str) -> str:
    """The days we can offer: "today, tomorrow, Thu 24 Dec or Fri 25 Dec"."""
    today = now.astimezone(parsing.IST).date()
    names = {today: words(language)["today"], today + timedelta(days=1): words(language)["tomorrow"]}
    return join_or([names.get(day) or date_label(day, language) for day in days], language)


def format_slots(slots: list[str], language: str) -> str:
    return join_or([slot_name(slot, language) for slot in slots], language)


# ==========================================
# 4. CHAT BUTTONS
# ==========================================
# A button sends its label as the customer's message, so each label is a word parsing.py reads back.
def day_button(day: date, now: datetime, language: str) -> str:
    """"Tomorrow", "Kal", "गुरुवार": today and tomorrow by name, later days by weekday."""
    today = now.astimezone(parsing.IST).date()
    vocab = words(language)
    relative = {today: vocab["today"], today + timedelta(days=1): vocab["tomorrow"]}.get(day)
    return capitalise(relative or vocab["weekday_names"][day.weekday()])


def slot_button(slot: str, language: str) -> str:
    return capitalise(slot_name(slot, language))


def capitalise(text: str) -> str:
    return text[:1].upper() + text[1:]
