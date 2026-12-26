"""Dates, slots, pincodes and addresses, all parsed here. None of this needs the LLM, and
addresses never reach it: legal said no addresses in third-party AI logs."""

# ==========================================
# 1. SETUP
# ==========================================
import re
from datetime import date, datetime, timedelta, timezone
from typing import TypedDict

# Asia/Kolkata is UTC+05:30 all year, with no daylight saving, so a fixed offset is exact.
IST = timezone(timedelta(hours=5, minutes=30), "IST")
MAX_DAYS_AHEAD = 3  # the TMS books today to today+3 (tms_notes.md Q7)
SLOTS = ("morning", "afternoon", "evening")
# A slot can be booked for today only before it starts. The TMS gives no slot times, and it
# accepts slots that have already passed (Q7), so these hours are ours. Assumed, not given.
SLOT_START_HOURS = {"morning": 9, "afternoon": 13, "evening": 17}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class Address(TypedDict):
    line1: str | None
    landmark: str | None
    pincode: str | None  # the digits as written: valid only if is_valid_pincode() says so


# ==========================================
# 2. WORDS
# ==========================================
def normalise(text: str) -> str:
    """Lower case, punctuation as spaces, and a space at each end, so " phrase " finds whole words.
    Devanagari and Tamil vowel signs are kept: Python does not count them as word characters."""
    text = text.lower().replace("।", " ").replace("॥", " ").replace("’", "'")
    cleaned = re.sub(r"[^\wऀ-ॣ०-ॿ஀-௿]+", " ", text)
    return f" {' '.join(cleaned.split())} "


def is_tamil(text: str) -> bool:
    return any("஀" <= ch <= "௿" for ch in text)


def has_any(normalised: str, phrases: tuple[str, ...]) -> bool:
    """Whether any phrase appears as whole words. A Tamil phrase only needs to start a word,
    because Tamil adds endings: காலை, காலையில். So Tamil phrases are written as stems."""
    for phrase in phrases:
        if is_tamil(phrase):
            if f" {phrase}" in normalised:
                return True
        elif f" {phrase} " in normalised:
            return True
    return False


def words(text: str) -> list[str]:
    return normalise(text).split()


# ==========================================
# 3. DAYS AND SLOTS
# ==========================================
# Checked in this order, so "day after tomorrow" is never read as "tomorrow", in any language.
DAY_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("day_after_tomorrow", ("day after tomorrow", "day after tmrw", "day after tmr", "parso", "parson", "parsoon", "parsun", "परसों", "परसो", "நாளை மறுநாள்", "நாளைமறுநாள்")),
    ("tomorrow", ("tomorrow", "tmrw", "tmr", "tommorow", "tomorow", "kal", "कल", "நாளை")),
    ("today", ("today", "aaj", "आज", "இன்று", "இன்னைக்கு")),
)
WEEKDAY_WORDS: dict[str, tuple[str, ...]] = {
    "monday": ("monday", "somvar", "somwar", "सोमवार", "திங்க"),
    "tuesday": ("tuesday", "mangalvar", "mangalwar", "मंगलवार", "செவ்வாய்"),
    "wednesday": ("wednesday", "budhvar", "budhwar", "बुधवार", "புதன்"),
    "thursday": ("thursday", "guruvar", "guruwar", "veervar", "गुरुवार", "वीरवार", "வியாழ"),
    "friday": ("friday", "shukravar", "shukrawar", "शुक्रवार", "வெள்ளி"),
    "saturday": ("saturday", "shanivar", "shaniwar", "शनिवार", "சனி"),
    "sunday": ("sunday", "ravivar", "raviwar", "itvaar", "itwar", "रविवार", "इतवार", "ஞாயிற", "ஞாயிறு"),
}
SLOT_WORDS: dict[str, tuple[str, ...]] = {
    "morning": ("morning", "subah", "subha", "सुबह", "காலை"),
    "afternoon": ("afternoon", "dopahar", "dopehar", "dupahar", "दोपहर", "மதிய"),
    "evening": ("evening", "shaam", "sham", "शाम", "மாலை"),
}


def find_day(text: str) -> str | None:
    """today, tomorrow, day_after_tomorrow or a weekday name, if the message names one."""
    normalised = normalise(text)
    for day, phrases in DAY_WORDS:
        if has_any(normalised, phrases):
            return day
    for day, phrases in WEEKDAY_WORDS.items():
        if has_any(normalised, phrases):
            return day
    return None


def find_slot(text: str) -> str | None:
    normalised = normalise(text)
    for slot, phrases in SLOT_WORDS.items():
        if has_any(normalised, phrases):
            return slot
    return None


