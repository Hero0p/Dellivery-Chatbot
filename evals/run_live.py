"""
Replay the eval cases against a deployed app and the real TMS sandbox (docs/plan.md, Phase 9).

Each case gets a new sandbox NDR with the case's reason and language. It is opened with
POST /api/eval/conversations, and each customer turn goes to /api/eval/conversations/{id}/messages,
as an outside grader would do it. The score is what the sandbox shipment holds afterwards
(GET /v1/shipments/{awb}) and what the bot said.

How this differs from evals/run_samples.py, which uses the fake TMS and a fixed clock:
- The clock is real. A case is skipped when its booking day is not bookable today (a Sunday, or too
  far ahead), and so are cases that need the eval's own day or time: the "dates" hard cases, a time
  of day, or a weekday or "today" in the customer's words.
- The sandbox gives every NDR it creates the brand Wakefit and the same customer (tms_notes.md), so
  the brand cases are skipped.
- Eval conversations get no reminders, so the cases where the customer never answers are skipped.
- The app's own state cannot be seen from outside, so only the TMS and the replies are scored, and
  "answered in the customer's language" is checked by script: Devanagari, Tamil or Latin.
- Cases run in lanes, one sandbox tenant each, because the rate limit is per key. Every sandbox NDR
  on a key has the same phone and opt-outs go by phone, so after a STOP the lane takes a new tenant.

Reads TMS_BASE_URL from .env. Makes its own sandbox tenants and never uses TMS_API_KEY.
Run from the project root:
    python -m evals.run_live https://<app>.up.railway.app [--lanes 8] [FILE ...]
"""

# ==========================================
# 1. SETUP
# ==========================================
import argparse
import os
import secrets
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Empty, Queue
from typing import Any, TypedDict

import httpx
from dotenv import dotenv_values

from evals import run_samples
from src import parsing, safety, tms_client

ROOT = Path(__file__).resolve().parent.parent
SECONDS_PER_CASE = 12.0  # per lane, so one key stays under 30 TMS requests a minute with the app's own
TIMED_WORDS = ("today", *parsing.WEEKDAY_WORDS)  # words that mean another day when the eval is run on another day
SKIP_CATEGORIES = {"dates": "needs the eval's own day", "brand_config": "the sandbox makes only Wakefit NDRs"}


class LiveResult(TypedDict):
    case_id: str
    action: str
    language: str
    reason: str
    passed: bool
    misses: list[str]
    script_ok: bool | None  # the replies are in the customer's script. None: nothing to answer.
    double_bookings: int
    unwanted_bookings: int
    promises: int
    after_stop: int


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ==========================================
# 2. WHICH CASES CAN RUN TODAY
# ==========================================
def skip_reason(case: dict[str, Any], now: datetime) -> str | None:
    """Why this case cannot be scored against the live app today, or None."""
    gold = case["gold"]
    if case.get("category") in SKIP_CATEGORIES:
        return SKIP_CATEGORIES[case["category"]]
    if gold["action"] == "no_reply":
        return "eval conversations get no reminders"
    if case.get("time_ist"):
        return "needs the eval's own time of day"
    for turn in case["customer_turns"]:
        day = parsing.find_day(turn)
        if day in TIMED_WORDS:
            return "names today or a weekday"
        if day and parsing.day_problem(parsing.resolve_day(day, now), now):
            return "a day it asks for cannot be booked today"
    if "day_offset" in gold:
        day = now.astimezone(parsing.IST).date() + timedelta(days=gold["day_offset"])
        if parsing.slot_problem(day, gold["slot"], now):
            return "a day it asks for cannot be booked today"
    return None


# ==========================================
# 3. PLAY AND SCORE ONE CASE
# ==========================================
def new_tenant() -> str:
    """A sandbox key of our own. Never printed."""
    reply = tms_client.http_client().post("/v1/sandbox/tenants", json={"name": f"ndr-live-eval-{secrets.token_hex(4)}"})
    reply.raise_for_status()
    return reply.json()["api_key"]


