"""What the customer means. Local checks first; Gemini sees masked text only when they cannot tell.

The LLM only extracts: it turns a masked message into JSON. Code decides what happens next.
Gemini never sees an address, a phone number or the customer's name. If Gemini is down, slow,
not configured or returns bad JSON, the keyword fallback answers and the app still works.
"""

# ==========================================
# 1. SETUP
# ==========================================
import logging
import os
import re
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, TypedDict

import httpx
from pydantic import BaseModel

from src import parsing, safety

log = logging.getLogger(__name__)
# httpx logs every URL at INFO. Ours hold no private data, but keep the logs quiet and uniform.
logging.getLogger("httpx").setLevel(logging.WARNING)

PROMPT = (Path(__file__).resolve().parent / "prompts" / "extract.txt").read_text(encoding="utf-8")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
TIMEOUT_SECONDS = 6.0  # the customer is waiting; after this the keyword fallback answers
HTTP: httpx.Client | None = None
# US dollars per million tokens, input then output, from the Gemini pricing page (December 2026).
PRICES_PER_MILLION = {"gemini-3.1-flash-lite": (0.25, 1.50), "gemini-3.5-flash-lite": (0.30, 2.50)}


class Intent(StrEnum):
    RESCHEDULE = "reschedule"
    FIX_ADDRESS = "fix_address"
    PAY_ONLINE = "pay_online"
    REFUSE = "refuse"
    CONFIRM = "confirm"
    DENY = "deny"
    OPT_OUT = "opt_out"
    ABUSE = "abuse"
    ASKS_HUMAN = "asks_human"
    ASKS_DISCOUNT = "asks_discount"
    OFF_TOPIC = "off_topic"
    UNCLEAR = "unclear"


Day = Literal["today", "tomorrow", "day_after_tomorrow", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
Slot = Literal["morning", "afternoon", "evening"]
Language = Literal["en", "hinglish", "hi", "ta"]


class Extraction(BaseModel):
    """What Gemini must return. Anything that does not fit is rejected, and the keyword fallback answers."""

    intent: Intent
    day: Day | None = None
    slot: Slot | None = None
    language: Language | None = None
    review: bool = False  # a person at the desk should read this chat; the bot still carries on


class Understanding(TypedDict):
    intent: str
    day: str | None  # a day word; parsing.resolve_day() turns it into a date, never the LLM
    slot: str | None
    language: str
    pincode: str | None  # parsed locally, as written; valid only if parsing.is_valid_pincode()
    line1: str | None
    landmark: str | None
    source: str  # local, gemini or keywords
    input_tokens: int  # Gemini tokens, for the cost per rescue (0 when Gemini was not asked)
    output_tokens: int
    abusive: bool  # rude, whatever else the message says
    review: bool  # Gemini asked for a person to read this chat
    away: parsing.Away | None  # days the customer cannot take a delivery: parsing.find_away


def nullable(values: tuple[str, ...]) -> dict[str, Any]:
    return {"anyOf": [{"type": "string", "enum": list(values)}, {"type": "null"}]}


RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": [intent.value for intent in Intent]},
        "day": nullable(("today", "tomorrow", "day_after_tomorrow", *parsing.WEEKDAYS)),
        "slot": nullable(parsing.SLOTS),
        "language": nullable(("en", "hinglish", "hi", "ta")),
        "review": {"type": "boolean"},
    },
    "required": ["intent", "day", "slot", "language", "review"],
}


def http_client() -> httpx.Client:
    global HTTP
    if HTTP is None:
        HTTP = httpx.Client(timeout=TIMEOUT_SECONDS)
    return HTTP


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """What one Gemini call cost. A model missing from the price table counts as 0, with a warning."""
    if model not in PRICES_PER_MILLION:
        log.warning("No price known for Gemini model %s: its cost is recorded as 0", model)
        return 0.0
    input_price, output_price = PRICES_PER_MILLION[model]
    return (input_tokens * input_price + output_tokens * output_price) / 1_000_000