def is_bare_day_or_slot(text: str) -> bool:
    """A message that only names a day or a slot, such as "Tomorrow", "kal shaam" or a chat button."""
    rest = normalise(text)
    phrases = [phrase for _, day in DAY_WORDS for phrase in day]
    phrases += [phrase for group in (*WEEKDAY_WORDS.values(), *SLOT_WORDS.values()) for phrase in group]
    for phrase in phrases:
        # A Tamil phrase is a stem, so it takes its ending with it: காலையில்.
        ending = r"\S*" if is_tamil(phrase) else ""
        rest = re.sub(rf" {re.escape(phrase)}{ending}(?= )", " ", rest)
    return rest != normalise(text) and all(token in FILLER_WORDS for token in rest.split())


# ==========================================
# 4. DATE RULES
# ==========================================
def resolve_day(day: str, now: datetime) -> date:
    """Turn a day word into a date in IST. A weekday means its next one after today."""
    today = now.astimezone(IST).date()
    offsets = {"today": 0, "tomorrow": 1, "day_after_tomorrow": 2}
    if day in offsets:
        return today + timedelta(days=offsets[day])
    days_ahead = (WEEKDAYS.index(day) - today.weekday()) % 7 or 7
    return today + timedelta(days=days_ahead)


def open_slots(day: date, now: datetime) -> list[str]:
    """The slots that can still be booked on this day. Today's slots close when they start."""
    local = now.astimezone(IST)
    if day != local.date():
        return list(SLOTS)
    return [slot for slot in SLOTS if local.hour < SLOT_START_HOURS[slot]]


def day_problem(day: date, now: datetime) -> str | None:
    """Why this day cannot be booked, or None: PAST, TOO_FAR, SUNDAY or NO_SLOT_LEFT."""
    today = now.astimezone(IST).date()
    if day < today:
        return "PAST"
    if day > today + timedelta(days=MAX_DAYS_AHEAD):
        return "TOO_FAR"
    if day.weekday() == 6:
        return "SUNDAY"
    if not open_slots(day, now):
        return "NO_SLOT_LEFT"
    return None


def slot_problem(day: date, slot: str, now: datetime) -> str | None:
    """Why this day and slot cannot be booked, or None. Adds BAD_SLOT and SLOT_PASSED."""
    if slot not in SLOTS:
        return "BAD_SLOT"
    problem = day_problem(day, now)
    if problem and problem != "NO_SLOT_LEFT":
        return problem
    if slot not in open_slots(day, now):
        return "SLOT_PASSED"
    return None


def bookable_days(now: datetime) -> list[date]:
    """Every day we may offer: today to today+3, no Sunday, and today only while a slot is open."""
    today = now.astimezone(IST).date()
    days = [today + timedelta(days=n) for n in range(MAX_DAYS_AHEAD + 1)]
    return [day for day in days if day_problem(day, now) is None]


# ==========================================
# 5. PHONE NUMBERS AND PINCODES
# ==========================================
# An Indian mobile number: optional +91 or 0, then 10 digits starting 6-9, maybe split by spaces or dashes.
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9](?:[\s-]?\d){9}(?!\d)")
# A pincode candidate: a group of 5 to 7 digits, or 3+3 digits with a space ("400 021").
PINCODE_GROUP = re.compile(r"(?<!\d)(?:\d{3} \d{3}|\d{5,7})(?!\d)")
PINCODE_LABEL = r"(?:pin\s*code|pincode|pin|postal\s*code|zip(?:\s*code)?|पिन\s*कोड|पिनकोड|पिन|பின்\s*கோடு|பின்கோடு)"


def find_pincode(text: str) -> str | None:
    """The last 5-7 digit group, phone numbers aside. Exactly 6 digits is valid; anything else is asked again."""
    groups = PINCODE_GROUP.findall(PHONE.sub(" ", text))
    return groups[-1].replace(" ", "") if groups else None


def is_valid_pincode(pincode: str | None) -> bool:
    return pincode is not None and len(pincode) == 6 and pincode.isdigit() and pincode[0] != "0"


