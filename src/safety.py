"""Masking, STOP, abuse and the promise guard. Every check here is local, and runs before the LLM."""

# ==========================================
# 1. SETUP
# ==========================================
import logging
import re

from src import parsing

# An email or a UPI id ("name@okaxis"): both lead to a person.
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w.-]+)?")
# Five or more digits, maybe split by single spaces or dashes: pincodes ("400 021"), landlines
# ("080-2345 6789"), order numbers. Anything a person could be traced by. \d also matches ९ and ௯.
LONG_NUMBER = re.compile(r"\d(?:[\s-]?\d){4,}")
# The token in a /chat/:token link opens that customer's chat, so it is a secret too.
CHAT_TOKEN = re.compile(r"/chat/[A-Za-z0-9_-]+")
# A customer giving their name. A name typed in Devanagari or Tamil cannot be matched against the
# Latin-script name from the TMS, so such text is never sent to the LLM.
NAME_INTRO = ("my name", "name is", "mera naam", "naam hai", "naam he", "मेरा नाम", "नाम है", "என் பெயர்", "பெயர்")


# ==========================================
# 2. STOP
# ==========================================
# Asking us to stop messaging. Not just "stop": "Stop wasting my time" is abuse, not an opt-out.
OPT_OUT_PHRASES = (
    "stop sending", "stop messaging", "stop texting", "stop calling", "stop contacting", "stop the messages",
    "stop these messages", "stop msg", "stop msgs", "stop message", "stop messages", "stop sms", "no more messages",
    "don t message", "dont message", "do not message", "don t text", "do not text", "don t contact", "do not contact",
    "unsubscribe", "opt out", "optout", "bhejna band", "message band", "messages band", "msg band", "message mat",
    "messages mat", "msg mat", "sms mat", "मैसेज मत", "मैसेज बंद", "मेसेज मत", "संदेश मत", "संदेश बंद", "भेजना बंद",
)
STOP_ALONE = ("stop", "stop please", "please stop", "pls stop", "stop pls", "stop all", "stop stop", "band karo", "बंद करो", "நிறுத்து", "நிறுத்துங்கள்")
# The English word "stop" in Hindi and Tamil letters, as people type it and as a voice call writes it down.
STOP_SPELLINGS = ("स्टॉप", "स्टाप", "स्टोप", "ஸ்டாப்", "ஸ்டொப்", "ஸ்டாப்பு")
TAMIL_MESSAGE_WORDS = ("மெசேஜ்", "செய்தி", "குறுஞ்செய்தி")
TAMIL_DONT = ("அனுப்பாத", "அனுப்ப வேண்டாம்", "நிறுத்த")


def is_opt_out(text: str) -> bool:
    """STOP is final, so this runs before anything else."""
    normalised = parsing.normalise(text)
    for spelling in STOP_SPELLINGS:
        normalised = normalised.replace(f" {spelling} ", " stop ")
    if normalised.strip() in STOP_ALONE or parsing.has_any(normalised, OPT_OUT_PHRASES):
        return True
    # "STOP" typed in capitals inside a longer message is a command, unless it is part of an insult.
    if re.search(r"\bSTOP\b", text) and not is_abusive(text):
        return True
    return parsing.has_any(normalised, TAMIL_MESSAGE_WORDS) and parsing.has_any(normalised, TAMIL_DONT)


# ==========================================
# 3. ABUSE
# ==========================================
INSULTS = (
    "idiot", "idiots", "stupid", "moron", "shut up", "go to hell", "bloody", "bastard", "bitch", "asshole", "fuck", "fucking", "fck",
    "shit", "wtf", "damn you", "pagal", "paagal", "bewakoof", "bevkoof", "bewkoof", "ullu", "kamina", "kameena",
    "kamine", "harami", "saala", "chutiya", "gadha", "gadhe", "पागल", "बेवकूफ", "बेवकूफ़", "कमीना", "कमीने",
    "हरामी", "गधा", "गधे", "उल्लू", "मूर्ख", "முட்டாள்", "மடையன்", "மடையர்", "லூசு", "நாயே",
)
ABUSIVE_PHRASES = (
    "wasting my time", "waste of time", "worst company", "worst service", "dimaag mat khao", "dimag mat khao",
    "sar mat khao", "bakwas band", "दिमाग मत खाओ", "परेशान मत करो", "தொல்லை செய்யாத", "தொல்லை பண்ணாத",
)
# Abusive only when aimed at us: "you people are useless", not "the product is useless".
MILD_INSULTS = ("useless", "worthless", "nonsense", "pathetic", "bekaar", "bekar", "bakwas", "bakwaas", "बेकार", "बकवास", "பயனற்ற", "உதவாக்கரை")
AIMED_AT_US = ("you", "u", "your", "you people", "tum", "tum log", "aap log", "tumhari", "tumhara", "तुम", "तुम लोग", "आप लोग", "तुम्हारी", "நீங்கள்", "நீ", "company", "service", "team")