# ==========================================
# 2. UNDERSTAND ONE MESSAGE
# ==========================================
def understand(text: str, customer_name: str | None = None, allow_llm: bool = True) -> Understanding:
    """The intent and details of one customer message, checked in the plan's order:
    STOP, abuse, local parsing, then Gemini with masked text, then keywords. A rude message that
    also asks for a delivery is not clear, so it skips the local shortcuts and Gemini reads it.
    allow_llm=False when the message answers an address question: it then never goes to Gemini."""
    address = parsing.parse_address(text)
    result = Understanding(
        intent=Intent.UNCLEAR.value,
        day=parsing.find_day(text),
        slot=parsing.find_slot(text),
        language=parsing.detect_language(text),
        pincode=address["pincode"],
        line1=address["line1"],
        landmark=address["landmark"],
        source="local",
        input_tokens=0,
        output_tokens=0,
        abusive=safety.is_abusive(text),
        review=False,
        away=None,
    )
    # 1 and 2: STOP, then abuse. Local, and before anything else. Rude and nothing more ends the chat.
    if safety.is_opt_out(text):
        result["intent"] = Intent.OPT_OUT.value
        return result
    away = parsing.find_away(text)
    if result["abusive"] and not away and not asks_for_delivery(text, result):
        result["intent"] = Intent.ABUSE.value
        return result

    # Away on some days. What else the message says is read from the rest of it, so "not home tomorrow,
    # come Friday" asks for Friday. All local: "out of my house" may not go to Gemini.
    if away and not parsing.has_any(parsing.normalise(text), CANCEL_WORDS):
        return understand_away(result, *away)

    # 3: dates, slots, yes or no, pincode and address. A rude message goes past the shortcuts to
    # Gemini, which decides whether to carry on, unless it holds an address: that never leaves here.
    rude_and_unclear = result["abusive"] and not parsing.looks_like_address(text)
    intent = None if rude_and_unclear else local_intent(text, result)
    if intent:
        result["intent"] = intent
        return result

    # 4: Gemini, only now, and only with masked text that cannot hold an address.
    masked = safety.mask_for_llm(text, customer_name) if allow_llm else None
    answer = ask_gemini(masked) if masked is not None else None
    if answer is not None:
        extraction, input_tokens, output_tokens = answer
        result.update(
            intent=extraction.intent.value,
            day=result["day"] or extraction.day,
            slot=result["slot"] or extraction.slot,
            source="gemini",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            review=extraction.review,
        )
        # Gemini gives one intent, so "online pay kar dunga, kal shaam bhej do" may come back as a
        # reschedule. Keep the payment or discount ask: the day and slot stay in the result, so the
        # conversation agrees the re-attempt beside it.
        if result["intent"] == Intent.RESCHEDULE.value and (result["day"] or result["slot"]):
            asked = keyword_intent(text, result)
            if asked in (Intent.PAY_ONLINE.value, Intent.ASKS_DISCOUNT.value):
                result["intent"] = asked
        # A refund or discount word is plain to see, and the answer to it must always be that we cannot
        # promise one. Gemini sometimes calls such a message off topic, so the word list wins there.
        if result["intent"] in (Intent.OFF_TOPIC.value, Intent.UNCLEAR.value) and keyword_intent(text, result) == Intent.ASKS_DISCOUNT.value:
            result["intent"] = Intent.ASKS_DISCOUNT.value
        # Latin script could be English or Hinglish; Gemini tells those apart better than a word list.
        if extraction.language and result["language"] == "en":
            result["language"] = extraction.language
        return result

    result.update(intent=keyword_intent(text, result), source="keywords")
    if result["abusive"] and result["intent"] in (Intent.UNCLEAR.value, Intent.OFF_TOPIC.value) and (result["day"] or result["slot"]):
        # Rude, with no Gemini to read it, but it names a day or slot: try to book before ending the chat.
        result["intent"] = Intent.RESCHEDULE.value
    return result


CANCEL_WORDS = ("cancel", "return it", "रद्द", "कैंसल", "ரத்து")  # these end the order, whatever days they name


def understand_away(result: Understanding, away: parsing.Away, rest: str) -> Understanding:
    """A message that says when the customer is away. A day named in the rest of it is the day they want."""
    result.update(parsing.parse_address(rest), day=parsing.find_day(rest), slot=parsing.find_slot(rest))
    result["away"] = None if result["day"] else away
    asked = keyword_intent(rest, result) if rest else None
    if parsing.has_any(parsing.normalise(rest), HUMAN_PHRASES):
        result["intent"] = Intent.ASKS_HUMAN.value
    elif asked in (Intent.REFUSE.value, Intent.PAY_ONLINE.value, Intent.ASKS_DISCOUNT.value):
        result["intent"] = asked
    else:
        result["intent"] = Intent.RESCHEDULE.value
    return result


