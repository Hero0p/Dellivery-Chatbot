"""The conversation: handle_message() and the state machine.

States: OPENED, COLLECTING, CONFIRMING, WRITING, DONE. Exits: OPTED_OUT, CLOSED, HUMAN.
The LLM only helped read the message (extract.py). Everything here is code: what to ask, when to
write to the TMS, and which template to reply with (replies.py). The draft is the list of outcomes
agreed so far, such as a new address and a slot. It is shown in one summary and written only after
a clear yes to that summary. Each brand's tone, languages and allowed actions come from brand_config
(brand_settings()): the bot writes only in the brand's languages and books only what it allows.

The background job (jobs.py) calls start_proactive(), remind() and resume_writing(). The ops console
calls take_over(), desk_message(), desk_booking() and hand_back(). They all take the same lock as a
customer message, so the job, the desk and the chat never work on one conversation at once. The
customer's chat screen shows chat_view() and sends each message, typed or tapped, to handle_message().
"""

# ==========================================
# 1. SETUP
# ==========================================
import copy
import logging
import os
import secrets
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, TypedDict

from src import db, extract, parsing, replies, safety, tms_client, voice

log = logging.getLogger(__name__)

EXITS = ("OPTED_OUT", "CLOSED", "HUMAN")
MAX_FAILED_ANSWERS = 2  # answers in a row the bot cannot use before the desk takes the chat
# Written in this order. The re-attempt goes last because it closes the NDR.
WRITE_ORDER = ("address", "prepaid", "reattempt", "rto")
DESK_ACTIONS = ("reattempt", "address", "prepaid", "rto")  # as the console offers them: the usual one first
ADDRESS_ASKS = ("address", "line1", "landmark", "pincode")
# The first message for each NDR reason, and what it asks for.
OPENINGS = {
    "CUSTOMER_NOT_REACHABLE": ("open_not_reachable", "day_slot"),
    "FUTURE_DELIVERY_REQUESTED": ("open_later", "day_slot"),
    "ADDRESS_ISSUE": ("open_address", "address"),
    "COD_NOT_READY": ("open_cod", "choice_cod"),
    "CUSTOMER_REFUSED": ("open_refused", "choice_refused"),
}
# Questions that can be asked again while nothing is agreed yet.
OPEN_QUESTIONS = ("day_slot", "address", "choice_cod", "choice_refused")
# With no language hint we open in English and the city's likely language. Our guess, not client data.
CITY_LANGUAGE = {
    "Chennai": "ta", "Coimbatore": "ta", "Madurai": "ta", "Delhi": "hi", "Lucknow": "hi", "Patna": "hi",
    "Jaipur": "hi", "Mumbai": "hinglish", "Pune": "hinglish", "Hyderabad": "hinglish",
}
CASH_WORDS = ("cash", "nakad", "naqad", "नकद", "कैश", "பணம்", "கேஷ்")
# Saying they will pay cash after all, which takes back an online payment not yet written.
PAY_CASH = (
    "pay cash", "pay in cash", "pay by cash", "pay with cash", "keep the cash", "cash ready", "cash dunga",
    "cash de dunga", "cash rakhunga", "cash ready rakhunga", "nakad dunga", "नकद दूंगा", "नकद दूँगा", "नकद तैयार",
    "कैश दूंगा", "कैश तैयार", "பணம் தயார்", "பணமாக தருகிறேன்", "கேஷ் தருகிறேன்",
)
DAY_PROBLEMS = {"PAST": "day_past", "TOO_FAR": "day_too_far", "SUNDAY": "day_sunday", "NO_SLOT_LEFT": "no_slot_left"}
RTO_REASON = "Customer declined the delivery in chat"
DESK_RTO_REASON = "Marked for return by the NDR desk"
DEMO_CUSTOMER = "Test Customer"
# What a customer may ask for to open a chat closed after abuse again.
REOPEN_INTENTS = ("reschedule", "fix_address", "pay_online")
# Questions the customer can answer with a yes or a no button.
YES_NO_ASKS = ("confirm", "choice_cod", "choice_refused")
CHAT_LABELS = ("chat_placeholder", "chat_send", "chat_not_sent", "chat_team", "call_start", "call_end", "call_note", "call_failed")  # the chat screen's own words

# A call is offered while the bot has the chat and a change is still possible.
VOICE_STATES = ("OPENED", "COLLECTING", "CONFIRMING", "DONE")
VOICE_INTENTS = {
    "offer_delivery": "reschedule", "offer_prepaid": "pay_online", "offer_return": "refuse", "confirm": "confirm",
    "stop_messages": "opt_out", "ask_for_person": "asks_human",
}

# One lock per conversation, so two messages for one chat are handled one after the other: a second
# "yes" sees the booking the first one made. The lock is in memory because the app runs one process
# (Dockerfile, railway.json); a Postgres lock would hold a pooled connection through every TMS call.
# If two processes ever overlapped, the saved idempotency keys would still stop a double booking.
LOCKS: dict[int, threading.Lock] = {}
LOCKS_GUARD = threading.Lock()


class Brand(TypedDict):
    """A brand's settings, from brand_config (scripts/brands.sql)."""
    tone: str                   # friendly or formal: replies.TONES
    languages: list[str]        # the languages the bot may write in for this brand
    allowed_actions: list[str]  # what the bot may book by itself. The desk may book anything.


class EvalStart(TypedDict):
    conversation_id: int | None
    messages: list[str]
    error: str | None  # NDR_NOT_FOUND, TMS_UNAVAILABLE, or for a demo NO_SHIPMENT


class DeskAnswer(TypedDict):
    refused: str | None     # why a request from the NDR desk was refused, or None
    status: str | None      # a booking's TMS status: CONFIRMED, PENDING or REJECTED
    error_code: str | None  # the TMS's reason for a REJECTED booking


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def conversation_lock(conversation_id: int) -> threading.Lock:
    with LOCKS_GUARD:
        return LOCKS.setdefault(conversation_id, threading.Lock())


# ==========================================
# 2. START A CONVERSATION
# ==========================================
def start_for_eval(awb: str, tms_api_key: str, now: datetime | None = None) -> EvalStart:
    """For POST /api/eval/conversations: fetch this one NDR with the caller's key, store it, and
    send the opening. The key is stored encrypted and is never returned or logged."""
    tenant_id = db.save_tenant(tms_api_key)
    try:
        # One NDR by AWB, never the whole feed: paging would burn the caller's rate limit.
        ndr = tms_client.get_ndr(tms_api_key, awb)
    except RuntimeError as error:
        log.warning("Eval start: could not read the NDR from the TMS: %s", error)
        return EvalStart(conversation_id=None, messages=[], error="TMS_UNAVAILABLE")
    if ndr is None:
        return EvalStart(conversation_id=None, messages=[], error="NDR_NOT_FOUND")
    db.save_shipments(tenant_id, [ndr])
    conversation_id = db.start_conversation(db.shipment_id_for(tenant_id, ndr["ndr_id"]))
    return EvalStart(conversation_id=conversation_id, messages=open_conversation(conversation_id, now), error=None)


