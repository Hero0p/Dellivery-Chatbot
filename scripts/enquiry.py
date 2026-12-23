"""
Ask the TMS sandbox the 10 questions in docs/plan.md (Phase 0) and print its answers.
"""

# ==========================================
# 1. SETUP
# ==========================================
import os
import random
import sys
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
TMS_BASE_URL = os.environ.get("TMS_BASE_URL", "").rstrip("/")
TMS_API_KEY = os.environ.get("TMS_API_KEY", "")
if not TMS_BASE_URL or not TMS_API_KEY:
    sys.exit("Set TMS_BASE_URL and TMS_API_KEY in .env first.")

IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving
SECONDS_BETWEEN_CALLS = 2.1  # keeps us under 30 calls a minute
MAX_TRIES = 5
UNSERVICEABLE_PINCODE = "999999"  # returned serviceable: false on 2026-12-22


# ==========================================
# 2. ONE TMS CALL
# ==========================================
def call(
    client: httpx.Client,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    key: str | None = None,
) -> httpx.Response | None:
    """Call the TMS. Retry 5xx, 429 and network errors, always with the same idempotency key."""
    headers = {"Idempotency-Key": key} if key else {}
    response = None
    for attempt in range(1, MAX_TRIES + 1):
        time.sleep(SECONDS_BETWEEN_CALLS)
        try:
            response = client.request(method, path, json=body, params=params, headers=headers)
        except httpx.TransportError as error:
            print(f"    {type(error).__name__}, retrying")
            time.sleep(2**attempt + random.random())
            continue
        if response.status_code == 429 or response.status_code >= 500:
            retry_after = response.headers.get("retry-after", "")
            print(f"    {response.status_code} (Retry-After: {retry_after or 'none'}), retrying")
            time.sleep(float(retry_after) if retry_after.isdigit() else 2**attempt + random.random())
            continue
        return response
    return response


# ==========================================
# 3. HELPERS
# ==========================================
def show(response: httpx.Response | None) -> str:
    """Status, replay flag and the start of the body, for one printed line."""
    if response is None:
        return "no response"
    replay = " [idempotent-replay]" if response.headers.get("idempotent-replay") else ""
    return f"{response.status_code}{replay} {response.text[:200]}"


def new_key() -> str:
    return f"enquiry-{uuid.uuid4().hex}"


def create_ndr(client: httpx.Client, reason_code: str) -> dict[str, Any] | None:
    """A fresh NDR for one question, so questions never touch each other's shipments."""
    body = {"reason_code": reason_code, "language": "en", "customer_name": "Test Customer"}
    response = call(client, "POST", "/v1/sandbox/ndr", body=body)
    if response is None or response.status_code != 201:
        print(f"  could not create an NDR: {show(response)}")
        return None
    return response.json()


def shipment(client: httpx.Client, awb: str) -> str:
    """The shipment fields that answer our questions, without customer details."""
    response = call(client, "GET", f"/v1/shipments/{awb}")
    if response is None or response.status_code != 200:
        return show(response)
    data = response.json()
    events = ", ".join(f"{item['event']}({item['detail']})" for item in data["timeline"])
    return (
        f"status={data['status']} payment_mode={data['payment_mode']} "
        f"next_attempt={data['next_attempt']} opted_out={data['opted_out']} timeline=[{events}]"
    )


def reattempt(client: httpx.Client, awb: str, day: date, slot: str, key: str | None = None) -> httpx.Response | None:
    body = {"date": day.isoformat(), "slot": slot, "note": "test"}
    return call(client, "POST", f"/v1/shipments/{awb}/reattempt", body=body, key=key or new_key())


# ==========================================
# 4. THE QUESTIONS
# ==========================================
def ask_page_size(client: httpx.Client) -> list[dict[str, Any]]:
    """Q10. Returns the first page, which Q8 uses to find a shared phone number."""
    print("\nQ10. Can per_page go above 50?")
    rows: list[dict[str, Any]] = []
    for per_page in (50, 100):
        response = call(client, "GET", "/v1/ndr", params={"status": "open", "per_page": per_page})
        if response is None or response.status_code != 200:
            print(f"  asked for {per_page}: {show(response)}")
            continue
        page = response.json()
        rows = page["data"]
        print(f"  asked for {per_page}: got {len(rows)} rows, per_page={page['per_page']}, next_page={page['next_page']}")
    return rows


def ask_pincodes(client: httpx.Client) -> None:
    print("\nQ6. What does an unserviceable pincode return?")
    for pincode in ("400013", UNSERVICEABLE_PINCODE, "40001"):
        print(f"  {pincode}: {show(call(client, 'GET', '/v1/pincodes/' + pincode))}")
    ndr = create_ndr(client, "ADDRESS_ISSUE")
    if ndr:
        address = {"line1": "Flat 1, Sector 4", "landmark": "City Park", "city": ndr["address"]["city"], "pincode": UNSERVICEABLE_PINCODE}
        response = call(client, "POST", f"/v1/shipments/{ndr['awb']}/address", body=address, key=new_key())
        print(f"  address write with {UNSERVICEABLE_PINCODE}: {show(response)}")


