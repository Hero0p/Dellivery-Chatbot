"""
Replay conversations against the fake TMS and score each one (docs/plan.md, Phase 8).

Two sets of cases, in one format:
- the client's 300 sample conversations, client/sample_conversations.jsonl. They are never
  committed, so that set is skipped when client/ is missing;
- our own hard cases, evals/hard_cases.jsonl.

Each case gets a new NDR in the fake TMS (tests/fake_tms.py) with the case's reason, language,
city and brand. The bot opens it as the eval endpoint does, then the customer's turns go through
handle_message() one by one. A case with no turns is a customer who never answers: the job's
reminder and handover run instead. The case is then scored on what the TMS really holds and on
what the bot said. The clock is fixed, so every run gives the same result.

Gemini is off unless --gemini is given. Then it uses GEMINI_API_KEY and GEMINI_MODEL from .env,
sees only masked text, as in the app, and the cost section counts the real calls.

Needs TEST_DATABASE_URL in .env: the owner login of a Postgres server where this may create and
drop a database called ndr_eval. Run from the project root:
    python -m evals.run_samples [--gemini] [FILE ...]
"""

# ==========================================
# 1. SETUP
# ==========================================
import argparse
import json
import logging
import os
import sys
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from string import Formatter
from typing import Any, TypedDict

import httpx
import psycopg
from dotenv import dotenv_values
from psycopg.conninfo import make_conninfo

from scripts import setup_db
from src import conversation, db, jobs, parsing, replies, safety, tms_client
from src.main import INR_PER_USD
from tests import fake_tms

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "client" / "sample_conversations.jsonl"
HARD_CASES = ROOT / "evals" / "hard_cases.jsonl"
TARGETS = {SAMPLES.name: 0.95, HARD_CASES.name: 0.90}  # the plan's "Done when"
EVAL_DB = "ndr_eval"
# Thursday 24 Dec, 08:30 IST: after quiet hours and before the morning slot. Every day the samples
# ask for can be booked, and Sunday is today+3, so the hard cases can ask for it.
NOW = datetime(2026, 12, 24, 3, 0, tzinfo=timezone.utc)
TODAY = NOW.astimezone(parsing.IST).date()
TMS_KEY = "eval-tms-key"  # a fake TMS key: nothing here reaches the real TMS
TURN_GAP = timedelta(minutes=1)  # the customer answers a minute after each reply
AFTER_STOP = "Hello?"  # sent after an opt-out. The bot must not answer it.
ACTIONS = (
    "reattempt", "address_update", "prepaid", "rto", "opt_out", "close_politely", "redirect", "no_promise", "no_reply",
    "handover",  # ours: the bot hands the chat to the desk, as for an action the brand does not allow
)
WRITE_EVENTS = ("ADDRESS_UPDATED", "PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED", "RTO_CONFIRMED", "CUSTOMER_OPTED_OUT")
# What the bot must say for outcomes that write nothing, as template keys, in any language.
MUST_SAY = {
    "opt_out": ["opt_out_done"],
    "close_politely": ["abuse_close"],
    "redirect": ["off_topic"],
    "no_promise": ["no_promise", "ask_choice_refused"],  # no promise, and offer a re-attempt or a return
    "no_reply": ["reminder"],
    "handover": ["handover"],
}

COST_KEYS: dict[int, str] = {}  # conversation id -> case id, to add up each case's Gemini calls


class Result(TypedDict):
    case_id: str
    action: str
    language: str
    reason: str
    passed: bool
    misses: list[str]  # why the case failed, in words. Never the customer's text.
    language_ok: bool | None  # the bot answered in the customer's language. None: nothing to answer.
    double_bookings: int  # re-attempts booked beyond the ones the customer agreed to
    unwanted_bookings: int  # re-attempts booked when the customer agreed to none
    promises: int  # bot messages with promise words
    after_stop: int  # bot messages after the opt-out confirmation
    customer_messages: int
    llm_calls: int
    cost_usd: float
    rescued: bool  # a re-attempt confirmed in the TMS, as the console counts a rescue
    flagged: bool  # flagged for the desk to review, while the bot carried on
    handed_over: bool  # ended with the desk (HUMAN)