def start_demo(reason: str, language: str, brand: str | None = None, now: datetime | None = None) -> EvalStart:
    """For the console's demo button: a new sandbox NDR, opened like an eval conversation, so a
    person can play the customer at /chat/:token. Each demo gets a fresh sandbox tenant, because
    every sandbox NDR has the same phone number (tms_notes.md) and opt-outs go by phone: on a shared
    key, one STOP would silence every later demo.
    The sandbox gives every NDR it creates the same brand, so a demo of a brand with its own settings
    opens an NDR from our own key's feed instead, one the background job has saved and nobody has
    opened. Those have different phone numbers, so they share the key safely."""
    if brand:
        api_key = os.environ.get("TMS_API_KEY", "")
        awb = db.unopened_shipment(db.save_tenant(api_key), brand, reason, language) if api_key else None
        if awb is None:
            return EvalStart(conversation_id=None, messages=[], error="NO_SHIPMENT")
        return start_for_eval(awb, api_key, now)
    try:
        api_key = tms_client.create_sandbox_tenant(f"ndr-demo-{secrets.token_hex(4)}")
        ndr = tms_client.create_sandbox_ndr(api_key, reason, language, DEMO_CUSTOMER)
    except RuntimeError as error:
        log.warning("Demo: could not create a sandbox NDR: %s", error)
        return EvalStart(conversation_id=None, messages=[], error="TMS_UNAVAILABLE")
    return start_for_eval(ndr["awb"], api_key, now)


def start_proactive(shipment_id: int, now: datetime | None = None) -> list[str]:
    """For the background job: the conversation for a new NDR, and its opening. We write first,
    so reminders and quiet hours apply to it, unlike an eval conversation."""
    return open_conversation(db.start_conversation(shipment_id, proactive=True), now)


def open_conversation(conversation_id: int, now: datetime | None = None) -> list[str]:
    """Send the opening message once. Asked again, it returns the same opening and sends nothing."""
    now = now or utc_now()
    with conversation_lock(conversation_id):
        sent = db.get_messages(conversation_id)
        if sent:
            opening = []
            for message in sent:
                if message["sender"] != "bot":
                    break
                opening.append(message["text"])
            return opening
        convo = db.get_conversation(conversation_id)
        if db.is_opted_out(convo["tenant_id"], convo["phone"]):
            # This customer said STOP before, maybe about another order. We send nothing.
            convo["state"] = "OPTED_OUT"
            db.save_conversation(convo)
            return []
        messages = opening_messages(convo, now)
        for text in messages:
            db.save_message(conversation_id, "bot", text)
        db.save_conversation(convo)
        schedule_reminder(convo, now)
        return messages


def opening_messages(convo: dict[str, Any], now: datetime) -> list[str]:
    """The first question for this NDR's reason. The courier's reason and the language field are only
    hints: the customer's replies decide what happens and which language we use."""
    key, asking = opening(convo)
    languages = opening_languages(convo)
    convo["asking"] = asking
    convo["language"] = languages[0] if convo["language_hint"] in replies.LANGUAGES else None
    name = customer_name(convo)
    amount = convo["raw"].get("cod_amount", "")
    tone = brand_settings(convo)["tone"]
    return [
        replies.render(
            key,
            lang,
            tone,
            greeting=replies.greeting(name, lang, tone),
            brand=convo["brand"],
            amount=f"{amount:g}" if isinstance(amount, (int, float)) else str(amount),
            days=replies.format_days(parsing.bookable_days(now), now, lang),
        )
        for lang in languages
    ]


def opening(convo: dict[str, Any]) -> tuple[str, str]:
    """The first message's template and what it asks for. A brand that takes only cash is never
    offered online payment, so its customers are asked for a day to come with the cash."""
    key, asking = OPENINGS.get(convo["reason"], OPENINGS["CUSTOMER_NOT_REACHABLE"])
    if key == "open_cod" and "prepaid" not in brand_settings(convo)["allowed_actions"]:
        return "open_cod_cash", "day_slot"
    return key, asking


# ==========================================
# 3. ONE CUSTOMER MESSAGE
# ==========================================
def handle_message(conversation_id: int, text: str, now: datetime | None = None) -> list[str]:
    """Everything the bot does with one customer message. Returns the replies, already saved.
    The chat screen and the eval endpoint both call this, so they always behave the same."""
    now = now or utc_now()
    # 1. Lock the conversation and save the message.
    with conversation_lock(conversation_id):
        convo = db.get_conversation(conversation_id)
        if convo is None:
            raise RuntimeError(f"No conversation {conversation_id}.")
        db.save_message(conversation_id, "customer", text)
        # 2. Opted out or with a person: the bot stays silent. A STOP is still acted on, because
        # STOP is final in every state. A chat closed after abuse is read on: see respond().
        if convo["state"] == "OPTED_OUT":
            return []
        if db.is_opted_out(convo["tenant_id"], convo["phone"]):
            convo["state"] = "OPTED_OUT"
            return send_reply(convo, [], now)
        if convo["state"] in EXITS and safety.is_opt_out(text):
            return send_reply(convo, opt_out(convo, convo["language"] or parsing.detect_language(text)), now)
        if convo["state"] == "HUMAN":
            return []
        # 3 to 7: understand, move the state machine, write to the TMS on a confirmed yes.
        parts = respond(convo, text, now)
        # 8. Save and return the reply.
        return send_reply(convo, parts, now)


def send_reply(convo: dict[str, Any], parts: list[str], now: datetime) -> list[str]:
    """Save the conversation and the bot's reply, as one message, and start the wait for an answer."""
    db.save_conversation(convo)
    schedule_reminder(convo, now)
    reply = "\n".join(parts)
    if not reply:
        return []
    db.save_message(convo["id"], "bot", reply)
    return [reply]


def respond(convo: dict[str, Any], text: str, now: datetime, found: extract.Understanding | None = None) -> list[str]:
    """What the bot does with one message. A voice call passes found: what its function call asks for."""
    if found is None:
        # An answer to an address question never goes to the LLM, even masked.
        found = extract.understand(text, customer_name(convo), allow_llm=convo["asking"] not in ADDRESS_ASKS)
        record_llm_call(convo, found)
    lang = convo["language"] = brand_language(convo, reply_language(convo["language"], found, text))
    intent = found["intent"]

    if convo["state"] == "CLOSED":
        # Closed after abuse. A customer who comes back to ask for a delivery gets the bot again, and
        # the desk is asked to read the chat. Anything else stays unanswered.
        if intent not in REOPEN_INTENTS:
            return []
        convo["state"] = "COLLECTING"
        db.flag_for_review(convo["id"], "REOPENED")

    # STOP first, then abuse, then a request for a person. extract.understand checked them in that order.
    if intent == "opt_out":
        return opt_out(convo, lang)
    if intent == "abuse":
        convo["state"], convo["asking"] = "CLOSED", None
        return [say("abuse_close", lang, ops_contact=ops_contact())]
    if intent == "asks_human":
        # The customer asked for a person, or Gemini read a problem only a person can sort out.
        convo["state"], convo["asking"] = "HUMAN", None
        return [say("handover", lang, tone=brand_settings(convo)["tone"])]
    if found["abusive"] or found["review"]:
        # Rude but asking for the parcel, so the bot carries on; or Gemini was not sure. Kept rare.
        db.flag_for_review(convo["id"], "RUDE" if found["abusive"] else "UNSURE")

    if convo["state"] == "WRITING":
        # A write is still pending from before: finish it before anything new is agreed.
        return write_draft(convo, lang, now, retry=True)
    if found["away"] and not days_left(found["away"], now) and not db.rto_confirmed(convo["shipment_id"]):
        # Away for every day we can book: asking again cannot help, so nothing is booked.
        convo["draft"] = [outcome for outcome in convo["draft"] if outcome["action"] != "reattempt"]
        return hand_over(convo, "NO_DAY_WORKS", lang)
    if convo["state"] == "DONE":
        return after_done(convo, found, text, lang, now)
    # A clear yes to the summary we just showed. "Yes, but evening" is a change, not a yes.
    if convo["state"] == "CONFIRMING" and intent == "confirm" and not gives_details(found):
        convo["failed_answers"] = 0
        return write_draft(convo, lang, now)
    return collect(convo, found, text, lang, now)


