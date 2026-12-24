"""The conversation: handle_message() and the state machine.

States: OPENED, COLLECTING, CONFIRMING, WRITING, DONE. Exits: OPTED_OUT, CLOSED, HUMAN.
The LLM only helped read the message (extract.py). Everything here is code: what to ask, when to
write to the TMS, and which template to reply with (replies.py). The draft is the list of outcomes
agreed so far, such as a new address and a slot. It is shown in one summary and written only after
a clear yes to that summary.

The background job (jobs.py) calls start_proactive(), remind() and resume_writing(). They take the
same lock as a customer message, so the job and the chat never work on one conversation at once.
"""

# ==========================================
# 1. SETUP
# ==========================================
import logging
import os
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, TypedDict

from src import db, extract, parsing, replies, tms_client

log = logging.getLogger(__name__)

EXITS = ("OPTED_OUT", "CLOSED", "HUMAN")
# Written in this order. The re-attempt goes last because it closes the NDR.
WRITE_ORDER = ("address", "prepaid", "reattempt", "rto")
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
DAY_PROBLEMS = {"PAST": "day_past", "TOO_FAR": "day_too_far", "SUNDAY": "day_sunday", "NO_SLOT_LEFT": "no_slot_left"}
RTO_REASON = "Customer declined the delivery in chat"

# One lock per conversation, so two messages for one chat are handled one after the other: a second
# "yes" sees the booking the first one made. The lock is in memory because the app runs one process
# (Dockerfile, railway.json); a Postgres lock would hold a pooled connection through every TMS call.
# If two processes ever overlapped, the saved idempotency keys would still stop a double booking.
LOCKS: dict[int, threading.Lock] = {}
LOCKS_GUARD = threading.Lock()


class EvalStart(TypedDict):
    conversation_id: int | None
    messages: list[str]
    error: str | None  # NDR_NOT_FOUND or TMS_UNAVAILABLE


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
    key, asking = OPENINGS.get(convo["reason"], OPENINGS["CUSTOMER_NOT_REACHABLE"])
    languages = opening_languages(convo)
    convo["asking"] = asking
    convo["language"] = languages[0] if convo["language_hint"] in replies.LANGUAGES else None
    name = customer_name(convo)
    amount = convo["raw"].get("cod_amount", "")
    return [
        replies.render(
            key,
            lang,
            greeting=replies.greeting(name, lang),
            brand=convo["brand"],
            amount=f"{amount:g}" if isinstance(amount, (int, float)) else str(amount),
            days=replies.format_days(parsing.bookable_days(now), now, lang),
        )
        for lang in languages
    ]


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
        # 2. Opted out, closed or with a person: the bot stays silent.
        if convo["state"] in EXITS:
            return []
        if db.is_opted_out(convo["tenant_id"], convo["phone"]):
            convo["state"] = "OPTED_OUT"
            return send_reply(convo, [], now)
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


def respond(convo: dict[str, Any], text: str, now: datetime) -> list[str]:
    # An answer to an address question never goes to the LLM, even masked.
    found = extract.understand(text, customer_name(convo), allow_llm=convo["asking"] not in ADDRESS_ASKS)
    record_llm_call(convo, found)
    lang = convo["language"] = reply_language(convo["language"], found, text)
    intent = found["intent"]

    # STOP first, then abuse, then a request for a person. extract.understand checked them in that order.
    if intent == "opt_out":
        return opt_out(convo, lang)
    if intent == "abuse":
        convo["state"], convo["asking"] = "CLOSED", None
        return [say("abuse_close", lang, ops_contact=ops_contact())]
    if intent == "asks_human":
        convo["state"], convo["asking"] = "HUMAN", None
        return [say("handover", lang)]

    if convo["state"] == "WRITING":
        # A write is still pending from before: finish it before anything new is agreed.
        return write_draft(convo, lang, now, retry=True)
    if convo["state"] == "DONE":
        return after_done(convo, found, text, lang, now)
    # A clear yes to the summary we just showed. "Yes, but evening" is a change, not a yes.
    if convo["state"] == "CONFIRMING" and intent == "confirm" and not gives_details(found):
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


