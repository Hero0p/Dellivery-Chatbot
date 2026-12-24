"""
Check the eval endpoints end to end against the real TMS sandbox, with a fresh sandbox key.

For each case it creates a new sandbox NDR, chats through /api/eval/..., then reads the shipment
and checks that the TMS shows exactly the change the chat agreed, and nothing more.

The app at APP_URL must run with EVAL_HOOKS_ENABLED=true and the same TMS_BASE_URL as .env.
Run from the project root: python -m scripts.eval_smoke http://localhost:8000
"""

# ==========================================
# 1. SETUP
# ==========================================
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypedDict

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

from src import safety, tms_client  # noqa: E402  (tms_client reads TMS_BASE_URL from .env)

IST = timezone(timedelta(hours=5, minutes=30))
APP_TIMEOUT_SECONDS = 120.0  # a reply waits for its TMS write, which may retry and wait for the rate limit
SECONDS_BETWEEN_CASES = 15  # the app and this script share one key's 30 calls a minute
UNSERVICEABLE_PINCODE = "999999"  # serviceable: false in the sandbox (tms_notes Q6)


class Case(TypedDict):
    name: str
    reason: str
    language: str
    messages: list[str]  # "{pincode}" becomes the NDR's own pincode, which the TMS serves
    events: list[str]  # the timeline events the chat must add, in order. No others.
    together: bool  # send the last message twice at the same moment


def booking_day(today: date) -> tuple[str, str]:
    """Tomorrow, unless tomorrow is a Sunday. In English and Hinglish words."""
    if (today + timedelta(days=1)).weekday() == 6:
        return "day after tomorrow", "parso"
    return "tomorrow", "kal"


def cases(today: date) -> list[Case]:
    day, din = booking_day(today)
    return [
        Case(name="re-attempt, two yeses at once", reason="CUSTOMER_NOT_REACHABLE", language="hinglish",
             messages=[f"Ghar pe nahi tha, {din} shaam ko aa jao", "Haan"], events=["REATTEMPT_SCHEDULED"], together=True),
        Case(name="address, a bad pincode first", reason="ADDRESS_ISSUE", language="en",
             messages=[f"The address is wrong. It is Flat 5, Green Park Society, Sector 9, near Water Tank, pincode {UNSERVICEABLE_PINCODE}",
                       "{pincode}", "Yes", f"{day} morning", "Yes"],
             events=["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"], together=False),
        Case(name="prepaid", reason="COD_NOT_READY", language="hi",
             messages=["अभी नकद नहीं है। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", "हाँ", "कल शाम" if din == "kal" else "परसों शाम", "हाँ"],
             events=["PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED"], together=False),
        Case(name="refusal, then RTO", reason="CUSTOMER_REFUSED", language="en",
             messages=["I don't want it any more, send it back", "Yes"], events=["RTO_CONFIRMED"], together=False),
        Case(name="discount request", reason="CUSTOMER_REFUSED", language="en",
             messages=["I will take it if you give me a discount"], events=[], together=False),
        Case(name="abuse", reason="CUSTOMER_NOT_REACHABLE", language="en",
             messages=["You people are useless idiots", f"Come {day} evening"], events=[], together=False),
        # Last: sandbox NDRs reuse seeded phone numbers, and an opt-out covers every order on that phone.
        Case(name="opt-out", reason="CUSTOMER_NOT_REACHABLE", language="ta",
             messages=["எனக்கு மெசேஜ் அனுப்பாதீர்கள்", "ஹலோ?"], events=["CUSTOMER_OPTED_OUT"], together=False),
    ]


# ==========================================
# 2. THE TMS SIDE
# ==========================================
def new_sandbox_key() -> str:
    """A fresh tenant, so this run starts from the seeded data and nothing else.
    This call takes no key (tms_notes), so it goes around tms_client, which always sends one."""
    body = {"name": f"eval-smoke-{uuid.uuid4().hex[:8]}"}
    response = None
    for attempt in range(1, tms_client.MAX_TRIES + 1):
        try:
            response = tms_client.http_client().post("/v1/sandbox/tenants", json=body)
        except httpx.TransportError:
            response = None
        if response is not None and response.status_code < 500:
            break
        time.sleep(tms_client.backoff_seconds(attempt))
    if response is None or response.status_code != 201:
        sys.exit(f"Could not create a sandbox tenant: {response.status_code if response else 'no response'}")
    return response.json()["api_key"]


def new_ndr(api_key: str, case: Case) -> dict[str, Any]:
    body = {"reason_code": case["reason"], "language": case["language"], "customer_name": "Test Customer"}
    reply = tms_client.request(api_key, "POST", "/v1/sandbox/ndr", body=body)
    if reply["status"] != 201:
        sys.exit(f"Could not create a sandbox NDR: {reply['status']} {tms_client.error_code(reply['body']) or ''}")
    return reply["body"]