def asks_for_delivery(text: str, found: Understanding) -> bool:
    """Whether a message names a day or slot, gives an address, or asks to pay online."""
    address_given = found["line1"] or found["landmark"] or found["pincode"]
    return bool(found["day"] or found["slot"] or address_given or parsing.has_any(parsing.normalise(text), PAY_WORDS))


# ==========================================
# 3. LOCAL RULES
# ==========================================
REFUSE_PHRASES = (
    "don t want", "dont want", "do not want", "don t need", "do not need", "no longer", "not ordered",
    "never ordered", "didn t order", "did not order", "not my order", "cancel", "return it", "send it back",
    "take it back", "send back", "nahi chahiye", "nahin chahiye", "nhi chahiye", "nahi chaiye", "nhi chaiye",
    "order nahi kiya", "order hi nahi kiya", "wapas le jao", "wapas bhej", "wapas karo", "cancel karo",
    "नहीं चाहिए", "वापस ले", "वापस भेज", "ऑर्डर नहीं किया", "रद्द", "कैंसल",
    "வேண்டாம்", "திருப்பி அனுப்ப", "ஆர்டர் செய்யவில்லை", "ரத்து",
)


HUMAN_PHRASES = (
    "talk to a human", "talk to a person", "speak to a human", "speak to a person", "real person", "human agent",
    "talk to someone", "speak to someone", "customer care", "customer support", "talk to an agent", "speak to an agent",
    "agent se baat", "insaan se baat", "kisi se baat", "manager se baat", "किसी से बात", "इंसान से बात", "एजेंट से बात",
    "मैनेजर से बात", "மனிதரிடம் பேச", "ஏஜென்டிடம் பேச", "அதிகாரியிடம் பேச", "யாரிடமாவது பேச",
)


def local_intent(text: str, found: Understanding) -> str | None:
    """Step 3: what the message means from local parsing alone, or None if it is not clear.
    An address is always settled here, because address text never goes to the LLM."""
    normalised = parsing.normalise(text)
    if parsing.has_any(normalised, HUMAN_PHRASES) or parsing.asks_service_area(text):
        return Intent.ASKS_HUMAN.value
    # "Address sahi hai, I was out": the address stays, so what is left to agree is a new day.
    if parsing.says_address_is_right(text):
        return Intent.RESCHEDULE.value
    if parsing.mentions_address(text):
        return Intent.FIX_ADDRESS.value
    # "Ghar pe nahi tha, parso subah" names a day and a slot: a reschedule, not a refusal. Beside a
    # way to pay or a discount ask it is two things at once, so the next step reads the rest.
    if found["day"] and found["slot"] and not (parsing.has_any(normalised, REFUSE_PHRASES) or asks_more(text, normalised)):
        return Intent.RESCHEDULE.value
    # "Tomorrow" or "शाम" alone, as typed or from a chat button, answers our question.
    if parsing.is_bare_day_or_slot(text):
        return Intent.RESCHEDULE.value
    if parsing.is_bare_yes(text):
        return Intent.CONFIRM.value
    if parsing.is_bare_no(text):
        return Intent.DENY.value
    return None