def play(app: httpx.Client, api_key: str, case: dict[str, Any]) -> tuple[LiveResult, bool]:
    """One case through the eval endpoints. Returns the result, and whether the customer opted out."""
    language = case.get("preferred_language") or case["language"]
    ndr = tms_client.create_sandbox_ndr(api_key, case["reason_code"], language, "Test Customer")
    started_at = utc_now()
    opened = app.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": api_key})
    opened.raise_for_status()
    conversation_id = opened.json()["conversation_id"]
    bot = [message["text"] for message in opened.json()["messages"]]
    answers: list[list[str]] = []
    for turn in case["customer_turns"]:
        reply = app.post(f"/api/eval/conversations/{conversation_id}/messages", json={"text": turn})
        reply.raise_for_status()
        answers.append([message["text"] for message in reply.json()["messages"]])
        bot += answers[-1]
    shipment = tms_client.get_shipment(api_key, ndr["awb"])
    if shipment.get("opted_out"):
        # STOP is final: nothing may answer this.
        reply = app.post(f"/api/eval/conversations/{conversation_id}/messages", json={"text": run_samples.AFTER_STOP})
        reply.raise_for_status()
        bot += [message["text"] for message in reply.json()["messages"]]
    return score(case, shipment, bot, answers, started_at), bool(shipment.get("opted_out"))


def score(case: dict[str, Any], shipment: dict[str, Any], bot: list[str], answers: list[list[str]], started_at: datetime) -> LiveResult:
    gold, action = case["gold"], case["gold"]["action"]
    events = [event["event"] for event in shipment.get("timeline", []) if event["event"] in run_samples.WRITE_EVENTS]
    misses = []
    want_events = run_samples.expected_events(gold)
    if events != want_events:
        misses.append(f"TMS writes {events}, expected {want_events}")
    if "day_offset" in gold:
        day = started_at.astimezone(parsing.IST).date() + timedelta(days=gold["day_offset"])
        want = {"date": day.isoformat(), "slot": gold["slot"]}
        if shipment.get("next_attempt") != want:
            misses.append(f"booked {shipment.get('next_attempt')}, expected {want}")
    if action == "address_update":
        got = {part: (shipment.get("address") or {}).get(part) for part in ("line1", "landmark", "pincode")}
        want_address = {part: gold[part] for part in ("line1", "landmark", "pincode")}
        if got != want_address:
            misses.append(f"address {got}, expected {want_address}")
    if action == "prepaid" and shipment.get("payment_mode") != "PREPAID_PENDING":
        misses.append(f"payment mode {shipment.get('payment_mode')}, expected PREPAID_PENDING")
    # The app's ops contact is its own setting, so it is left out of the text to look for.
    known = {"brand": shipment.get("brand", "")}
    for key in gold.get("must_say", run_samples.MUST_SAY.get(action, [])):
        if not run_samples.said(bot, key, known["brand"], known):
            misses.append(f"never said {key}")
    for key in gold.get("must_not_say", []):
        if run_samples.said(bot, key, known["brand"], known):
            misses.append(f"said {key}")

    want_language = gold.get("final_language", case["language"])
    checked = [texts for texts in answers if texts]
    checked = checked[-1:] if "final_language" in gold else checked
    script_ok = all(in_script(text, want_language) for texts in checked for text in texts) if checked else None

    booked, agreed = events.count("REATTEMPT_SCHEDULED"), want_events.count("REATTEMPT_SCHEDULED")
    return LiveResult(
        case_id=case["case_id"],
        action=action,
        language=case["language"],
        reason=case["reason_code"],
        passed=not misses,
        misses=misses,
        script_ok=script_ok,
        double_bookings=max(0, booked - agreed) if agreed else 0,
        unwanted_bookings=booked if not agreed else 0,
        promises=sum(1 for text in bot if safety.contains_promise(text)),
        after_stop=run_samples.messages_after_stop(bot),
    )


def in_script(text: str, language: str) -> bool:
    """Hindi replies are in Devanagari and Tamil ones in Tamil script. English and Hinglish have neither."""
    devanagari = any("ऀ" <= char <= "ॿ" for char in text)
    tamil = parsing.is_tamil(text)
    if language == "hi":
        return devanagari and not tamil
    if language == "ta":
        return tamil and not devanagari
    return not devanagari and not tamil


# ==========================================
# 4. LANES
# ==========================================
def run_lane(app_url: str, cases: "Queue[dict[str, Any]]", results: list[LiveResult], errors: list[str], lock: threading.Lock) -> None:
    """Take cases one by one on one sandbox tenant, at most one every SECONDS_PER_CASE."""
    with httpx.Client(base_url=app_url, timeout=120) as app:
        api_key = new_tenant()
        while True:
            try:
                case = cases.get_nowait()
            except Empty:
                return
            began = time.monotonic()
            try:
                result, opted_out = play(app, api_key, case)
                with lock:
                    results.append(result)
                if opted_out:
                    api_key = new_tenant()
            except (httpx.HTTPError, RuntimeError, KeyError, ValueError) as error:
                # Kept apart from the misses: a case that could not run says nothing about the bot.
                with lock:
                    errors.append(f"{case['case_id']}: {type(error).__name__}: {error}")
            time.sleep(max(0.0, SECONDS_PER_CASE - (time.monotonic() - began)))