# ==========================================
# 4. EXITS
# ==========================================
def opt_out(convo: dict[str, Any], lang: str) -> list[str]:
    """STOP is final: record it, call the opt-out endpoint, confirm once, then send nothing more."""
    # Saved before the TMS call, so nothing more is sent even if that call fails.
    db.save_opt_out(convo["tenant_id"], convo["phone"])
    convo["state"], convo["asking"] = "OPTED_OUT", None
    db.save_conversation(convo)
    result = tms_client.opt_out(convo["id"])
    if result["status"] != "CONFIRMED":
        # A PENDING opt-out is retried with its saved key by the background job.
        log.warning("Conversation %s: TMS opt-out is %s (%s)", convo["id"], result["status"], result["error_code"])
    return [say("opt_out_done", lang)]


def hand_over(convo: dict[str, Any], reason: str, lang: str) -> list[str]:
    """The bot cannot take this further, so the desk gets the chat. The console shows the reason."""
    db.save_timeline_event(convo["shipment_id"], "HANDED_OVER", {"reason": reason})
    convo["state"], convo["asking"], convo["failed_answers"] = "HUMAN", None, 0
    return [say("handover", lang, tone=brand_settings(convo)["tone"])]


# ==========================================
# 5. THE DRAFT: WHAT THE CUSTOMER WANTS
# ==========================================
def collect(convo: dict[str, Any], found: extract.Understanding, text: str, lang: str, now: datetime) -> list[str]:
    """Add what this message says to the draft, then ask for what is missing or show the summary."""
    parts: list[str] = []
    intent = found["intent"]
    asked, draft_before = convo["asking"], copy.deepcopy(convo["draft"])
    if intent == "asks_discount":
        # No promise, and no promise words either, even when the message also names a day.
        parts.append(say("no_promise", lang))
    if not update_draft(convo, found, text, now):
        if intent in ("confirm", "deny"):
            early = answer_yes_no(convo, intent == "confirm", lang)
            if early is not None:
                convo["failed_answers"] = 0
                return early
        elif convo["asking"] == "choice_cod" and parsing.has_any(parsing.normalise(text), CASH_WORDS):
            # "I'll keep the cash ready": a new day with cash.
            ensure(convo["draft"], "reattempt")
        elif intent == "asks_discount":
            # Offer what we can do instead: deliver it again, or return it.
            if not convo["draft"]:
                convo["asking"] = "choice_refused"
        elif intent == "off_topic":
            parts.append(say("off_topic", lang, brand=convo["brand"]))
        else:
            parts.append(say("unclear", lang))
    problems = validate(convo, lang, now)
    parts += problems
    parts.append(next_step(convo, lang, now))
    if convo["state"] == "HUMAN":
        return parts  # the brand does not allow this action

    same_question = convo["draft"] == draft_before and asked in (convo["asking"], "change")
    if problems == [say("tms_busy", lang)] or (intent == "asks_discount" and not problems):
        return parts  # the TMS failed, or we said no to a discount: not an answer that failed
    if problems or (same_question and not gives_details(found)):
        convo["failed_answers"] += 1
        if convo["failed_answers"] >= MAX_FAILED_ANSWERS:
            return hand_over(convo, "STUCK", lang)
    else:
        convo["failed_answers"] = 0
    return parts


def update_draft(convo: dict[str, Any], found: extract.Understanding, text: str, now: datetime) -> bool:
    """Put the details in this message into the draft. Returns whether the message gave any."""
    draft, intent, asking = convo["draft"], found["intent"], convo["asking"]
    if intent == "refuse":
        # Confirm once, then mark RTO. Nothing else is written for a parcel the customer refuses.
        convo["draft"] = [new_outcome("rto")]
        return True

    gave = False
    if intent == "pay_online":
        ensure(draft, "prepaid")
        gave = True
    elif parsing.has_any(parsing.normalise(text), PAY_CASH) and any(outcome["action"] == "prepaid" for outcome in draft):
        # "No, I will pay cash": back to cash on delivery before anything is written, so a new day.
        convo["draft"] = draft = [outcome for outcome in draft if outcome["action"] != "prepaid"]
        ensure(draft, "reattempt")
        gave = True

    address = {part: found[part] for part in ("line1", "landmark", "pincode") if found[part]}
    plain_answer = intent in ("unclear", "off_topic", "deny", "fix_address") and not found["day"] and not found["slot"]
    if asking in ("address", "line1", "landmark") and not address and plain_answer:
        # A plain answer to the part we asked for, like "B-204, Lake View" or "Hanuman mandir".
        # After "send your full address", a reply with a number and no question is its first line.
        wants_line1 = asking == "line1" or ("?" not in text and any(ch.isdigit() for ch in text))
        if asking in ("address", "line1") and wants_line1 and intent != "deny" and (line1 := parsing.clean_line1(text)):
            address["line1"] = line1
        elif asking == "landmark" and "?" not in text:
            address["landmark"] = "" if parsing.says_no_landmark(text) else parsing.clean_landmark(text)
    if address or intent == "fix_address":
        outcome = ensure(draft, "address")
        for part, value in address.items():
            if part == "pincode" and value != outcome["pincode"]:
                outcome.pop("pincode_ok", None)
            if value is not None:
                outcome[part] = value
        gave = True

    # "Who won the match today?" names a day but asks for no delivery.
    if (found["day"] or found["slot"]) and intent != "off_topic":
        outcome = ensure(draft, "reattempt")
        if found["day"]:
            outcome["date"] = parsing.resolve_day(found["day"], now).isoformat()
        if found["slot"]:
            outcome["slot"] = found["slot"]
        gave = True
    elif intent == "reschedule":
        ensure(draft, "reattempt")
        gave = True

    if found["away"]:
        # Remember the days that do not work, so they are not offered, and drop one already chosen.
        outcome = ensure(draft, "reattempt")
        free = [day.isoformat() for day in days_left(found["away"], now)]
        outcome["not_days"] = [day.isoformat() for day in parsing.bookable_days(now) if day.isoformat() not in free]
        if outcome["date"] in outcome["not_days"]:
            outcome["date"] = None
        gave = True

    if gave:
        # Wanting a delivery replaces an earlier "send it back".
        convo["draft"] = [outcome for outcome in draft if outcome["action"] != "rto"]
    return gave