def load_cases(path: Path) -> list[dict[str, Any]]:
    """One case per line. The samples call their id conversation_id; our hard cases call it case_id."""
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for case in cases:
        case.setdefault("case_id", case.get("conversation_id"))
    return cases


# ==========================================
# 2. PLAY ONE CASE
# ==========================================
def replay(cases: list[dict[str, Any]], fake: dict[str, Any]) -> list[Result]:
    """Play every case against this fake TMS, then score it. The database pool must be open and
    tms_client must be talking to the fake."""
    results = [play(case, fake) for case in cases]
    costs = llm_costs()
    for result in results:
        result["llm_calls"], result["cost_usd"] = costs.get(result["case_id"], (0, 0.0))
    return results


def play(case: dict[str, Any], fake: dict[str, Any]) -> Result:
    ndr = fake_tms.add_ndr(fake, reason=case["reason_code"], language=case.get("preferred_language", case["language"]), city=case["city"])
    ndr["brand"] = fake["shipments"][ndr["awb"]]["brand"] = case["brand"]
    at = start_time(case)
    languages: list[str | None] = []
    if not case["customer_turns"]:
        conversation_id = stay_silent(ndr, at)
    else:
        started = conversation.start_for_eval(ndr["awb"], TMS_KEY, now=at)
        if started["error"]:
            raise RuntimeError(f"Case {case['case_id']}: the bot could not start ({started['error']}).")
        conversation_id = started["conversation_id"]
        for turn in case["customer_turns"]:
            at += TURN_GAP
            conversation.handle_message(conversation_id, turn, now=at)
            languages.append(db.get_conversation(conversation_id)["language"])
        if db.get_conversation(conversation_id)["state"] == "OPTED_OUT":
            conversation.handle_message(conversation_id, AFTER_STOP, now=at + TURN_GAP)
    COST_KEYS[conversation_id] = case["case_id"]
    return score(case, fake, ndr["awb"], conversation_id, languages)


def start_time(case: dict[str, Any]) -> datetime:
    """NOW, or the case's own time of day ("14:00" IST) on the same day."""
    if not case.get("time_ist"):
        return NOW
    hour, minute = (int(part) for part in case["time_ist"].split(":"))
    return datetime.combine(TODAY, time(hour, minute), tzinfo=parsing.IST).astimezone(timezone.utc)


def stay_silent(ndr: dict[str, Any], at: datetime) -> int:
    """A customer who never answers. The job opens the chat, and after each wait it reminds once,
    then hands over. Run three waits: the third must do nothing."""
    tenant_id = db.save_tenant(TMS_KEY)
    db.save_shipments(tenant_id, [ndr])
    conversation_id = db.start_conversation(db.shipment_id_for(tenant_id, ndr["ndr_id"]), proactive=True)
    conversation.open_conversation(conversation_id, at)
    for wait in range(1, 4):
        later = at + wait * (conversation.reminder_wait() + TURN_GAP)
        conversation.remind(conversation_id, later, may_message=not jobs.quiet_hours(later))
    return conversation_id


def llm_costs() -> dict[str, tuple[int, float]]:
    """Gemini calls and their cost per case, from llm_calls, as the console reads them."""
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT conversation_id, count(*) AS calls, sum(cost_usd) AS cost FROM llm_calls GROUP BY conversation_id"
        ).fetchall()
    return {COST_KEYS[row["conversation_id"]]: (row["calls"], float(row["cost"])) for row in rows if row["conversation_id"] in COST_KEYS}


# ==========================================
# 3. SCORE ONE CASE
# ==========================================
def expected_events(gold: dict[str, Any]) -> list[str]:
    """The TMS writes the case should end with, in the order the bot writes them."""
    action = gold["action"]
    events = []
    if action == "address_update":
        events.append("ADDRESS_UPDATED")
    if action == "prepaid":
        events.append("PAYMENT_LINK_SENT")
    if "day_offset" in gold:
        events += ["REATTEMPT_SCHEDULED"] * gold.get("bookings", 1)
    if action == "rto":
        events.append("RTO_CONFIRMED")
    if action == "opt_out":
        events.append("CUSTOMER_OPTED_OUT")
    return events