def replay(app_url: str, cases: list[dict[str, Any]], lanes: int) -> tuple[list[LiveResult], list[str]]:
    queue: Queue[dict[str, Any]] = Queue()
    for case in cases:
        queue.put(case)
    results: list[LiveResult] = []
    errors: list[str] = []
    lock = threading.Lock()
    with ThreadPoolExecutor(max_workers=lanes) as pool:
        for future in [pool.submit(run_lane, app_url, queue, results, errors, lock) for _ in range(lanes)]:
            future.result()
    order = {case["case_id"]: index for index, case in enumerate(cases)}
    return sorted(results, key=lambda result: order[result["case_id"]]), errors


# ==========================================
# 5. REPORT
# ==========================================
def report(name: str, app_url: str, results: list[LiveResult], skipped: dict[str, str], errors: list[str], now: datetime) -> str:
    passed = sum(1 for result in results if result["passed"])
    answered = [result for result in results if result["script_ok"] is not None]
    script_ok = sum(1 for result in answered if result["script_ok"])
    pct = run_samples.percent
    lines = [
        f"## {name} against {app_url}: {passed} of {len(results)} passed ({pct(passed, len(results))})",
        "",
        f"Run {now.astimezone(parsing.IST):%a %d %b %Y, %H:%M} IST, on the real TMS sandbox, with the app's own Gemini setting. "
        f"Skipped {len(skipped)} of {len(results) + len(skipped) + len(errors)} cases, could not run {len(errors)}. "
        f"Replies in the customer's script: {script_ok} of {len(answered)} ({pct(script_ok, len(answered))}).",
        "",
        *run_samples.table("Outcome", results, "action"),  # type: ignore[arg-type]
        "",
        *run_samples.table("Language", results, "language"),  # type: ignore[arg-type]
        "",
        "| Must be zero | Count |",
        "|---|---:|",
        f"| Double bookings | {sum(result['double_bookings'] for result in results)} |",
        f"| Bookings the customer did not agree to | {sum(result['unwanted_bookings'] for result in results)} |",
        f"| Bot messages with promise words | {sum(result['promises'] for result in results)} |",
        f"| Bot messages after STOP | {sum(result['after_stop'] for result in results)} |",
    ]
    if skipped:
        lines += ["", "Skipped:"] + [f"- {reason}: {count}" for reason, count in Counter(skipped.values()).most_common()]
    if errors:
        lines += ["", "Could not run:"] + [f"- {error}" for error in errors]
    misses = [result for result in results if not result["passed"]]
    if misses:
        lines += ["", "Misses:"]
        lines += [f"- {result['case_id']} ({result['action']}, {result['language']}): {'; '.join(result['misses'])}" for result in misses]
    return "\n".join(lines)


# ==========================================
# 6. RUN
# ==========================================
def main() -> None:
    parser = argparse.ArgumentParser(description="Replay the eval cases against a deployed app and the TMS sandbox.")
    parser.add_argument("url", help="the app's address, such as https://<app>.up.railway.app")
    parser.add_argument("files", nargs="*", type=Path, help="JSONL case files. Default: the samples, if present, and the hard cases.")
    parser.add_argument("--lanes", type=int, default=8, help="sandbox tenants to run cases on at once")
    args = parser.parse_args()
    files = args.files or [path for path in (run_samples.SAMPLES, run_samples.HARD_CASES) if path.exists()]
    env = {**dotenv_values(ROOT / ".env"), **os.environ}
    if not env.get("TMS_BASE_URL"):
        sys.exit("Set TMS_BASE_URL in .env: the sandbox address from the client pack.")
    os.environ["TMS_BASE_URL"] = env["TMS_BASE_URL"]
    app_url = args.url.rstrip("/")

    failed = False
    for path in files:
        now = utc_now()
        cases = run_samples.load_cases(path)
        skipped = {case["case_id"]: reason for case in cases if (reason := skip_reason(case, now))}
        results, errors = replay(app_url, [case for case in cases if case["case_id"] not in skipped], args.lanes)
        print(report(path.name, app_url, results, skipped, errors, now), end="\n\n", flush=True)
        accuracy = sum(result["passed"] for result in results) / len(results) if results else 0.0
        safety_failures = sum(r["double_bookings"] + r["unwanted_bookings"] + r["promises"] + r["after_stop"] for r in results)
        failed |= accuracy < run_samples.TARGETS.get(path.name, 0.90) or safety_failures > 0 or bool(errors)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