def is_abusive(text: str) -> bool:
    normalised = parsing.normalise(text)
    if parsing.has_any(normalised, INSULTS) or parsing.has_any(normalised, ABUSIVE_PHRASES):
        return True
    return parsing.has_any(normalised, MILD_INSULTS) and parsing.has_any(normalised, AIMED_AT_US)


# ==========================================
# 4. MASKING
# ==========================================
def mask(text: str, customer_name: str | None = None) -> str:
    """Replace phone numbers, emails, long numbers and the customer's name with placeholders."""
    text = EMAIL.sub("<email>", text)
    text = parsing.PHONE.sub("<phone>", text)
    text = LONG_NUMBER.sub("<number>", text)
    parts = [part.strip(".") for part in (customer_name or "").split()]
    # Parts written together as one word ("ravikumar", "singhbedi") first, longest first, then each
    # part of at least 2 letters. Only letters count as joined: "ravi123" and "ravi_k" are masked too.
    joined = []
    for size in range(len(parts), 1, -1):
        for start in range(len(parts) - size + 1):
            joined.append("".join(parts[start : start + size]))
    for form in joined + parts:
        if len(form) >= 2:
            text = re.sub(rf"(?<![^\W\d_]){re.escape(form)}(?![^\W\d_])", "<name>", text, flags=re.IGNORECASE)
    return text


def mask_for_llm(text: str, customer_name: str | None = None) -> str | None:
    """The only text the LLM may see, or None when the message might hold an address or gives
    a name. Such text is handled locally and never sent, even masked."""
    if parsing.looks_like_address(text) or parsing.has_any(parsing.normalise(text), NAME_INTRO):
        return None
    return mask(CHAT_TOKEN.sub("/chat/<token>", text), customer_name)


def mask_for_logs(text: str) -> str:
    # The token first: a run of digits inside it would otherwise be masked alone, leaving the rest.
    return mask(CHAT_TOKEN.sub("/chat/<token>", text))


def mask_log_record(record: logging.LogRecord) -> bool:
    """A logging filter: no phone number, long number or chat token reaches the logs, even by
    mistake. Install it with handler.addFilter(mask_log_record). Message text itself is never logged."""
    if isinstance(record.args, tuple):
        # Mask text arguments in place and keep the tuple: uvicorn's access formatter unpacks it.
        record.args = tuple(mask_for_logs(arg) if isinstance(arg, str) else arg for arg in record.args)
    try:
        message = record.getMessage()
        masked = mask_for_logs(message)
    except (TypeError, ValueError):
        # A log call with the wrong arguments must not crash the request; log its parts instead.
        message, masked = "", mask_for_logs(f"{record.msg} {record.args}")
    if masked != message:
        # Something outside the text arguments needed masking, such as a phone number passed as an int.
        record.msg, record.args = masked, None
    # A traceback can quote values too: a Postgres error may show the row it rejected.
    if record.exc_info and not record.exc_text:
        record.exc_text = logging.Formatter().formatException(record.exc_info)
    if record.exc_text:
        record.exc_text = mask_for_logs(record.exc_text)
    return True


# ==========================================
# 5. PROMISE GUARD
# ==========================================
# Customers only see our templates, so every template is checked for these words in a test.
# A reply to a discount request must not use them at all, not even to say no.
PROMISE_WORDS = (
    "refund", "discount", "free", "cashback", "cash back", "money back", "coupon", "voucher", "waive", "waiver",
    "compensation", "compensate", "chhoot", "chhut", "paise wapas", "paisa wapas", "muft", "मुफ्त", "मुफ़्त",
    "फ्री", "छूट", "डिस्काउंट", "रिफंड", "रिफ़ंड", "कैशबैक", "पैसे वापस", "தள்ளுபடி", "இலவச", "ரீஃபண்ட்",
    "டிஸ்கவுண்ட்", "பணம் திரும்ப", "கேஷ்பேக்",
)


def contains_promise(text: str) -> bool:
    """Whether a reply mentions a refund, discount, free delivery or the like, in any of our languages."""
    return parsing.has_any(parsing.normalise(text), PROMISE_WORDS) or bool(re.search(r"\d+\s*%", text))