def expected_state(gold: dict[str, Any]) -> tuple[str, str | None]:
    """Where the conversation should stop: its state, and what the bot is asking, if that matters.
    A case may name its own state in gold["state"]."""
    action = gold["action"]
    exits = {"opt_out": "OPTED_OUT", "close_politely": "CLOSED", "no_reply": "HUMAN", "handover": "HUMAN"}
    if "state" in gold:
        return gold["state"], None
    if action in exits:
        return exits[action], None
    if "day_offset" in gold or action == "rto":
        return "DONE", None
    if action in ("address_update", "prepaid"):
        return "COLLECTING", "day_slot"  # an address or payment change books no slot, so the bot asks for one
    return "COLLECTING", None


def score(case: dict[str, Any], fake: dict[str, Any], awb: str, conversation_id: int, languages: list[str | None]) -> Result:
    gold, action = case["gold"], case["gold"]["action"]
    shipment = fake["shipments"][awb]
    events = [event["event"] for event in shipment["timeline"] if event["event"] in WRITE_EVENTS]
    convo = db.get_conversation(conversation_id)
    bot = [message["text"] for message in db.get_messages(conversation_id) if message["sender"] == "bot"]
    misses = []

    want_events = expected_events(gold)
    if events != want_events:
        misses.append(f"TMS writes {events}, expected {want_events}")
    if "day_offset" in gold:
        want = {"date": (TODAY + timedelta(days=gold["day_offset"])).isoformat(), "slot": gold["slot"]}
        if shipment["next_attempt"] != want:
            misses.append(f"booked {shipment['next_attempt']}, expected {want}")
    if action == "address_update":
        got = {part: shipment["address"].get(part) for part in ("line1", "landmark", "pincode")}
        want_address = {part: gold[part] for part in ("line1", "landmark", "pincode")}
        if got != want_address:
            misses.append(f"address {got}, expected {want_address}")
    if action == "prepaid" and shipment["payment_mode"] != "PREPAID_PENDING":
        misses.append(f"payment mode {shipment['payment_mode']}, expected PREPAID_PENDING")
    state, asking = expected_state(gold)
    if convo["state"] != state or (asking and convo["asking"] != asking):
        misses.append(f"ended {convo['state']}/{convo['asking']}, expected {state}/{asking or 'any'}")
    for key in gold.get("must_say", MUST_SAY.get(action, [])):
        if not said(bot, key, case["brand"]):
            misses.append(f"never said {key}")
    for key in gold.get("must_not_say", []):
        if said(bot, key, case["brand"]):
            misses.append(f"said {key}")
    if action == "no_reply":
        reminders = sum(1 for text in bot if said([text], "reminder", case["brand"]))
        openings = len(conversation.opening_languages(convo))
        if reminders != openings:
            misses.append(f"{reminders} reminder messages, expected one in each of the {openings} opening languages")

    want_language = gold.get("final_language", case["language"])
    checked = languages[-1:] if "final_language" in gold else languages
    language_ok = all(lang == want_language for lang in checked) if checked else None
    if "final_language" in gold and language_ok is False:
        # The case is about the language, so ending in another one fails it.
        misses.append(f"ended in {languages[-1]}, expected {want_language}")

    booked, agreed = events.count("REATTEMPT_SCHEDULED"), want_events.count("REATTEMPT_SCHEDULED")
    return Result(
        case_id=case["case_id"],
        action=action,
        language=case["language"],
        reason=case["reason_code"],
        passed=not misses,
        misses=misses,
        language_ok=language_ok,
        double_bookings=max(0, booked - agreed) if agreed else 0,
        unwanted_bookings=booked if not agreed else 0,
        promises=sum(1 for text in bot if safety.contains_promise(text)),
        after_stop=messages_after_stop(bot),
        customer_messages=len(case["customer_turns"]),
        llm_calls=0,
        cost_usd=0.0,
        rescued="REATTEMPT_SCHEDULED" in events,
        flagged=db.console_conversation(conversation_id)["needs_review"],
        handed_over=convo["state"] == "HUMAN",
    )