def answer_yes_no(convo: dict[str, Any], yes: bool, lang: str) -> list[str] | None:
    """A bare yes or no. It confirms only the summary we just showed. Before that it answers our
    question, or is ignored. Returns a reply when one is needed at once."""
    asking = convo["asking"]
    if convo["state"] == "CONFIRMING" and not yes:
        if [outcome["action"] for outcome in convo["draft"]] == ["rto"]:
            # "No, don't return it": they still want the parcel.
            convo["draft"], convo["state"], convo["asking"] = [], "COLLECTING", "choice_refused"
            return [say("ask_choice_refused", lang)]
        convo["state"], convo["asking"] = "COLLECTING", "change"
        return [say("ask_change", lang)]
    if asking == "choice_cod":
        ensure(convo["draft"], "prepaid" if yes else "reattempt")
    elif asking == "choice_refused":
        if yes:
            ensure(convo["draft"], "reattempt")
        else:
            convo["draft"] = [new_outcome("rto")]
    elif asking == "day_slot" and not yes:
        convo["state"], convo["asking"] = "COLLECTING", "choice_refused"
        return [say("ask_choice_refused", lang)]
    return None


def after_done(convo: dict[str, Any], found: extract.Understanding, text: str, lang: str, now: datetime) -> list[str]:
    """After the final outcome is in the TMS. Thanks or a repeated yes get a short reply and no write.
    A real change of mind starts a new decision, with new keys."""
    thanks = say("done_ack", lang, tone=brand_settings(convo)["tone"])
    if db.rto_confirmed(convo["shipment_id"]):
        # A confirmed RTO is final, even though the TMS would accept more writes (tms_notes.md Q8).
        if gives_details(found) or found["intent"] in ("reschedule", "fix_address", "pay_online"):
            return [say("rto_final", lang, ops_contact=ops_contact())]
        return [thanks]
    if update_draft(convo, found, text, now):
        if same_as_booked(convo):
            # "Kal shaam theek hai, thanks" after booking kal shaam: nothing has changed.
            convo["draft"] = []
            return [thanks]
        # The TMS replaces the old booking with the new one (tms_notes.md Q3).
        return validate(convo, lang, now) + [next_step(convo, lang, now)]
    if found["intent"] == "asks_discount":
        return [say("no_promise", lang), thanks]
    return [thanks]


def new_outcome(action: str) -> dict[str, Any]:
    if action == "address":
        return {"action": "address", "line1": None, "landmark": None, "pincode": None}
    if action == "reattempt":
        return {"action": "reattempt", "date": None, "slot": None}
    return {"action": action}


def ensure(draft: list[dict[str, Any]], action: str) -> dict[str, Any]:
    """The outcome of this kind in the draft, added if it is not there yet."""
    for outcome in draft:
        if outcome["action"] == action:
            return outcome
    outcome = new_outcome(action)
    draft.append(outcome)
    return outcome


def same_as_booked(convo: dict[str, Any]) -> bool:
    """Whether the draft is just the re-attempt the TMS already has."""
    if len(convo["draft"]) != 1 or convo["draft"][0]["action"] != "reattempt":
        return False
    booked = db.last_confirmed_payload(convo["id"], "reattempt") or {}
    outcome = convo["draft"][0]
    return (booked.get("date"), booked.get("slot")) == (outcome["date"], outcome["slot"])


def gives_details(found: extract.Understanding) -> bool:
    return any(found[part] for part in ("day", "slot", "line1", "landmark", "pincode", "away"))


def days_left(away: parsing.Away, now: datetime) -> list[date]:
    """The days we can book when the customer is not away."""
    return [day for day in parsing.bookable_days(now) if not parsing.is_away(away, day, now)]


def days_to_offer(outcome: dict[str, Any] | None, now: datetime) -> list[date]:
    """The days we can book, without those the customer said do not work."""
    days = parsing.bookable_days(now)
    not_days = (outcome or {}).get("not_days", [])
    return [day for day in days if day.isoformat() not in not_days] or days


# ==========================================
# 6. CHECK, THEN ASK OR SUMMARISE
# ==========================================
def validate(convo: dict[str, Any], lang: str, now: datetime) -> list[str]:
    """Check the draft. A bad day, slot or pincode is cleared and explained, so it is asked again."""
    parts: list[str] = []
    for outcome in convo["draft"]:
        if outcome["action"] == "reattempt":
            parts += check_day_and_slot(outcome, lang, now)
        elif outcome["action"] == "address":
            parts += check_pincode(convo, outcome, lang)
    return parts


def check_day_and_slot(outcome: dict[str, Any], lang: str, now: datetime) -> list[str]:
    """Today to today+3 in IST, no Sunday, and no slot that has already started. The TMS accepts a
    slot that has passed today (tms_notes.md Q7), so only this check stops it."""
    if not outcome["date"]:
        return []
    day = date.fromisoformat(outcome["date"])
    problem = parsing.slot_problem(day, outcome["slot"], now) if outcome["slot"] else parsing.day_problem(day, now)
    if problem is None:
        return []
    if problem == "SLOT_PASSED":
        message = say("slot_passed", lang, slot=replies.slot_name(outcome["slot"], lang))
        if parsing.open_slots(day, now):
            outcome["slot"] = None  # a later slot today is still open: ask for that
        else:
            outcome["date"] = None  # nothing left today: keep the slot, ask for another day
        return [message]
    outcome["date"] = None
    return [say(DAY_PROBLEMS[problem], lang)]


def check_pincode(convo: dict[str, Any], outcome: dict[str, Any], lang: str) -> list[str]:
    """Six digits, then the TMS pincode endpoint must say serviceable. Checked once per pincode."""
    pincode = outcome["pincode"]
    if not pincode or outcome.get("pincode_ok"):
        return []
    if not parsing.is_valid_pincode(pincode):
        outcome["pincode"] = None
        return [say("bad_pincode", lang, pincode=pincode)]
    try:
        answer = tms_client.check_pincode(db.get_tenant_key(convo["tenant_id"]), pincode)
    except RuntimeError as error:
        log.warning("Conversation %s: pincode check failed: %s", convo["id"], error)
        outcome["pincode"] = None
        return [say("tms_busy", lang)]
    if not (answer.get("valid") and answer.get("serviceable")):
        outcome["pincode"] = None
        return [say("not_serviceable", lang, pincode=pincode)]
    outcome["pincode_ok"] = True
    return []


def missing(outcome: dict[str, Any]) -> str | None:
    """The first part this outcome still needs, asked one at a time: house and street, landmark, pincode."""
    if outcome["action"] == "address":
        if not outcome["line1"] and outcome["landmark"] is None and not outcome["pincode"]:
            return "address"
        if not outcome["line1"]:
            return "line1"
        if outcome["landmark"] is None:  # "" means the customer said there is none
            return "landmark"
        if not outcome["pincode"] or not outcome.get("pincode_ok"):
            return "pincode"
    if outcome["action"] == "reattempt":
        if not outcome["date"] and not outcome["slot"]:
            return "day_slot"
        if not outcome["date"]:
            return "day"
        if not outcome["slot"]:
            return "slot"
    return None


