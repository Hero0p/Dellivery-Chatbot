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
# 5. DAYS THE CUSTOMER IS AWAY
# ==========================================
# "Out for the next 3 days", "not before Thursday", "kal ghar pe nahi hoon". Read here, not by Gemini:
# these messages often say "house" or "ghar", and text that may hold an address never leaves.
AWAY_PHRASES = (
    "will be out", "ll be out", "am out", "out of my house", "out of my home", "out of the house", "out of home", "out of town", "out of station",
    "out of city", "not at home", "not home", "not be home", "not be at home", "won t be", "wont be", "will not be", "not available", "unavailable",
    "be away", "am away", "away for", "travelling", "traveling", "busy", "is locked", "not in town", "not possible",
    "can t attend", "cannot attend", "can not attend", "can t receive", "cannot receive", "can not receive", "can t take", "cannot take",
    "can not take", "don t come", "dont come", "do not come",
    "nobody will be home", "no one will be home", "nobody is home", "no one is home", "nobody at home", "am not in",
    "nahi hoon", "nahi hu", "nahi hun", "nahi rahunga", "nahi rahungi", "nahi rahenge", "nahi honge", "nahi milunga", "nahi milungi",
    "bahar hoon", "bahar hu", "bahar hun", "bahar rahunga", "bahar rahungi", "bahar ja raha", "bahar ja rahi", "gaon ja raha", "gaon ja rahi", "koi nahi hoga", "koi nahi rahega", "band rahega", "band hai", "mat aana", "mat aao",
    "नहीं हूँ", "नहीं हूं", "नहीं रहूँगा", "नहीं रहूंगा", "नहीं रहूँगी", "नहीं रहूंगी", "नहीं रहेंगे", "नहीं मिलूँगा", "नहीं मिलूंगा",
    "बाहर हूँ", "बाहर हूं", "बाहर रहूँगा", "बाहर रहूंगा", "बाहर रहूँगी", "बाहर रहूंगी", "बंद है", "बंद रहेगा", "मत आना", "मत आइए",
    "வீட்டில் இல்லை", "வீட்டில் இருக்க மாட்ட", "ஊரில் இல்லை", "ஊரில் இருக்க மாட்ட", "வெளியூர", "வெளியே இருப்ப", "பூட்டி",
)
PAST_WORDS = ("was", "were", "had", "tha", "thi", "था", "थी", "थे", "phone", "फोन", "फ़ोन")  # "phone band hai" is not away either
NOT_WORDS = ("not", "cannot", "can t", "won t", "wont", "don t", "nahi", "nahin", "nhi", "mat", "नहीं", "नही", "मत", "இல்லை", "மாட்ட", "முடியாது")
COME_WORDS = (
    "come", "deliver", "send", "bring", "aana", "aao", "aa jao", "aaiye", "bhej", "bhejo", "bhejna", "भेज", "भेजो", "आना", "आइए", "आ जाइए",
    "வாருங்கள்", "வாங்க", "அனுப்ப",
)
NEXT_WEEK = ("next week", "this week", "agle hafte", "is hafte", "अगले हफ्ते", "अगले हफ़्ते", "अगले सप्ताह", "इस हफ्ते", "அடுத்த வார", "இந்த வார")
NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "couple of": 2, "three": 3, "few": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10,
    "ek": 1, "do": 2, "teen": 3, "kuch": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
    "एक": 1, "दो": 2, "तीन": 3, "कुछ": 3, "चार": 4, "पांच": 5, "पाँच": 5,
    "ஒரு": 1, "இரண்டு": 2, "ரெண்டு": 2, "மூன்று": 3, "மூணு": 3, "சில": 3, "நான்கு": 4, "நாலு": 4, "ஐந்து": 5,
}
UNIT = r"(?:(?P<days>days?|din|dino|दिन|दिनों|நாள்\S*|நாட்\S*)|(?P<weeks>weeks?|hafte|hafta|हफ्ते|हफ़्ते|வார\S*)|(?P<months>months?|mahine|mahina|महीने|மாத\S*))"
LENGTH = rf"(?P<count>\d{{1,2}}|{'|'.join(NUMBERS)}) ?{UNIT}"
FOR_LENGTH = re.compile(rf" {LENGTH} ")
AFTER_LENGTH = re.compile(rf" (?:after {LENGTH.replace('(?P<', '(?P<a_')}|{LENGTH} (?:ke )?(?:baad|के बाद|बाद|கழித்து|பிறகு)) ")
BEFORE_DAY = re.compile(r" (?:(?:before|till|until|til) (?:this |coming |next )?@(\w+)|@(\w+) (?:se pehle|se pahle|tak|से पहले|तक|வரை\S*|முன்\S*)) ")
AFTER_DAY = re.compile(r" (?:after (?:this |coming |next )?@(\w+)|@(\w+) (?:ke baad|baad|के बाद|பிறகு|பின்\S*)) ")
CLAUSES = re.compile(r"([.,;!?।\n]+|(?<=\s)(?:but|so|lekin|magar|लेकिन|मगर|ஆனால்)(?=\s))", re.IGNORECASE)

Away = tuple[str, str | int]  # ("days", 3), ("before", "thursday"), ("after", "thursday"), ("on", "tomorrow") or ("week", 0)


def find_away(text: str) -> tuple[Away, str] | None:
    """The days a customer says they cannot take a delivery, and the message without that part.
    None if it says no such thing: "I was not home, come tomorrow" is about the past."""
    pieces = CLAUSES.split(text)
    for position in range(0, len(pieces), 2):
        away = away_in_clause(pieces[position])
        if away:
            return away, "".join(pieces[:position] + pieces[position + 1:]).strip(" ,.;")
    return None