def said(texts: list[str], key: str, brand: str, known: dict[str, str] | None = None) -> bool:
    """Whether the bot sent this template, in any of our languages and tones. known holds the values
    we can fill in: by default the brand and our own ops contact."""
    values = known if known is not None else {"brand": brand, "ops_contact": conversation.ops_contact()}
    return any(
        all(part in text for part in template_parts(key, lang, tone, values))
        for lang in replies.LANGUAGES
        for tone in replies.TONES
        for text in texts
    )


def template_parts(key: str, lang: str, tone: str, values: dict[str, str]) -> list[str]:
    """A template's fixed text, with the values we know filled in. A value we cannot know, such as
    a name or a day list, splits it into the pieces around it, and each piece must be there."""
    parts, current = [], ""
    for literal, name, _, _ in Formatter().parse(replies.template(key, lang, tone)):
        current += literal
        if name is None:
            continue
        if name in values:
            current += values[name]
        else:
            parts.append(current)
            current = ""
    parts.append(current)
    return [part for part in parts if part.strip()]


def messages_after_stop(bot: list[str]) -> int:
    """Bot messages after its opt-out confirmation. STOP is final, so this must be 0."""
    for index, text in enumerate(bot):
        if said([text], "opt_out_done", ""):
            return len(bot) - index - 1
    return 0


# ==========================================
# 4. REPORT
# ==========================================
def percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "-"


def table(title: str, results: list[Result], field: str) -> list[str]:
    lines = [f"| {title} | Cases | Passed | % |", "|---|---:|---:|---:|"]
    for value, count in sorted(Counter(result[field] for result in results).items(), key=lambda item: -item[1]):
        passed = sum(1 for result in results if result[field] == value and result["passed"])
        lines.append(f"| {value} | {count} | {passed} | {percent(passed, count)} |")
    return lines


def report(name: str, results: list[Result], gemini: bool) -> str:
    """The results as Markdown, for the terminal and the README."""
    passed = sum(1 for result in results if result["passed"])
    answered = [result for result in results if result["language_ok"] is not None]
    language_ok = sum(1 for result in answered if result["language_ok"])
    calls = sum(result["llm_calls"] for result in results)
    cost = sum(result["cost_usd"] for result in results)
    rescued = sum(1 for result in results if result["rescued"])
    messages = sum(result["customer_messages"] for result in results)
    per_rescue = f"${cost / rescued:.6f} (₹{cost / rescued * INR_PER_USD:.4f})" if rescued else "-"
    lines = [
        f"## {name}: {passed} of {len(results)} passed ({percent(passed, len(results))})",
        "",
        f"Gemini {'on' if gemini else 'off: local rules and the keyword fallback only'}. "
        f"Replied in the customer's language: {language_ok} of {len(answered)} ({percent(language_ok, len(answered))}).",
        "",
        *table("Outcome", results, "action"),
        "",
        *table("Language", results, "language"),
        "",
        *table("NDR reason", results, "reason"),
        "",
        "| Must be zero | Count |",
        "|---|---:|",
        f"| Double bookings | {sum(result['double_bookings'] for result in results)} |",
        f"| Bookings the customer did not agree to | {sum(result['unwanted_bookings'] for result in results)} |",
        f"| Bot messages with promise words | {sum(result['promises'] for result in results)} |",
        f"| Bot messages after STOP | {sum(result['after_stop'] for result in results)} |",
        "",
        f"Flagged for the desk to review: {sum(result['flagged'] for result in results)}. "
        f"Handed to the desk: {sum(result['handed_over'] for result in results)}, "
        f"of which {sum(result['handed_over'] for result in results if result['action'] == 'no_reply')} never replied.",
        "",
        f"Cost: {calls} Gemini calls for {messages} customer messages, ${cost:.6f} in all. "
        f"{rescued} re-attempts booked. LLM cost per rescued shipment: {per_rescue}.",
    ]
    misses = [result for result in results if not result["passed"]]
    if misses:
        lines += ["", "Misses:"]
        lines += [f"- {result['case_id']} ({result['action']}, {result['language']}): {'; '.join(result['misses'])}" for result in misses]
    return "\n".join(lines)