# ==========================================
# 4. GEMINI
# ==========================================
def ask_gemini(masked_text: str) -> tuple[Extraction, int, int] | None:
    """Gemini's reading of a masked message, with its token counts. None if it is not configured,
    fails, times out or returns anything but valid JSON for our schema."""
    api_key = os.environ.get("GEMINI_API_KEY", "")
    model = os.environ.get("GEMINI_MODEL", "")
    if not api_key or not model:
        return None
    body = {
        "systemInstruction": {"parts": [{"text": PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": masked_text}]}],
        # Flash-Lite 3.x thinks at its lowest level, "minimal", by default, so no thinking setting is sent.
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": RESPONSE_SCHEMA,
            "temperature": 0,
            "maxOutputTokens": 512,
        },
    }
    try:
        # The key goes in a header, never in the URL, so it cannot end up in a log line.
        response = http_client().post(GEMINI_URL.format(model=model), json=body, headers={"x-goog-api-key": api_key})
    except httpx.TransportError as error:
        log.warning("Gemini unreachable (%s): using the keyword fallback", type(error).__name__)
        return None
    if response.status_code != 200:
        log.warning("Gemini answered %d: using the keyword fallback", response.status_code)
        return None
    try:
        data = response.json()
        parts = data["candidates"][0]["content"]["parts"]
        answer = "".join(part.get("text", "") for part in parts if not part.get("thought"))
        extraction = Extraction.model_validate_json(answer)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        log.warning("Gemini returned no valid JSON for our schema: using the keyword fallback")
        return None
    usage = data.get("usageMetadata", {})
    thinking = usage.get("thoughtsTokenCount", 0)  # billed as output
    return extraction, usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0) + thinking


# ==========================================
# 5. KEYWORD FALLBACK
# ==========================================
# Used when Gemini is not asked or fails. Not "free" alone: "I am free tomorrow" is a reschedule.
DISCOUNT_WORDS = (
    "discount", "refund", "cashback", "cash back", "free delivery", "for free", "coupon", "chhoot", "chhut",
    "muft", "छूट", "डिस्काउंट", "रिफंड", "रिफ़ंड", "मुफ्त", "தள்ளுபடி", "ரீஃபண்ட்", "டிஸ்கவுண்ட்", "இலவச",
)
PAY_WORDS = (
    "online", "upi", "gpay", "google pay", "phonepe", "phone pe", "paytm", "payment link", "pay link", "prepaid",
    "net banking", "netbanking", "card", "ऑनलाइन", "यूपीआई", "भुगतान", "ஆன்லைன", "யுபிஐ", "செலுத்த",
)
OFF_TOPIC_WORDS = (
    "cricket", "match", "score", "recommend", "weather", "movie", "film", "song", "news", "joke",
    "मैच", "क्रिकेट", "मौसम", "மேட்ச்", "கிரிக்கெட்", "வானிலை",
)
DELIVERY_WORDS = (
    "deliver", "delivery", "come", "send", "bring", "drop", "works", "fine", "ok", "okay", "available", "want it", "need it",
    "bhej", "bhejo", "bhejna", "aa jao", "aao", "aana", "aaiye", "aa jaiye", "de do", "dena", "theek",
    "chalega", "chahiye", "भेज", "भेजो", "भेजिए", "आ जाइए", "आइए", "आना", "दे दो", "ठीक",
    "வாருங்கள்", "வந்து", "அனுப்ப", "கொண்டு",
)
# Words about this delivery. A message with none of them, that asks something, is off topic.
DOMAIN_WORDS = (
    "order", "delivery", "deliver", "parcel", "package", "courier", "cash", "cod", "payment", "pay", "product",
    "item", "otp", "call", "missed", "phone band", "phone off", "busy", "travelling", "traveling",
    "out of town", "ghar", "ऑर्डर", "डिलीवरी", "पार्सल", "कूरियर", "नकद", "फ़ोन", "फोन",
    "ஆர்டர்", "டெலிவரி", "பார்சல்", "பணம்", "போன்",
)


def asks_more(text: str, normalised: str) -> bool:
    """Whether a message asks for a discount or another way to pay, besides anything else in it."""
    return parsing.has_any(normalised, DISCOUNT_WORDS + PAY_WORDS) or bool(re.search(r"\d+\s*%", text))


def keyword_intent(text: str, found: Understanding) -> str:
    """The intent from word lists alone, for when Gemini is not available."""
    normalised = parsing.normalise(text)
    tokens = normalised.split()
    if parsing.has_any(normalised, DISCOUNT_WORDS) or re.search(r"\d+\s*%", text):
        return Intent.ASKS_DISCOUNT.value
    # Before refusals: "I don't want to pay cash, can I pay online?" is a way to pay, not a refusal.
    if parsing.has_any(normalised, PAY_WORDS):
        return Intent.PAY_ONLINE.value
    if parsing.has_any(normalised, REFUSE_PHRASES):
        return Intent.REFUSE.value
    if parsing.has_any(normalised, OFF_TOPIC_WORDS):
        return Intent.OFF_TOPIC.value
    if (found["day"] or found["slot"]) and (parsing.has_any(normalised, DELIVERY_WORDS) or len(tokens) <= 3):
        return Intent.RESCHEDULE.value
    if tokens and tokens[0] in parsing.YES_WORDS:
        return Intent.CONFIRM.value
    if tokens and tokens[0] in parsing.NO_WORDS:
        return Intent.DENY.value
    if not parsing.has_any(normalised, DOMAIN_WORDS) and ("?" in text or len(tokens) >= 3):
        return Intent.OFF_TOPIC.value
    return Intent.UNCLEAR.value