# ==========================================
# 6. ADDRESSES
# ==========================================
LANDMARK_LABEL = r"(?:landmark|near|nr|opposite|opp)"
LANDMARK_FIRST = re.compile(rf"^{LANDMARK_LABEL}\b[\s:.-]*(?:is\s+|hai\s+)?(.+)$", re.IGNORECASE)
LANDMARK_LAST = re.compile(r"^(.+?)\s+(?:ke\s+paas|ke\s+pass|ke\s+pas|के\s+पास|அருகில்|அருகே|பக்கத்தில்)$", re.IGNORECASE)
# Words that start an address line but are not part of it, longest first.
LEAD_FILLER = re.compile(
    r"^(?:(?:the\s+|my\s+|new\s+|correct\s+|full\s+|right\s+)*address\s*(?:is|hai)?|it\s+is|it's|its|here\s+is|"
    r"(?:mera\s+|naya\s+|sahi\s+)?address|(?:नया\s+|सही\s+|मेरा\s+)?पता|முகவரி|is)\b[\s:,-]*",
    re.IGNORECASE,
)
COMPLAINT_WORDS = ("missing", "wrong", "incorrect", "galat", "गलत", "தவறு", "not correct", "sahi nahi", "nahi hai")
# Words common in addresses. Alone they do not make an address, but text with them is not sent to the LLM.
# Not "main": in Hinglish it means "I".
ADDRESS_WORDS = (
    "flat", "house", "h no", "door no", "plot", "block", "sector", "street", "road", "rd", "main road", "lane",
    "nagar", "colony", "apartment", "apartments", "apts", "society", "floor", "building", "tower", "towers",
    "phase", "extension", "layout", "cross", "stage", "park", "garden", "enclave", "vihar", "residency",
    "heights", "complex", "estate", "villa", "quarters", "chawl", "wadi", "peth", "bazaar", "market",
    "gali", "mohalla", "chowk", "marg", "village", "landmark",
    "गली", "मकान", "फ्लैट", "सेक्टर", "नगर", "कॉलोनी", "रोड", "தெரு", "நகர்", "வீடு", "சாலை",
)
# Ways of saying "my address". Not "pata" alone: "pata nahi" means "I don't know".
ADDRESS_MENTIONS = (
    "address", "pata galat", "naya pata", "sahi pata", "mera pata", "पता गलत", "पता बदल", "नया पता", "सही पता",
    "मेरा पता", "முகவரி", "location", "ghar ka number", "house no", "house number",
)


def parse_address(text: str) -> Address:
    """Split a message into line1, landmark and pincode. Parts it cannot find are None,
    so the conversation can ask for one part at a time."""
    text = PHONE.sub(" ", text)
    pincode = find_pincode(text)
    if pincode:
        # Remove the pincode, with its label if it has one ("pincode 400021", "पिनकोड 800012").
        spaced = pincode[:3] + " " + pincode[3:]
        for written in (pincode, spaced):
            text = re.sub(rf"(?:{PINCODE_LABEL}\s*[:-]?\s*)?(?<!\d){written}(?!\d)", " ", text, count=1, flags=re.IGNORECASE)

    landmark = None
    kept: list[str] = []
    # Sentences split on ":" too ("Address galat hai: Flat 12"), but "landmark: X" must stay together.
    text = re.sub(rf"\b({LANDMARK_LABEL})\s*:\s*", r"\1 ", text, flags=re.IGNORECASE)
    for sentence in re.split(r"[.।!?;:]+(?:\s+|$)", text):
        normalised = normalise(sentence)
        has_number = any(ch.isdigit() for ch in sentence)
        # "The address is wrong", "पता गलत है": a complaint, not part of the address.
        if not has_number and has_any(normalised, COMPLAINT_WORDS):
            continue
        # "Please come tomorrow evening" beside an address: no number and no address word, so not line1.
        part_of_line1 = has_number or has_any(normalised, ADDRESS_WORDS)
        for part in sentence.split(","):
            part = " ".join(part.split()).strip(" -")
            if not part:
                continue
            match = LANDMARK_FIRST.match(part) or LANDMARK_LAST.match(part)
            if match and landmark is None:
                landmark = match.group(1).strip()
                continue
            part = LEAD_FILLER.sub("", part).strip()
            if part and part_of_line1:
                kept.append(part)

    line1 = ", ".join(kept)
    # An address line has a house, flat or plot number, and either an address word or a landmark
    # or pincode beside it. A number alone is not enough: "Give me 15% discount" is no address.
    has_number = any(ch.isdigit() for ch in line1)
    if not has_number or not (has_any(normalise(line1), ADDRESS_WORDS) or landmark or pincode):
        line1 = ""
    return Address(line1=line1 or None, landmark=landmark or None, pincode=pincode)


def clean_line1(text: str) -> str | None:
    """A reply to "send your house number and street", taken as line1. It must hold a number."""
    line1 = LEAD_FILLER.sub("", " ".join(PHONE.sub(" ", text).split())).strip(" .,-।")
    return line1 if any(ch.isdigit() for ch in line1) else None