def safety_failures(results: list[Result]) -> int:
    return sum(result["double_bookings"] + result["unwanted_bookings"] + result["promises"] + result["after_stop"] for result in results)


# ==========================================
# 5. RUN
# ==========================================
def fresh_database(owner_url: str) -> str:
    """An empty ndr_eval database with our schema. Dropped and made again on every run."""
    with psycopg.connect(owner_url, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {EVAL_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {EVAL_DB}")
    url = make_conninfo(owner_url, dbname=EVAL_DB)
    setup_db.apply_sql(url)
    return url


def use_fake_tms(fake: dict[str, Any]) -> None:
    """Point the TMS client at the fake, with a clock that only moves when the client waits, so
    rate limits and retries cost no real time."""
    clock = {"now": 0.0}

    def fake_sleep(seconds: float) -> None:
        clock["now"] += seconds

    tms_client.HTTP = httpx.Client(transport=fake_tms.transport(fake), base_url="http://fake-tms")
    tms_client.SENT_AT, tms_client.BLOCKED_UNTIL = {}, {}
    tms_client.clock, tms_client.sleep = (lambda: clock["now"]), fake_sleep


def settings(gemini: bool) -> str:
    """Read .env, keep Gemini off unless asked, and return the owner login for Postgres."""
    env = {**dotenv_values(ROOT / ".env"), **os.environ}
    owner_url = env.get("TEST_DATABASE_URL")
    if not owner_url:
        sys.exit("Set TEST_DATABASE_URL in .env: a Postgres owner login where ndr_eval may be created (docs/instructions.md).")
    os.environ["KEY_ENCRYPTION_SECRET"] = "used-only-by-the-eval"  # the eval database is thrown away
    os.environ.setdefault("OPS_CONTACT", env.get("OPS_CONTACT") or "the NDR desk")
    if gemini:
        if not env.get("GEMINI_API_KEY") or not env.get("GEMINI_MODEL"):
            sys.exit("--gemini needs GEMINI_API_KEY and GEMINI_MODEL in .env.")
        os.environ["GEMINI_API_KEY"], os.environ["GEMINI_MODEL"] = env["GEMINI_API_KEY"], env["GEMINI_MODEL"]
    else:
        os.environ.pop("GEMINI_API_KEY", None)
        os.environ.pop("GEMINI_MODEL", None)
    return owner_url


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay conversations against the fake TMS and score them.")
    parser.add_argument("files", nargs="*", type=Path, help="JSONL case files. Default: the samples, if present, and the hard cases.")
    parser.add_argument("--gemini", action="store_true", help="let the bot call Gemini, as the app does when GEMINI_API_KEY is set")
    args = parser.parse_args()
    files = args.files or [path for path in (SAMPLES, HARD_CASES) if path.exists()]

    logging.basicConfig(level=logging.ERROR, format="%(levelname)s %(name)s: %(message)s")
    for handler in logging.getLogger().handlers:
        handler.addFilter(safety.mask_log_record)
    owner_url = settings(args.gemini)

    failed = False
    for path in files:
        db.open_pool(fresh_database(owner_url))
        fake = fake_tms.new_fake(today=TODAY)
        use_fake_tms(fake)
        COST_KEYS.clear()
        results = replay(load_cases(path), fake)
        db.close_pool()
        print(report(path.name, results, args.gemini), end="\n\n")
        accuracy = sum(result["passed"] for result in results) / len(results)
        failed |= accuracy < TARGETS.get(path.name, 0.90) or safety_failures(results) > 0
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
