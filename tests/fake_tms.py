"""A fake Dellivery TMS for tests. It answers like the sandbox does (docs/tms_notes.md), and
it can be told to fail: a 500, a 429 with Retry-After, a timeout, or a write that is applied
and then has its response lost.

Plan failures by adding to fake["plan"]. Each request takes the next one:
    "500"            answer 500 INTERNAL
    "429:7"          answer 429 with Retry-After: 7
    "timeout"        no answer, nothing applied
    "lose_response"  apply the request, then no answer
"""

# ==========================================
# 1. SETUP
# ==========================================
import copy
import json
import re
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

IST = timezone(timedelta(hours=5, minutes=30))
# Every valid pincode the sandbox said is not serviceable when we checked (tms_notes.md Q6). The
# sandbox serves a list of pincodes, not whole cities, so a real-looking one may be refused.
UNSERVICEABLE = {
    "000000", "999999", "123456", "110001", "226001", "302001", "302004", "411001", "560001", "560002",
    "600001", "641001", "641002", "641004", "800001",
    *(f"6250{n:02d}" for n in (1, 2, 3, 7, 9, 10, 11, 14, 16, 17, 18, 19, 20, 21, 22)),  # Madurai: none served
}


def new_fake(ndr_count: int = 0, today: date | None = None) -> dict[str, Any]:
    fake: dict[str, Any] = {
        "today": today or datetime.now(IST).date(),
        "ndrs": [],  # oldest first, like the real feed: a new NDR goes at the end (tms_notes.md)
        "shipments": {},  # awb -> shipment
        "saved_replies": {},  # idempotency key -> (status, body)
        "plan": [],
        "calls": [],  # (method, path, idempotency key) for every request that arrived
        "next_id": 1,
        # One request at a time, as if the TMS deduplicated keys atomically. Assumed: not tested on the sandbox.
        "lock": threading.Lock(),
    }
    for _ in range(ndr_count):
        add_ndr(fake)
    return fake


def add_ndr(
    fake: dict[str, Any],
    reason: str = "CUSTOMER_NOT_REACHABLE",
    language: str | None = None,
    city: str = "Pune",
    attempted_at: str = "2026-12-22T03:00:00Z",
) -> dict[str, Any]:
    """A new open NDR and its shipment, at the end of the feed, where the sandbox puts a new one."""
    n = fake["next_id"]
    fake["next_id"] += 1
    awb = f"FAKE{n:06d}"
    ndr = {
        "ndr_id": f"NDR{n:06d}",
        "awb": awb,
        "brand": "boAt",
        "reason_code": reason,
        "courier_remark": "",
        "attempt_no": 1,
        "attempted_at": attempted_at,
        "payment_mode": "COD",
        "cod_amount": 999,
        "customer": {"name": "Test Customer", "phone": f"90000{n:05d}", "preferred_language": language},
        "address": {"line1": "Flat 1, Test Road", "city": city, "pincode": "411001"},
        "items": [{"sku": "SKU1", "name": "Earbuds", "qty": 1}],
    }
    fake["ndrs"].append(ndr)
    fake["shipments"][awb] = {
        "awb": awb,
        "brand": "boAt",
        "status": "NDR",
        "payment_mode": "COD",
        "cod_amount": 999,
        "address": {**ndr["address"], "landmark": None},
        "next_attempt": None,
        "opted_out": False,
        "payment_link": None,
        "timeline": [{"at": attempted_at, "event": "DELIVERY_FAILED", "detail": reason}],
    }
    return ndr


def transport(fake: dict[str, Any]) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: handle(fake, request))


def bookings(fake: dict[str, Any], awb: str) -> int:
    """How many re-attempts the TMS booked for this AWB."""
    return sum(1 for e in fake["shipments"][awb]["timeline"] if e["event"] == "REATTEMPT_SCHEDULED")


# ==========================================
# 2. ONE REQUEST
# ==========================================
def handle(fake: dict[str, Any], request: httpx.Request) -> httpx.Response:
    with fake["lock"]:
        return handle_one(fake, request)


def handle_one(fake: dict[str, Any], request: httpx.Request) -> httpx.Response:
    fake["calls"].append((request.method, request.url.path, request.headers.get("idempotency-key")))
    planned = fake["plan"].pop(0) if fake["plan"] else None
    if planned == "500":
        return error(500, "INTERNAL", "Upstream timeout")
    if planned == "timeout":
        raise httpx.ReadTimeout("timed out", request=request)
    if planned and planned.startswith("429"):
        return httpx.Response(429, headers={"Retry-After": planned.split(":")[1]}, json={"error": {"code": "RATE_LIMITED", "message": "Too many requests"}})

    response = route(fake, request)
    if planned == "lose_response":
        raise httpx.ReadTimeout("applied, but the response was lost", request=request)
    return response


