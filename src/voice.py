"""A voice call with Gemini Live, from the customer's chat page.

The browser talks to Gemini directly, with a short-lived token that is locked to our prompt and
functions, so the Gemini key never leaves the server. Gemini words its own speech (the one agreed
exception to CLAUDE.md rule 1), but it can only ask for a change: each function call comes back to
conversation.voice_action(), which uses the same state machine and safe writes as the chat.
"""

# ==========================================
# 1. SETUP
# ==========================================
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from src import extract, parsing, safety

log = logging.getLogger(__name__)

PROMPT = (Path(__file__).resolve().parent / "prompts" / "voice.txt").read_text(encoding="utf-8")
TOKEN_URL = "https://generativelanguage.googleapis.com/v1beta/auth_tokens"
SOCKET_URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained"
DEFAULT_MODEL = "gemini-3.8-live"  # gemini-4-live answered Hinglish in Bengali (tested 2026-12-27)
MAX_CALL_MINUTES = 10  # the token stops working after this
MAX_CALLS = 5  # per conversation: anyone with the chat link can start one, and each costs money
USD_PER_MINUTE = 0.023  # $0.005 listening and $0.018 speaking, as if both all the time: an upper estimate
LANGUAGE_NAMES = {"en": "English", "hinglish": "Hinglish", "hi": "Hindi", "ta": "Tamil"}
REASONS = {
    "CUSTOMER_NOT_REACHABLE": "the customer could not be reached",
    "FUTURE_DELIVERY_REQUESTED": "the customer asked for a later day",
    "ADDRESS_ISSUE": "a problem with the address",
    "COD_NOT_READY": "the cash was not ready",
    "CUSTOMER_REFUSED": "the parcel was refused",
}
DAYS = ["today", "tomorrow", "day_after_tomorrow", *parsing.WEEKDAYS]
# Function name -> what it does, and the brand action it needs. The server checks the brand again.
FUNCTIONS: dict[str, tuple[str, str | None]] = {
    "offer_delivery": ("The customer wants the parcel delivered on a day and slot. Returns a summary to confirm, or what is missing.", "reattempt"),
    "offer_prepaid": ("The customer wants to pay online instead of cash. Returns a summary to confirm.", "prepaid"),
    "offer_return": ("The customer does not want the parcel. Returns a summary to confirm.", "rto"),
    "confirm": ("The customer has just said a clear yes to the summary you read out.", None),
    "stop_messages": ("The customer asks for no more messages or calls.", None),
    "ask_for_person": ("The customer needs a person, or no day works for them.", None),
}
ACTION_NAMES = {"reattempt": "a new delivery day and slot", "prepaid": "paying online", "rto": "returning the parcel"}


def enabled() -> bool:
    return os.environ.get("VOICE_ENABLED", "").strip().lower() == "true" and bool(os.environ.get("GEMINI_API_KEY"))


def model() -> str:
    return os.environ.get("VOICE_MODEL", "").strip() or DEFAULT_MODEL


# ==========================================
# 2. WHAT GEMINI IS TOLD
# ==========================================
def session_setup(brand: str, reason: str, language: str, allowed: list[str], days: str, today: str) -> dict[str, Any]:
    """The whole session, fixed on the server. It holds no name, phone number, address or AWB."""
    actions = ", ".join(name for action, name in ACTION_NAMES.items() if action in allowed) or "nothing: call ask_for_person"
    prompt = PROMPT.format(
        brand=brand, reason=REASONS.get(reason, "not known"), language=LANGUAGE_NAMES[language], actions=actions, days=days, today=today
    )
    functions = [declaration(name, text) for name, (text, needs) in FUNCTIONS.items() if needs is None or needs in allowed]
    return {
        "model": f"models/{model()}",
        "generationConfig": {"responseModalities": ["AUDIO"]},
        "systemInstruction": {"parts": [{"text": prompt}]},
        "tools": [{"functionDeclarations": functions}],
        # Tested 2026-12-27: without the hint a Tamil yes was read right 2 times in 6, with it 6 in 6.
        # Hindi and Hinglish need none, and with all three languages given "haan" came back as "heart".
        "inputAudioTranscription": {"languageCodes": ["ta-IN"]} if language == "ta" else {},
        "outputAudioTranscription": {},
    }