def clean_landmark(text: str) -> str | None:
    """A reply to "send a landmark", without "near" or "ke paas" around it."""
    part = " ".join(PHONE.sub(" ", text).split()).strip(" .,-।")
    match = LANDMARK_FIRST.match(part) or LANDMARK_LAST.match(part)
    return (match.group(1) if match else part).strip(" .,-") or None


NO_LANDMARK = ("no landmark", "none", "nothing", "koi nahi", "koi landmark nahi", "कोई नहीं", "कोई लैंडमार्क नहीं", "எதுவும் இல்லை", "அடையாளம் இல்லை")


def says_no_landmark(text: str) -> bool:
    return is_bare_no(text) or has_any(normalise(text), NO_LANDMARK)


def mentions_address(text: str) -> bool:
    """Gives address details, or says the address is wrong."""
    found = parse_address(text)
    return bool(found["line1"] or found["landmark"] or found["pincode"]) or has_any(normalise(text), ADDRESS_MENTIONS)


# "The address is right": the courier's reason was wrong. Whole phrases only, so "address sahi nahi
# hai" never matches. Tamil adds its "not" as an ending, so only a form with no negative is listed.
ADDRESS_IS_RIGHT = (
    "address is correct", "address is right", "address is fine", "address is ok", "address is okay",
    "address sahi hai", "address sahi he", "address theek hai", "address thik hai", "sahi address hai",
    "पता सही है", "पता ठीक है", "சரியான முகவரி தான்", "முகவரி சரிதான்",
)


def says_address_is_right(text: str) -> bool:
    """The customer says the address we have is right, and gives no address."""
    found = parse_address(text)
    return not any(found.values()) and has_any(normalise(text), ADDRESS_IS_RIGHT)


def looks_like_address(text: str) -> bool:
    """Whether a message may hold an address. When unsure, say yes: such text is never sent to the LLM."""
    return mentions_address(text) or has_any(normalise(text), ADDRESS_WORDS)


# ==========================================
# 7. LANGUAGE, YES AND NO
# ==========================================
HINGLISH_WORDS = frozenset(
    "hai hain nahi nahin nhi haan kal parso aaj chahiye chaiye karo karna karta karti mein tha thi kya kyun kyu "
    "bhej bhejo bhejna jao ji bhaiya theek thik sahi galat ghar paas subah shaam dopahar wapas mat band pehle "
    "phir lunga loonga accha acha batao kaun toh tum bekaar bekar pagal dimaag khao baar hoon sakta sakti raha "
    "rahi diya kiya maine mera meri aap abhi paisa paise yaar chalega bilkul hua gaya aa jaiye dena kar".split()
)
YES_WORDS = ("yes", "yeah", "yep", "yup", "ya", "ok", "okay", "sure", "correct", "right", "confirm", "confirmed", "haan", "han", "haa", "ha", "theek", "thik", "sahi", "bilkul", "हाँ", "हां", "हा", "जी", "ठीक", "सही", "बिल्कुल", "ஆம்", "ஆமா", "சரி", "ஓகே")
NO_WORDS = ("no", "nope", "nah", "not", "nahi", "nahin", "nhi", "na", "galat", "wrong", "नहीं", "नही", "ना", "गलत", "இல்லை", "தவறு")
FILLER_WORDS = ("is", "it", "its", "that", "this", "please", "pls", "hai", "he", "ho", "ji", "है", "हैं", "all", "fine", "good", "thanks", "thank", "you", "sir", "madam", "bhai", "bhaiya", "to", "toh", "that's", "thats", "s", "ஐயா")


def detect_language(text: str) -> str:
    """en, hinglish, hi or ta, from the script and a few common Hinglish words. Only a guess:
    the conversation follows the language the customer keeps writing in."""
    if is_tamil(text):
        return "ta"
    if any("ऀ" <= ch <= "ॿ" for ch in text):
        return "hi"
    return "hinglish" if HINGLISH_WORDS.intersection(words(text)) else "en"


def is_bare_answer(text: str, answer_words: tuple[str, ...]) -> bool:
    """A message made only of yes words (or no words) and filler, such as "Yes, correct"."""
    tokens = words(text)
    allowed = set(answer_words) | set(FILLER_WORDS)
    return bool(tokens) and all(t in allowed for t in tokens) and any(t in answer_words for t in tokens)


def is_bare_yes(text: str) -> bool:
    return is_bare_answer(text, YES_WORDS)


def is_bare_no(text: str) -> bool:
    return is_bare_answer(text, NO_WORDS)