def next_step(convo: dict[str, Any], lang: str, now: datetime) -> str:
    """Ask for the first missing detail. With nothing missing, show the summary to confirm."""
    convo["draft"].sort(key=lambda outcome: WRITE_ORDER.index(outcome["action"]))
    brand = brand_settings(convo)
    not_allowed = [outcome["action"] for outcome in convo["draft"] if outcome["action"] not in brand["allowed_actions"]]
    if not_allowed:
        # The brand does not let the bot do this, so a person at the desk takes the chat from here.
        db.save_timeline_event(convo["shipment_id"], "NOT_ALLOWED_FOR_BRAND", {"actions": not_allowed})
        convo["draft"], convo["state"], convo["asking"] = [], "HUMAN", None
        return say("handover", lang, tone=brand["tone"])
    for outcome in convo["draft"]:
        need = missing(outcome)
        if need:
            convo["state"], convo["asking"] = "COLLECTING", need
            return question(need, outcome, lang, now)
    if convo["draft"]:
        # Every summary is a new decision. A repeated "yes" to the same summary is not.
        db.next_decision(convo["id"])
        convo["state"], convo["asking"] = "CONFIRMING", "confirm"
        return summary(convo["draft"], lang, now)
    # Nothing agreed yet: ask our question again.
    if convo["asking"] not in OPEN_QUESTIONS:
        convo["asking"] = opening(convo)[1]
    convo["state"] = "COLLECTING"
    return question(convo["asking"], None, lang, now)


def question(need: str, outcome: dict[str, Any] | None, lang: str, now: datetime) -> str:
    if need in ("day_slot", "day"):
        return say(f"ask_{need}", lang, days=replies.format_days(days_to_offer(outcome, now), now, lang))
    if need == "slot" and outcome:
        day = date.fromisoformat(outcome["date"])
        slots = replies.format_slots(parsing.open_slots(day, now), lang)
        return say("ask_slot", lang, date=replies.format_date(day, now, lang), slots=slots)
    return say(f"ask_{need}", lang)  # address, line1, landmark, pincode, choice_cod, choice_refused, change


def summary(draft: list[dict[str, Any]], lang: str, now: datetime) -> str:
    lines = [say("confirm_intro", lang)]
    for outcome in draft:
        action = outcome["action"]
        if action == "address":
            key = "item_address" if outcome["landmark"] else "item_address_no_landmark"
            lines.append("- " + say(key, lang, line1=outcome["line1"], landmark=outcome["landmark"] or "", pincode=outcome["pincode"]))
        elif action == "reattempt":
            lines.append("- " + say("item_reattempt", lang, **when(outcome, lang, now)))
        else:
            lines.append("- " + say(f"item_{action}", lang))
    lines.append(say("confirm_ask", lang))
    return "\n".join(lines)


def when(outcome: dict[str, Any], lang: str, now: datetime) -> dict[str, str]:
    return {
        "date": replies.format_date(date.fromisoformat(outcome["date"]), now, lang),
        "slot": replies.slot_name(outcome["slot"], lang),
    }


# ==========================================
# 7. WRITE TO THE TMS
# ==========================================
def write_draft(convo: dict[str, Any], lang: str, now: datetime, retry: bool = False) -> list[str]:
    """Write each outcome in order: address, payment, then re-attempt. Say "done" only for what the
    TMS confirmed. retry=True finishes a write left pending, with its saved key."""
    if not retry:
        # Time has moved since the summary, and a slot may have started meanwhile.
        problems = validate(convo, lang, now)
        if problems:
            return problems + [next_step(convo, lang, now)]
    convo["state"] = "WRITING"
    db.save_conversation(convo)

    done: list[str] = []
    written: list[str] = []
    while convo["draft"]:
        outcome = convo["draft"][0]
        try:
            result = send_outcome(convo, outcome, RTO_REASON)
        except RuntimeError as error:
            # The pincode check before an address write could not reach the TMS. Nothing was sent.
            log.warning("Conversation %s: could not write %s: %s", convo["id"], outcome["action"], error)
            return done + [say("tms_busy", lang)]
        if result["status"] == "CONFIRMED":
            convo["draft"].pop(0)
            written.append(outcome["action"])
            done.append(done_text(outcome, lang, now))
            db.save_conversation(convo)
            continue
        if result["status"] == "PENDING":
            # Never "done" before the TMS confirms. The write stays PENDING with its key for a retry.
            return done + [say("still_pending" if retry else "pending", lang)]
        return done + rejected(convo, outcome, result["error_code"], lang, now)

    if "reattempt" in written or "rto" in written or "reattempt" in db.confirmed_actions(convo["id"]):
        convo["state"], convo["asking"] = "DONE", None
        return done
    # An address or payment change books no re-attempt (tms_notes.md Q1, Q2), so ask for a slot too.
    convo["draft"] = [new_outcome("reattempt")]
    return done + [next_step(convo, lang, now)]


def send_outcome(convo: dict[str, Any], outcome: dict[str, Any], rto_reason: str) -> tms_client.WriteResult:
    """One outcome, through the safe write: saved with its key, then sent. The bot and the desk both use it."""
    conversation_id, action = convo["id"], outcome["action"]
    if action == "address":
        city = (convo["raw"].get("address") or {}).get("city", "")
        return tms_client.update_address(conversation_id, outcome["line1"], outcome["landmark"] or "", city, outcome["pincode"])
    if action == "prepaid":
        return tms_client.switch_to_prepaid(conversation_id)
    if action == "reattempt":
        return tms_client.schedule_reattempt(conversation_id, date.fromisoformat(outcome["date"]), outcome["slot"])
    return tms_client.mark_rto(conversation_id, rto_reason)


def rejected(convo: dict[str, Any], outcome: dict[str, Any], code: str | None, lang: str, now: datetime) -> list[str]:
    """The TMS said no. Explain and ask again where the customer can fix it; otherwise hand over."""
    log.warning("Conversation %s: TMS refused %s: %s", convo["id"], outcome["action"], code)
    if code in ("NOT_SERVICEABLE", "INVALID_PINCODE"):
        pincode = outcome["pincode"]
        outcome["pincode"] = None
        outcome.pop("pincode_ok", None)
        return [say("not_serviceable", lang, pincode=pincode), next_step(convo, lang, now)]
    if code in ("BAD_DATE", "SUNDAY", "BAD_SLOT"):
        outcome["slot" if code == "BAD_SLOT" else "date"] = None
        return [say("day_sunday" if code == "SUNDAY" else "day_refused", lang), next_step(convo, lang, now)]
    if code == "RTO_FINAL":
        convo["draft"], convo["state"], convo["asking"] = [], "DONE", None
        return [say("rto_final", lang, ops_contact=ops_contact())]
    if code == "OPTED_OUT":
        # The TMS says this customer opted out: we send nothing more.
        db.save_opt_out(convo["tenant_id"], convo["phone"])
        convo["state"], convo["asking"] = "OPTED_OUT", None
        return []
    convo["state"], convo["asking"] = "HUMAN", None
    return [say("write_failed", lang)]


def done_text(outcome: dict[str, Any], lang: str, now: datetime) -> str:
    if outcome["action"] == "reattempt":
        return say("done_reattempt", lang, **when(outcome, lang, now))
    return say(f"done_{outcome['action']}", lang)