def declaration(name: str, text: str) -> dict[str, Any]:
    if name != "offer_delivery":
        return {"name": name, "description": text}
    properties = {
        "day": {"type": "STRING", "enum": DAYS, "description": "As the customer said it: kal is tomorrow."},
        "slot": {"type": "STRING", "enum": list(parsing.SLOTS)},
    }
    return {"name": name, "description": text, "parameters": {"type": "OBJECT", "properties": properties}}


# ==========================================
# 3. THE TOKEN FOR THE BROWSER
# ==========================================
def create_token(setup: dict[str, Any], now: datetime) -> str | None:
    """A token for one call, locked to this setup. None if Gemini does not give one."""
    body = {
        "uses": 1,
        "expireTime": rfc3339(now + timedelta(minutes=MAX_CALL_MINUTES)),
        "newSessionExpireTime": rfc3339(now + timedelta(minutes=1)),
        "bidiGenerateContentSetup": setup,
    }
    try:
        response = extract.http_client().post(TOKEN_URL, json=body, headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]})
        token = response.json().get("name") if response.status_code == 200 else None
    except (httpx.TransportError, ValueError) as error:
        log.warning("Voice: no token from Gemini (%s)", type(error).__name__)
        return None
    if not token:
        log.warning("Voice: Gemini answered %d to a token request", response.status_code)
    return token


def rfc3339(moment: datetime) -> str:
    return moment.astimezone(parsing.IST).isoformat(timespec="seconds")


# ==========================================
# 4. WHAT WAS SAID: A YES, OR A PROMISE?
# ==========================================
# A Tamil yes, as the transcription may write it. Only in a Tamil call: "am" is an English word.
TAMIL_YES = ("am", "aam", "aama", "amam", "sari", "seri", "ஆமாம்", "சரிங்க", "எஸ்", "யெஸ்")


def says_yes(heard: str, lang: str, outcome: dict[str, Any] | None, now: datetime) -> bool:
    """Whether the customer's own words, since the summary, agree to it. Gemini calling confirm is
    not enough. "Yes, but Friday" is a change; "yes, tomorrow evening" repeats the summary."""
    tokens = parsing.words(heard)
    yes_words = parsing.YES_WORDS + (TAMIL_YES if lang == "ta" else ())
    if not any(token in yes_words for token in tokens) or any(token in parsing.NO_WORDS for token in tokens):
        return False
    day, slot = parsing.find_day(heard), parsing.find_slot(heard)
    outcome = outcome or {}
    same_day = day is None or parsing.resolve_day(day, now).isoformat() == outcome.get("date")
    return same_day and (slot is None or slot == outcome.get("slot"))


# Promise words that mean something else in ordinary speech: "छूट गई" is "was missed".
NOT_A_PROMISE = (
    "you free", "feel free", "free hain", "free ho", "free hote", "free rahenge", "chhoot gaya", "chhoot gayi", "chhut gaya", "chhut gayi",
    "छूट गई", "छूट गयी", "छूट गया", "छूट गए", "फ्री हैं", "फ्री हो", "फ्री होंगे", "फ्री रहेंगे",
)


def sounds_like_promise(text: str) -> bool:
    """Whether the agent may have promised something. "I cannot offer a discount" is what it should say."""
    normalised = parsing.normalise(text)
    for phrase in NOT_A_PROMISE:
        normalised = normalised.replace(f" {phrase} ", " ")
    return safety.contains_promise(normalised) and not parsing.has_any(normalised, parsing.NOT_WORDS)