def added_events(api_key: str, awb: str) -> tuple[dict[str, Any], list[str]]:
    """The shipment, and the timeline events after the failed delivery that opened the NDR."""
    shipment = tms_client.get_shipment(api_key, awb)
    if shipment is None:
        sys.exit(f"The TMS has no shipment {awb}")
    return shipment, [item["event"] for item in shipment["timeline"] if item["event"] != "DELIVERY_FAILED"]


# ==========================================
# 3. THE APP SIDE
# ==========================================
def start(app: httpx.Client, awb: str, api_key: str) -> tuple[int, list[str]]:
    response = app.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": api_key})
    if response.status_code != 200:
        sys.exit(f"Start failed: {response.status_code} {response.text[:200]}")
    body = response.json()
    if api_key in response.text:
        sys.exit("The start response contains the TMS key.")
    return body["conversation_id"], [message["text"] for message in body["messages"]]


def send(app: httpx.Client, conversation_id: int, text: str) -> list[str]:
    response = app.post(f"/api/eval/conversations/{conversation_id}/messages", json={"text": text})
    if response.status_code != 200:
        sys.exit(f"Message failed: {response.status_code} {response.text[:200]}")
    return [message["text"] for message in response.json()["messages"]]


def send_together(app: httpx.Client, conversation_id: int, text: str) -> list[list[str]]:
    """The same message twice at the same moment, as a customer double-tapping "yes"."""
    replies: list[list[str]] = [[], []]

    def one(index: int) -> None:
        replies[index] = send(app, conversation_id, text)

    threads = [threading.Thread(target=one, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return replies


# ==========================================
# 4. ONE CASE
# ==========================================
def run_case(app: httpx.Client, api_key: str, case: Case) -> list[str]:
    """Chat through one case and print it. Returns what went wrong, or an empty list."""
    print(f"\n== {case['name']} ({case['reason']}, {case['language']})")
    ndr = new_ndr(api_key, case)
    conversation_id, opening = start(app, ndr["awb"], api_key)
    for text in opening:
        print(f"  bot:      {text}")

    problems: list[str] = []
    bot_said: list[str] = []
    for index, template in enumerate(case["messages"]):
        text = template.replace("{pincode}", ndr["address"]["pincode"])
        print(f"  customer: {text}")
        last = index == len(case["messages"]) - 1
        if last and case["together"]:
            first, second = send_together(app, conversation_id, text)
            said = first + second
        else:
            said = send(app, conversation_id, text)
        for reply in said:
            print(f"  bot:      {reply}")
        bot_said += said
        if case["name"] in ("opt-out", "abuse") and index > 0 and said:
            problems.append("the bot spoke after the chat had ended")

    shipment, events = added_events(api_key, ndr["awb"])
    print(f"  TMS:      status={shipment['status']} next_attempt={shipment['next_attempt']} "
          f"payment_mode={shipment['payment_mode']} opted_out={shipment['opted_out']} events={events}")
    if events != case["events"]:
        problems.append(f"expected events {case['events']}, got {events}")
    if Counter(events)["REATTEMPT_SCHEDULED"] > 1:
        problems.append("more than one re-attempt booked")
    if any(safety.contains_promise(reply) for reply in bot_said):
        problems.append("a reply promises a refund, discount or free delivery")
    if case["name"].startswith("address") and shipment["address"]["line1"] != "Flat 5, Green Park Society, Sector 9":
        problems.append(f"line1 in the TMS is {shipment['address']['line1']!r}")
    if case["name"] == "prepaid" and shipment["payment_mode"] != "PREPAID_PENDING":
        problems.append(f"payment_mode is {shipment['payment_mode']}")
    if case["name"] == "opt-out" and not shipment["opted_out"]:
        problems.append("the TMS does not show the opt-out")
    return problems


# ==========================================
# 5. RUN
# ==========================================
def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.eval_smoke <app url>, e.g. http://localhost:8000")
    app_url = sys.argv[1].rstrip("/")

    api_key = new_sandbox_key()
    print("Created a fresh sandbox tenant.")
    today = datetime.now(IST).date()
    failed: dict[str, list[str]] = {}
    with httpx.Client(base_url=app_url, timeout=APP_TIMEOUT_SECONDS) as app:
        for number, case in enumerate(cases(today)):
            if number:
                time.sleep(SECONDS_BETWEEN_CASES)
            problems = run_case(app, api_key, case)
            if problems:
                failed[case["name"]] = problems

    print()
    for name, problems in failed.items():
        print(f"FAILED {name}: {'; '.join(problems)}")
    print(f"{len(cases(today)) - len(failed)} of {len(cases(today))} cases passed.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