def away_in_clause(clause: str) -> Away | None:
    marked = mark_days(normalise(clause))
    away = has_any(marked, AWAY_PHRASES)
    negative = away or has_any(marked, NOT_WORDS)
    past = has_any(marked, PAST_WORDS)
    if past and not has_any(marked, ("cannot", "can t")):
        return None

    # "Not before Thursday" and "away till Thursday". "Come before Thursday" is a wish, not a limit.
    if (match := BEFORE_DAY.search(marked)) and negative and not has_any(marked, ("wait", "not after")):
        return "before", match[1] or match[2]
    if not negative:
        if match := AFTER_DAY.search(marked):
            return "after", match[1] or match[2]
        if match := AFTER_LENGTH.search(marked):
            return "days", length_in_days(match) - 1
    if (away or not negative) and "@" not in marked and has_any(marked, NEXT_WEEK):
        return "week", 0
    if not away:
        return None
    if match := FOR_LENGTH.search(marked):
        return "days", length_in_days(match)
    # "Not home tomorrow". With "come" beside it, or two days named, it is not clear which day is which.
    named = re.findall(r"@(\w+)", marked)
    for phrase in AWAY_PHRASES:
        marked = marked.replace(f" {phrase} ", " ")
    return ("on", named[0]) if len(named) == 1 and not has_any(marked, COME_WORDS) else None


def mark_days(normalised: str) -> str:
    """Every day word as @day, in any language, so one pattern reads them all."""
    for day, phrases in (*DAY_WORDS, *WEEKDAY_WORDS.items()):
        for phrase in phrases:
            ending = r"\S*" if is_tamil(phrase) else ""  # a Tamil phrase is a stem
            normalised = re.sub(rf" {re.escape(phrase)}{ending}(?= )", f" @{day}", normalised)
    return normalised


def length_in_days(match: re.Match[str]) -> int:
    parts = {name.removeprefix("a_"): value for name, value in match.groupdict().items() if value}
    count = int(parts["count"]) if parts["count"].isdigit() else NUMBERS[parts["count"]]
    return count * (7 if "weeks" in parts else 30 if "months" in parts else 1)


def is_away(away: Away, day: date, now: datetime) -> bool:
    """Whether this day falls in the time the customer is away."""
    kind, value = away
    today = now.astimezone(IST).date()
    if kind == "days":
        return day <= today + timedelta(days=int(value))
    if kind == "week":
        return day <= today + timedelta(days=6 - today.weekday())
    limit = resolve_day(str(value), now)
    return {"before": day < limit, "after": day <= limit, "on": day == limit}[kind]


# ==========================================
# 6. PHONE NUMBERS AND PINCODES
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
# 7. ADDRESSES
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


# A number that counts time: "3 days", "2 baje", "5 pm". It is never a house number. "Din Dayal" is a
# common street name, and "House 12 PM Nagar" is an address.
COUNTS_TIME = re.compile(
    r"(?<![\w-])\d{1,2}(?:[:.]\d\d)?\s*(?:days?|din(?!\s*dayal)|dino|weeks?|hafte|hafta|months?|mahine|hours?|hrs?|ghante|"
    r"minutes?|mins?|baje|o'?clock|दिन|दिनों|हफ्ते|हफ़्ते|महीने|घंटे|बजे|நாள்\S*|நாட்\S*|வார\S*|மாத\S*|மணி\S*)(?!\w)"
    r"|(?<!house )(?<!flat )(?<!plot )(?<!no )(?<![\w-])\d{1,2}(?:[:.]\d\d)?\s*(?:am|pm)\b",
    re.IGNORECASE,
)


def has_house_number(text: str) -> bool:
    """Whether a text has a number that may belong to an address."""
    return any(ch.isdigit() for ch in COUNTS_TIME.sub(" ", text))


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
        has_number = has_house_number(sentence)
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
    has_number = has_house_number(line1)
    if not has_number or not (has_any(normalise(line1), ADDRESS_WORDS) or landmark or pincode):
        line1 = ""
    return Address(line1=line1 or None, landmark=landmark or None, pincode=pincode)


def clean_line1(text: str) -> str | None:
    """A reply to "send your house number and street", taken as line1. It must hold a number."""
    line1 = LEAD_FILLER.sub("", " ".join(PHONE.sub(" ", text).split())).strip(" .,-।")
    return line1 if has_house_number(line1) else None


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


# "My area is not serviceable", "where do you deliver?". The TMS checks one pincode at a time and has
# no list of areas, so only a person can answer.
SERVICE_AREA_PHRASES = (
    "not serviceable", "not servicable", "not servicible", "unserviceable", "serviceable nahi", "servicable nahi", "servicible nahi",
    "where do you deliver", "where all do you deliver", "which areas", "which area do you", "which pincodes", "kaha kaha", "kahan kahan",
    "kis area mein deliver", "area mein delivery nahi", "delivery nahi karte", "deliver nahi karte",
    "कहाँ कहाँ", "कहां कहां", "सर्विसेबल नहीं", "डिलीवरी नहीं करते", "किन इलाकों",
    "எங்கெல்லாம்", "எங்கெங்கு", "எந்தெந்த பகுதி", "டெலிவரி செய்வதில்லை",
)


def asks_service_area(text: str) -> bool:
    """The customer asks where we deliver, or says we do not serve their area, and gives no other address."""
    return not any(parse_address(text).values()) and has_any(normalise(text), SERVICE_AREA_PHRASES)


def looks_like_address(text: str) -> bool:
    """Whether a message may hold an address. When unsure, say yes: such text is never sent to the LLM."""
    return mentions_address(text) or has_any(normalise(text), ADDRESS_WORDS)


# ==========================================
# 8. LANGUAGE, YES AND NO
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