# ==========================================
# 8. REMINDERS AND UNFINISHED WRITES, FOR THE BACKGROUND JOB
# ==========================================
def schedule_reminder(convo: dict[str, Any], now: datetime) -> None:
    """After the bot speaks in a conversation the job started, wait for a reply, then remind once.
    Writing, done and the exits wait for nothing."""
    if not convo["proactive"]:
        return
    db.set_reminder(convo["id"], now + reminder_wait() if convo["state"] in db.WAITING_STATES else None)


def remind(conversation_id: int, now: datetime, may_message: bool) -> list[str]:
    """The customer has been silent past remind_at: one reminder, and after another wait, hand over
    to the NDR desk. may_message is False in quiet hours. Then the reminder waits, but a handover
    does not, because it sends the customer nothing."""
    with conversation_lock(conversation_id):
        convo = db.get_conversation(conversation_id)
        # The customer may have answered since the job looked.
        if convo is None or convo["remind_at"] is None or convo["remind_at"] > now or convo["state"] not in db.WAITING_STATES:
            return []
        if convo["reminded"]:
            convo["state"], convo["asking"] = "HUMAN", None
            db.save_conversation(convo)
            db.set_reminder(conversation_id, None)
            return []
        if not may_message:
            return []
        languages = [convo["language"]] if convo["language"] else opening_languages(convo)
        messages = [say("reminder", lang, brand=convo["brand"]) for lang in languages]
        for text in messages:
            db.save_message(conversation_id, "bot", text)
        db.mark_reminded(conversation_id, now + reminder_wait())
        return messages


def resume_writing(conversation_id: int, now: datetime | None = None) -> list[str]:
    """A conversation the job started stopped in WRITING: its pending write has since been finished
    by the job, or the process stopped mid-write. Write the rest of what the customer said yes to,
    with the saved keys, and tell them what the TMS confirmed."""
    now = now or utc_now()
    with conversation_lock(conversation_id):
        convo = db.get_conversation(conversation_id)
        if convo is None or convo["state"] != "WRITING":
            return []
        lang = convo["language"] or opening_languages(convo)[0]
        return send_reply(convo, write_draft(convo, lang, now, retry=True), now)


def reminder_wait() -> timedelta:
    return timedelta(minutes=float(os.environ.get("REMINDER_AFTER_MINUTES", "60")))


# ==========================================
# 9. THE CUSTOMER'S CHAT SCREEN
# ==========================================
def chat_view(conversation_id: int, now: datetime | None = None) -> dict[str, Any]:
    """What /chat/:token shows: the messages, and buttons for the answers the bot expects next.
    Worked out here, so the screen only displays. Nothing from the NDR is in it."""
    now = now or utc_now()
    convo = db.get_conversation(conversation_id)
    lang = chat_language(convo)
    return {
        "brand": convo["brand"],
        "language": lang,
        "labels": {key: say(key, lang) for key in CHAT_LABELS},
        "messages": db.get_messages(conversation_id),
        "quick_replies": quick_replies(convo, now),
        "voice": voice.enabled() and convo["state"] in VOICE_STATES,
    }


def chat_language(convo: dict[str, Any]) -> str:
    """The customer's language once known, else the first language we opened in."""
    return convo["language"] or opening_languages(convo)[0]


def quick_replies(convo: dict[str, Any], now: datetime) -> list[str]:
    """Yes and no, the days we can book, or the slots still open that day, in the chat's language.
    A button sends its label as an ordinary message, and every label is one the local rules read,
    so a tap never needs Gemini (tests/test_chat.py)."""
    if convo["state"] not in ("OPENED", "COLLECTING", "CONFIRMING"):
        return []
    lang = chat_language(convo)
    asking = convo["asking"]
    if asking in YES_NO_ASKS:
        return [say("button_yes", lang), say("button_no", lang)]
    if asking == "landmark":
        return [say("button_no", lang)]  # "If there is none, write NO"
    reattempt = next((outcome for outcome in convo["draft"] if outcome["action"] == "reattempt"), None)
    if asking in ("day_slot", "day"):
        return [replies.day_button(day, now, lang) for day in days_to_offer(reattempt, now)]
    if asking == "slot" and reattempt and reattempt["date"]:
        return [replies.slot_button(slot, lang) for slot in parsing.open_slots(date.fromisoformat(reattempt["date"]), now)]
    return []


# ==========================================
# 10. THE CUSTOMER'S VOICE CALL
# ==========================================
def start_voice(conversation_id: int, now: datetime | None = None) -> dict[str, Any] | None:
    """What the browser needs to call Gemini Live. None if this chat may not have a call now."""
    now = now or utc_now()
    convo = db.get_conversation(conversation_id)
    if not voice.enabled() or convo["state"] not in VOICE_STATES or db.is_opted_out(convo["tenant_id"], convo["phone"]):
        return None
    if db.count_timeline_events(convo["shipment_id"], "VOICE_CALL_STARTED") >= voice.MAX_CALLS:
        return None
    setup = voice.session_setup(
        convo["brand"], convo["reason"], chat_language(convo), brand_settings(convo)["allowed_actions"],
        replies.format_days(parsing.bookable_days(now), now, "en"), now.astimezone(parsing.IST).strftime("%A %d %B"),
    )
    token = voice.create_token(setup, now)
    if token is None:
        return None
    db.save_timeline_event(convo["shipment_id"], "VOICE_CALL_STARTED", {"model": voice.model()})
    return {"token": token, "url": voice.SOCKET_URL, "model": setup["model"], "max_seconds": voice.MAX_CALL_MINUTES * 60}


def voice_line(conversation_id: int, sender: str, text: str, now: datetime | None = None) -> dict[str, Any]:
    """One finished line of the call, by the customer or the agent, kept in the chat for the desk.
    STOP is acted on here, whether or not Gemini noticed it."""
    now = now or utc_now()
    with conversation_lock(conversation_id):
        convo = db.get_conversation(conversation_id)
        db.save_message(conversation_id, sender, text)
        if sender == "customer" and convo["state"] != "OPTED_OUT" and safety.is_opt_out(text):
            return voice_answer(convo, send_reply(convo, opt_out(convo, chat_language(convo)), now))
        if sender == "bot" and voice.sounds_like_promise(text):
            # Gemini words its own speech, so a promise cannot be blocked, only caught: correct it at once.
            db.flag_for_review(conversation_id, "PROMISE")
            return voice_answer(convo, [say("no_promise", chat_language(convo))])
        return voice_answer(convo, [])