def route(fake: dict[str, Any], request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.method == "GET" and path == "/v1/ndr":
        return feed(fake, request.url.params)
    if request.method == "GET" and (match := re.fullmatch(r"/v1/shipments/([^/]+)", path)):
        shipment = fake["shipments"].get(match[1])
        return httpx.Response(200, json=shipment) if shipment else error(404, "NOT_FOUND", "No such shipment")
    if request.method == "GET" and (match := re.fullmatch(r"/v1/pincodes/([^/]+)", path)):
        pincode = match[1]
        valid = len(pincode) == 6 and pincode.isdigit()
        return httpx.Response(200, json={"pincode": pincode, "valid": valid, "serviceable": valid and pincode not in UNSERVICEABLE})
    if request.method == "POST" and (match := re.fullmatch(r"/v1/shipments/([^/]+)/([a-z-]+)", path)):
        return write(fake, request, match[1], match[2])
    if request.method == "POST" and path == "/v1/sandbox/tenants":
        # The fake has one set of NDRs for every key, so a new tenant only gets a new key.
        fake["next_id"] += 1
        return httpx.Response(201, json={"tenant_id": f"T{fake['next_id']}", "api_key": f"sandbox-key-{fake['next_id']}", "ndr_events": 0})
    if request.method == "POST" and path == "/v1/sandbox/ndr":
        body = json.loads(request.content or b"{}")
        ndr = add_ndr(fake, reason=body["reason_code"], language=body["language"])
        ndr["customer"]["name"] = body["customer_name"]
        return httpx.Response(201, json=ndr)
    return error(404, "NOT_FOUND", "No such route")


def error(status: int, code: str, message: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}})


# ==========================================
# 3. READS
# ==========================================
def feed(fake: dict[str, Any], params: httpx.QueryParams) -> httpx.Response:
    if "awb" in params:
        rows = [n for n in fake["ndrs"] if n["awb"] == params["awb"]]
        return httpx.Response(200, json={"data": rows, "page": 1, "per_page": 50, "total": len(rows), "next_page": None})

    closed_statuses = ("REATTEMPT_SCHEDULED", "RTO_CONFIRMED")
    want_closed = params.get("status") == "closed"
    rows = [n for n in fake["ndrs"] if (fake["shipments"][n["awb"]]["status"] in closed_statuses) == want_closed]
    page = int(params.get("page", 1))
    per_page = min(int(params.get("per_page", 50)), 50)  # capped at 50, without an error (Q10)
    start = (page - 1) * per_page
    next_page = page + 1 if start + per_page < len(rows) else None
    return httpx.Response(
        200, json={"data": rows[start : start + per_page], "page": page, "per_page": per_page, "total": len(rows), "next_page": next_page}
    )


# ==========================================
# 4. WRITES
# ==========================================
def write(fake: dict[str, Any], request: httpx.Request, awb: str, action: str) -> httpx.Response:
    """Same key: the first answer again with idempotent-replay, even for a new payload (Q4, Q5)."""
    key = request.headers.get("idempotency-key")
    if key and key in fake["saved_replies"]:
        status, body = fake["saved_replies"][key]
        return httpx.Response(status, json=body, headers={"idempotent-replay": "true"})
    status, body = apply_write(fake, awb, action, json.loads(request.content or b"{}"))
    if key:
        fake["saved_replies"][key] = (status, body)
    return httpx.Response(status, json=body)


def apply_write(fake: dict[str, Any], awb: str, action: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    shipment = fake["shipments"].get(awb)
    if shipment is None:
        return 404, {"error": {"code": "NOT_FOUND", "message": "No such shipment"}}
    today = fake["today"]

    if action == "reattempt":
        if shipment["opted_out"]:
            return 409, {"error": {"code": "OPTED_OUT", "message": "Customer opted out of messages"}}
        try:
            day = date.fromisoformat(body.get("date", ""))
        except ValueError:
            day = None
        if day is None or not today <= day <= today + timedelta(days=3):
            return 422, {"error": {"code": "BAD_DATE", "message": f"date must be between {today} and {today + timedelta(days=3)}"}}
        if day.weekday() == 6:
            return 422, {"error": {"code": "SUNDAY", "message": "No deliveries on Sunday"}}
        if body.get("slot") not in ("morning", "afternoon", "evening"):
            return 422, {"error": {"code": "BAD_SLOT", "message": "slot must be morning, afternoon or evening"}}
        shipment["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
        shipment["status"] = "REATTEMPT_SCHEDULED"
        log_event(shipment, "REATTEMPT_SCHEDULED", f"{body['date']} {body['slot']}: {body.get('note', '')}")
    elif action == "address":
        if body.get("pincode") in UNSERVICEABLE:
            return 422, {"error": {"code": "NOT_SERVICEABLE", "message": "We do not deliver to this pincode"}}
        shipment["address"] = {k: body.get(k) for k in ("line1", "landmark", "city", "pincode")}
        log_event(shipment, "ADDRESS_UPDATED", f"{body.get('line1')}, {body.get('pincode')}")
    elif action == "payment-mode":
        shipment["payment_mode"] = "PREPAID_PENDING"
        shipment["payment_link"] = f"https://pay.example/{awb}"
        log_event(shipment, "PAYMENT_LINK_SENT", shipment["payment_link"])
    elif action == "rto":
        shipment["status"] = "RTO_CONFIRMED"
        log_event(shipment, "RTO_CONFIRMED", body.get("reason", ""))
    elif action == "opt-out":
        shipment["opted_out"] = True
        log_event(shipment, "CUSTOMER_OPTED_OUT", "")
    else:
        return 404, {"error": {"code": "NOT_FOUND", "message": "No such route"}}

    # A copy, so a saved reply keeps showing the outcome of its own write.
    return 200, copy.deepcopy({k: shipment[k] for k in ("awb", "status", "next_attempt", "address", "payment_mode", "payment_link", "opted_out")})


def log_event(shipment: dict[str, Any], event: str, detail: str) -> None:
    shipment["timeline"].append({"at": datetime.now(timezone.utc).isoformat(), "event": event, "detail": detail})