# ==========================================
# 5. THE DRAFT: WHAT THE CUSTOMER WANTS
# ==========================================
def collect(convo: dict[str, Any], found: extract.Understanding, text: str, lang: str, now: datetime) -> list[str]:
    """Add what this message says to the draft, then ask for what is missing or show the summary."""
    parts: list[str] = []
    intent = found["intent"]
    if not update_draft(convo, found, text, now):
        if intent in ("confirm", "deny"):
            early = answer_yes_no(convo, intent == "confirm", lang)
            if early is not None:
                return early
        elif convo["asking"] == "choice_cod" and parsing.has_any(parsing.normalise(text), CASH_WORDS):
            # "I'll keep the cash ready": a new day with cash.
            ensure(convo["draft"], "reattempt")
        elif intent == "asks_discount":
            # No promise, and no promise words either. Offer what we can do instead.
            parts.append(say("no_promise", lang))
            if not convo["draft"]:
                convo["asking"] = "choice_refused"
        elif intent == "off_topic":
            parts.append(say("off_topic", lang, brand=convo["brand"]))
        else:
            parts.append(say("unclear", lang))
    parts += validate(convo, lang, now)
    parts.append(next_step(convo, lang, now))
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

    address = {part: found[part] for part in ("line1", "landmark", "pincode") if found[part]}
    plain_answer = intent in ("unclear", "off_topic", "deny", "fix_address") and not found["day"] and not found["slot"]
    if asking in ("address", "line1", "landmark") and not address and plain_answer:
        # A plain answer to the part we asked for, like "B-204, Lake View" or "Hanuman mandir".
        # After "send your full address", a reply with a number and no question is its first line.
        wants_line1 = asking == "line1" or ("?" not in text and any(ch.isdigit() for ch in text))
        if asking in ("address", "line1") and wants_line1 and intent != "deny" and (line1 := parsing.clean_line1(text)):
            address["line1"] = line1
        elif asking == "landmark":
            address["landmark"] = "" if parsing.says_no_landmark(text) else parsing.clean_landmark(text)
    if address or intent == "fix_address":
        outcome = ensure(draft, "address")
        for part, value in address.items():
            if part == "pincode" and value != outcome["pincode"]:
                outcome.pop("pincode_ok", None)
            if value is not None:
                outcome[part] = value
        gave = True

    if found["day"] or found["slot"]:
        outcome = ensure(draft, "reattempt")
        if found["day"]:
            outcome["date"] = parsing.resolve_day(found["day"], now).isoformat()
        if found["slot"]:
            outcome["slot"] = found["slot"]
        gave = True
    elif intent == "reschedule":
        ensure(draft, "reattempt")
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
    if db.rto_confirmed(convo["shipment_id"]):
        # A confirmed RTO is final, even though the TMS would accept more writes (tms_notes.md Q8).
        if gives_details(found) or found["intent"] in ("reschedule", "fix_address", "pay_online"):
            return [say("rto_final", lang, ops_contact=ops_contact())]
        return [say("done_ack", lang)]
    if update_draft(convo, found, text, now):
        if same_as_booked(convo):
            # "Kal shaam theek hai, thanks" after booking kal shaam: nothing has changed.
            convo["draft"] = []
            return [say("done_ack", lang)]
        # The TMS replaces the old booking with the new one (tms_notes.md Q3).
        return validate(convo, lang, now) + [next_step(convo, lang, now)]
    if found["intent"] == "asks_discount":
        return [say("no_promise", lang), say("done_ack", lang)]
    return [say("done_ack", lang)]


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
    return any(found[part] for part in ("day", "slot", "line1", "landmark", "pincode"))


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
        convo["asking"] = OPENINGS.get(convo["reason"], OPENINGS["CUSTOMER_NOT_REACHABLE"])[1]
    convo["state"] = "COLLECTING"
    return question(convo["asking"], None, lang, now)


def question(need: str, outcome: dict[str, Any] | None, lang: str, now: datetime) -> str:
    if need in ("day_slot", "day"):
        return say(f"ask_{need}", lang, days=replies.format_days(parsing.bookable_days(now), now, lang))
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
            result = send_outcome(convo, outcome)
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


def send_outcome(convo: dict[str, Any], outcome: dict[str, Any]) -> tms_client.WriteResult:
    """One outcome, through the safe write: saved with its key, then sent."""
    conversation_id, action = convo["id"], outcome["action"]
    if action == "address":
        city = (convo["raw"].get("address") or {}).get("city", "")
        return tms_client.update_address(conversation_id, outcome["line1"], outcome["landmark"] or "", city, outcome["pincode"])
    if action == "prepaid":
        return tms_client.switch_to_prepaid(conversation_id)
    if action == "reattempt":
        return tms_client.schedule_reattempt(conversation_id, date.fromisoformat(outcome["date"]), outcome["slot"])
    return tms_client.mark_rto(conversation_id, RTO_REASON)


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
# 9. HELPERS
# ==========================================
def say(key: str, lang: str, **values: str) -> str:
    return replies.render(key, lang, **values)


def ops_contact() -> str:
    return os.environ.get("OPS_CONTACT", "")


def opening_languages(convo: dict[str, Any]) -> list[str]:
    """The TMS language hint if it gave one. Otherwise English and the city's likely language."""
    hint = convo["language_hint"]
    if hint in replies.LANGUAGES:
        return [hint]
    regional = CITY_LANGUAGE.get((convo["raw"].get("address") or {}).get("city", ""))
    return ["en", regional] if regional else ["en"]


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