def voice_action(conversation_id: int, action: str, day: str | None, slot: str | None, heard: str, now: datetime | None = None) -> dict[str, Any]:
    """A function call from the voice agent. It goes through respond(), like a chat message, so the
    dates, the brand's rules, the summary and the safe write are the same."""
    now = now or utc_now()
    with conversation_lock(conversation_id):
        convo = db.get_conversation(conversation_id)
        if convo["state"] in EXITS or db.is_opted_out(convo["tenant_id"], convo["phone"]):
            return voice_answer(convo, [])
        lang = chat_language(convo)
        if action == "confirm" and convo["state"] == "DONE":
            # Already in the TMS, for example after a Yes tapped on the screen. Nothing more is written.
            return {**voice_answer(convo, [say("done_ack", lang, tone=brand_settings(convo)["tone"])]), "confirmed": True}
        if action == "confirm":
            reattempt = next((outcome for outcome in convo["draft"] if outcome["action"] == "reattempt"), None)
            if convo["state"] != "CONFIRMING" or not voice.says_yes(heard, lang, reattempt, now):
                # Not a clear yes to a summary we gave: nothing is written (CLAUDE.md rule 2).
                again = summary(convo["draft"], lang, now) if convo["state"] == "CONFIRMING" else say("unclear", lang)
                return voice_answer(convo, [again])
        found = extract.understand(heard, allow_llm=False)
        found.update(intent=VOICE_INTENTS[action], day=None, slot=None, away=None, pincode=None, line1=None, landmark=None, abusive=False, review=False)
        if action == "offer_delivery":
            found.update(day=day, slot=slot)
        writes_before = db.confirmed_actions(conversation_id)
        parts = respond(convo, heard, now, found)
        db.save_conversation(convo)
        schedule_reminder(convo, now)
        answer = voice_answer(convo, parts)
        answer["confirmed"] = action == "confirm" and convo["state"] == "DONE" or db.confirmed_actions(conversation_id) != writes_before
        return answer


def end_voice(conversation_id: int, now: datetime | None = None) -> None:
    """The call is over: record its length and an upper estimate of its cost. A second end is ignored."""
    now = now or utc_now()
    convo = db.get_conversation(conversation_id)
    started = db.open_voice_call(convo["shipment_id"])
    if started is None:
        return
    seconds = min(max((now - started).total_seconds(), 0), voice.MAX_CALL_MINUTES * 60)
    db.save_timeline_event(convo["shipment_id"], "VOICE_CALL_ENDED", {"seconds": round(seconds)})
    db.save_llm_call(conversation_id, voice.model(), 0, 0, seconds / 60 * voice.USD_PER_MINUTE)


def voice_answer(convo: dict[str, Any], parts: list[str]) -> dict[str, Any]:
    """tell_customer is one of our templates. end: hang up, because the bot may say nothing more."""
    lang = chat_language(convo)
    # "Reply YES" is for typing. On a call the agent asks it aloud.
    told = "\n".join(parts).replace(say("confirm_ask", lang), say("call_confirm_ask", lang))
    return {"tell_customer": told, "state": convo["state"], "confirmed": False, "end": convo["state"] in EXITS}


# ==========================================
# 11. THE NDR DESK: TAKEOVER, REPLIES AND BOOKINGS
# ==========================================
def desk_view(conversation_id: int, now: datetime | None = None) -> dict[str, Any] | None:
    """One conversation for the ops console, with what the desk may do next and the days it may
    book. Worked out here, so the console only displays."""
    now = now or utc_now()
    convo = db.console_conversation(conversation_id)
    if convo is None:
        return None
    confirmed = {write["action"] for write in convo["writes"] if write["status"] == "CONFIRMED"}
    taken = convo["state"] == "HUMAN" and convo["taken_over_at"] is not None
    # opted_out also covers a STOP on another order of this customer (opt-outs go by phone).
    convo["opted_out"] = convo["opted_out"] or convo["state"] == "OPTED_OUT"
    convo["taken_over"] = taken
    convo["brand_settings"] = brand_settings(convo)
    for column in ("brand_tone", "brand_languages", "brand_actions"):
        del convo[column]
    convo["needs_human"] = convo["state"] == "HUMAN" and not taken and not convo["opted_out"]
    convo["chat_path"] = f"/chat/{convo.pop('token')}"  # the customer's link, as it would be sent to them
    convo["write_pending"] = any(write["status"] == "PENDING" for write in convo["writes"])
    convo["can_take_over"] = not convo["opted_out"] and not taken
    # A confirmed RTO is final, so after one the desk books nothing more either.
    convo["can_book"] = [] if not taken or convo["opted_out"] or "rto" in confirmed else [
        action for action in DESK_ACTIONS if action != "prepaid" or prepaid_possible(convo["raw"], confirmed)
    ]
    convo["days"] = [
        {"date": day.isoformat(), "label": replies.format_date(day, now, "en"), "slots": parsing.open_slots(day, now)}
        for day in parsing.bookable_days(now)
    ]
    return convo


def take_over(conversation_id: int, now: datetime | None = None) -> DeskAnswer:
    """A person at the NDR desk takes the chat. The bot stays silent until it is handed back,
    though a STOP is still acted on. Taking it twice changes nothing."""
    now = now or utc_now()
    with conversation_lock(conversation_id):
        convo = db.get_conversation(conversation_id)
        refused = desk_refusal(convo, needs_takeover=False)
        if refused:
            return desk_answer(refused)
        if is_taken_over(convo):
            return desk_answer()
        before = convo["state"]
        convo["state"], convo["asking"] = "HUMAN", None
        db.save_conversation(convo)
        db.set_taken_over(conversation_id, now, "TAKEN_OVER", {"from": before})
        return desk_answer()


def desk_message(conversation_id: int, text: str) -> DeskAnswer:
    """A reply typed by the desk. The promise guard applies to people as well (CLAUDE.md rule 5)."""
    text = text.strip()
    with conversation_lock(conversation_id):
        convo = db.get_conversation(conversation_id)
        refused = desk_refusal(convo, needs_takeover=True)
        if refused:
            return desk_answer(refused)
        if not text:
            return desk_answer("EMPTY")
        if safety.contains_promise(text):
            return desk_answer("PROMISE")
        db.save_message(conversation_id, "agent", text)
        return desk_answer()


def desk_booking(conversation_id: int, action: str, details: dict[str, str], now: datetime | None = None) -> DeskAnswer:
    """A booking by the desk, through the same safe write as the bot's: saved with its key, then
    sent. The console asks the desk to confirm first; that is the clear yes. Booking what the TMS
    already has, as a second click does, writes nothing."""
    now = now or utc_now()
    with conversation_lock(conversation_id):
        convo = db.get_conversation(conversation_id)
        refused = desk_refusal(convo, needs_takeover=True) or booking_problem(convo, action, details, now)
        if refused:
            return desk_answer(refused)
        if already_confirmed(convo, action, details):
            return desk_answer(status="CONFIRMED")
        if db.rto_confirmed(convo["shipment_id"]):
            return desk_answer("RTO_FINAL")
        if db.has_pending_write(conversation_id):
            # The background job is retrying it with its saved key. A new write now could cross it.
            return desk_answer("WRITE_PENDING")
        db.next_decision(conversation_id)  # a booking by the desk is a new decision, so it gets new keys
        try:
            result = send_outcome(convo, desk_outcome(action, details), DESK_RTO_REASON)
        except RuntimeError as error:
            # The pincode check could not reach the TMS, or the stored key could not be read. The TMS
            # has confirmed nothing. A write saved before the error stays PENDING for the background job.
            log.warning("Conversation %s: desk could not book %s: %s", conversation_id, action, error)
            return desk_answer("TMS_UNAVAILABLE")
        db.save_timeline_event(
            convo["shipment_id"], "DESK_BOOKING", {"action": action, "write_id": result["write_id"], "status": result["status"]}
        )
        return desk_answer(status=result["status"], error_code=result["error_code"])