def ask_side_effects(client: httpx.Client) -> None:
    print("\nQ1. Does an address update also schedule a re-attempt?")
    ndr = create_ndr(client, "ADDRESS_ISSUE")
    if ndr:
        address = {**ndr["address"], "line1": "Flat 12, Sector 4", "landmark": "City Park"}
        response = call(client, "POST", f"/v1/shipments/{ndr['awb']}/address", body=address, key=new_key())
        print(f"  address write: {show(response)}")
        print(f"  shipment after: {shipment(client, ndr['awb'])}")

    print("\nQ2. Does a switch to prepaid also schedule one?")
    ndr = create_ndr(client, "COD_NOT_READY")
    if ndr:
        response = call(client, "POST", f"/v1/shipments/{ndr['awb']}/payment-mode", body={"mode": "prepaid"}, key=new_key())
        print(f"  prepaid write: {show(response)}")
        print(f"  shipment after: {shipment(client, ndr['awb'])}")


def ask_idempotency(client: httpx.Client, day: date) -> None:
    """Q3, Q4 and Q5 on one shipment."""
    print(f"\nQ3-Q5. Idempotency keys and a second re-attempt, for {day}")
    ndr = create_ndr(client, "FUTURE_DELIVERY_REQUESTED")
    if not ndr:
        return
    key = new_key()
    print(f"  Q4 morning, key A:         {show(reattempt(client, ndr['awb'], day, 'morning', key))}")
    print(f"  Q4 morning, key A again:   {show(reattempt(client, ndr['awb'], day, 'morning', key))}")
    print(f"  Q5 evening, key A:         {show(reattempt(client, ndr['awb'], day, 'evening', key))}")
    print(f"  Q3 evening, new key B:     {show(reattempt(client, ndr['awb'], day, 'evening'))}")
    print(f"  shipment after: {shipment(client, ndr['awb'])}")


def ask_date_rules(client: httpx.Client, today: date) -> None:
    print("\nQ7. What do Sunday and 4-days-ahead return?")
    ndr = create_ndr(client, "CUSTOMER_NOT_REACHABLE")
    if not ndr:
        return
    sunday = today + timedelta(days=(6 - today.weekday()) % 7)
    four_ahead = today + timedelta(days=4)
    print(f"  Sunday {sunday} (today+{(sunday - today).days}): {show(reattempt(client, ndr['awb'], sunday, 'morning'))}")
    print(f"  today+4 {four_ahead}: {show(reattempt(client, ndr['awb'], four_ahead, 'morning'))}")
    # Last, because it may succeed and book.
    now = datetime.now(IST)
    print(f"  today morning, at {now:%H:%M} IST: {show(reattempt(client, ndr['awb'], today, 'morning'))}")


def ask_terminal_states(client: httpx.Client, day: date, first_page: list[dict[str, Any]]) -> None:
    print("\nQ8. Are writes allowed after RTO or opt-out?")
    ndr = create_ndr(client, "CUSTOMER_REFUSED")
    if ndr:
        response = call(client, "POST", f"/v1/shipments/{ndr['awb']}/rto", body={"reason": "test"}, key=new_key())
        print(f"  rto: {show(response)}")
        print(f"  re-attempt after rto: {show(reattempt(client, ndr['awb'], day, 'morning'))}")

    ndr = create_ndr(client, "CUSTOMER_NOT_REACHABLE")
    if not ndr:
        return
    response = call(client, "POST", f"/v1/shipments/{ndr['awb']}/opt-out", body={}, key=new_key())
    print(f"  opt-out: {show(response)}")
    print(f"  re-attempt after opt-out: {show(reattempt(client, ndr['awb'], day, 'morning'))}")
    # Sandbox NDRs reuse seeded customers, so a seeded shipment may share this phone.
    # Its opted_out flag shows whether the TMS scopes opt-out by AWB or by phone.
    phone = ndr["customer"]["phone"]
    twin = next((row for row in first_page if row["customer"]["phone"] == phone), None)
    if twin:
        print(f"  other shipment, same phone: {shipment(client, twin['awb'])}")
    else:
        print("  no seeded shipment on page 1 shares this phone, so the scope is untested")


# ==========================================
# 5. RUN
# ==========================================
def main() -> None:
    today = datetime.now(IST).date()
    day = today + timedelta(days=1)
    if day.weekday() == 6:  # never book a Sunday
        day += timedelta(days=1)
    print(f"Today in IST: {today} ({today:%A})")

    headers = {"Authorization": f"Bearer {TMS_API_KEY}"}
    with httpx.Client(base_url=TMS_BASE_URL, headers=headers, timeout=30) as client:
        first_page = ask_page_size(client)
        ask_pincodes(client)
        ask_side_effects(client)
        ask_idempotency(client, day)
        ask_date_rules(client, today)
        ask_terminal_states(client, day, first_page)


if __name__ == "__main__":
    main()