def hand_back(conversation_id: int) -> DeskAnswer:
    """Give the chat back to the bot. It starts again from what the TMS has confirmed: done if a
    re-attempt or RTO is booked, otherwise collecting. The bot sends nothing until the customer writes."""
    with conversation_lock(conversation_id):
        convo = db.get_conversation(conversation_id)
        refused = desk_refusal(convo, needs_takeover=True)
        if refused:
            return desk_answer(refused)
        if db.has_pending_write(conversation_id):
            return desk_answer("WRITE_PENDING")
        # The draft is dropped: a yes after this must answer a summary the bot shows after it.
        convo["draft"], convo["asking"], convo["failed_answers"] = [], None, 0
        convo["state"] = "DONE" if db.confirmed_actions(conversation_id) & {"reattempt", "rto"} else "COLLECTING"
        db.save_conversation(convo)
        db.set_taken_over(conversation_id, None, "HANDED_BACK", {"to": convo["state"]})
        return desk_answer()


def mark_reviewed(conversation_id: int) -> DeskAnswer:
    """The desk has read a chat flagged for review. The bot carries on as before."""
    with conversation_lock(conversation_id):
        return desk_answer() if db.clear_review(conversation_id) else desk_answer("NOT_FOUND")


def desk_answer(refused: str | None = None, status: str | None = None, error_code: str | None = None) -> DeskAnswer:
    return DeskAnswer(refused=refused, status=status, error_code=error_code)


def is_taken_over(convo: dict[str, Any]) -> bool:
    return convo["state"] == "HUMAN" and convo["taken_over_at"] is not None


def desk_refusal(convo: dict[str, Any] | None, needs_takeover: bool) -> str | None:
    """NOT_FOUND, OPTED_OUT (STOP is final for people too), or NOT_TAKEN_OVER."""
    if convo is None:
        return "NOT_FOUND"
    if convo["state"] == "OPTED_OUT" or db.is_opted_out(convo["tenant_id"], convo["phone"]):
        return "OPTED_OUT"
    if needs_takeover and not is_taken_over(convo):
        return "NOT_TAKEN_OVER"
    return None


def booking_problem(convo: dict[str, Any], action: str, details: dict[str, str], now: datetime) -> str | None:
    """The same checks as a booking by the bot: the day window, Sundays and passed slots for a
    re-attempt, and a six-digit pincode for an address. The TMS checks serviceability next."""
    if action not in DESK_ACTIONS:
        return "BAD_ACTION"
    if action == "reattempt":
        try:
            day = date.fromisoformat(details.get("date") or "")
        except ValueError:
            return "BAD_DAY"
        # The console offers only bookable days and slots, so this catches a slot that started meanwhile.
        return "BAD_DAY" if parsing.slot_problem(day, details.get("slot") or "", now) else None
    if action == "address":
        if not (details.get("line1") or "").strip():
            return "NO_LINE1"
        if not parsing.is_valid_pincode((details.get("pincode") or "").strip()):
            return "BAD_PINCODE"
    if action == "prepaid" and not prepaid_possible(convo["raw"], db.confirmed_actions(convo["id"])):
        return "NOT_COD"
    return None


def desk_outcome(action: str, details: dict[str, str]) -> dict[str, Any]:
    """The desk's booking in the shape the bot's draft uses, so send_outcome() takes both."""
    if action == "reattempt":
        return {"action": "reattempt", "date": details["date"], "slot": details["slot"]}
    if action == "address":
        return {
            "action": "address",
            "line1": details["line1"].strip(),
            "landmark": (details.get("landmark") or "").strip(),
            "pincode": details["pincode"].strip(),
        }
    return {"action": action}


def already_confirmed(convo: dict[str, Any], action: str, details: dict[str, str]) -> bool:
    """Whether the TMS already has exactly this booking from this conversation."""
    if action == "rto":
        return db.rto_confirmed(convo["shipment_id"])
    if action == "prepaid":
        return "prepaid" in db.confirmed_actions(convo["id"])
    booked = db.last_confirmed_payload(convo["id"], action)
    if booked is None:
        return False
    if action == "reattempt":
        return (booked.get("date"), booked.get("slot")) == (details.get("date"), details.get("slot"))
    outcome = desk_outcome(action, details)
    return all(booked.get(part) == outcome[part] for part in ("line1", "landmark", "pincode"))


def prepaid_possible(raw: dict[str, Any], confirmed: set[str]) -> bool:
    return raw.get("payment_mode") == "COD" and "prepaid" not in confirmed


# ==========================================
# 12. HELPERS
# ==========================================
def say(key: str, lang: str, **values: str) -> str:
    return replies.render(key, lang, **values)


def ops_contact() -> str:
    return os.environ.get("OPS_CONTACT", "")


def brand_settings(convo: dict[str, Any]) -> Brand:
    """The brand's row in brand_config. A brand with none gets the friendly tone, every language
    and every action."""
    if convo["brand_tone"] is None:
        return Brand(tone="friendly", languages=list(replies.LANGUAGES), allowed_actions=list(DESK_ACTIONS))
    return Brand(tone=convo["brand_tone"], languages=convo["brand_languages"], allowed_actions=convo["brand_actions"])


def brand_language(convo: dict[str, Any], lang: str) -> str:
    """The customer's language if the brand writes in it. Otherwise Hindi for Hinglish, or the other
    way round, and failing that the brand's first language."""
    languages = brand_settings(convo)["languages"]
    if lang in languages:
        return lang
    near = {"hi": "hinglish", "hinglish": "hi"}.get(lang)
    return near if near in languages else languages[0]


def opening_languages(convo: dict[str, Any]) -> list[str]:
    """The TMS language hint if it gave one. Otherwise English and the city's likely language.
    Either way, only languages the brand writes in."""
    hint = convo["language_hint"]
    regional = CITY_LANGUAGE.get((convo["raw"].get("address") or {}).get("city", ""))
    wanted = [hint] if hint in replies.LANGUAGES else ["en", regional] if regional else ["en"]
    languages: list[str] = []
    for lang in wanted:
        if brand_language(convo, lang) not in languages:
            languages.append(brand_language(convo, lang))
    return languages


def customer_name(convo: dict[str, Any]) -> str | None:
    return (convo["raw"].get("customer") or {}).get("name")


def reply_language(current: str | None, found: extract.Understanding, text: str) -> str:
    """Follow the language the customer writes in. A very short Latin reply ("ok", "400021")
    could be any language, so it keeps the current one."""
    detected = found["language"]
    if detected != "en" or current is None:
        return detected
    return "en" if len(parsing.words(text)) >= 2 else current


def record_llm_call(convo: dict[str, Any], found: extract.Understanding) -> None:
    """Tokens and cost of a Gemini call, for the cost per rescue."""
    if found["source"] != "gemini":
        return
    model = os.environ.get("GEMINI_MODEL", "")
    cost = extract.cost_usd(model, found["input_tokens"], found["output_tokens"])
    db.save_llm_call(convo["id"], model, found["input_tokens"], found["output_tokens"], cost)
