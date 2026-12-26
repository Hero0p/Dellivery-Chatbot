"""scripts/scan_logs.py: what it must find in a log, and the ordinary lines it must let through."""

# ==========================================
# 1. SETUP
# ==========================================
from scripts import scan_logs

CLEAN = [
    "2026-12-26 21:44:01,123 INFO src.main: Started. Eval hooks are on. Polling is off, because TMS_API_KEY is not set",
    '2026-12-26 21:44:02,456 INFO uvicorn.access: 127.0.0.1:52344 - "POST /api/eval/conversations/12/messages HTTP/1.1" 200',
    "2026-12-26 21:44:03,789 WARNING src.conversation: Conversation 12: TMS refused address: NOT_SERVICEABLE",
    "2026-12-26 21:44:04,000 WARNING src.extract: Gemini failed for <phone> near <address>, using the keyword fallback",
]


# ==========================================
# 2. TESTS
# ==========================================
def test_ordinary_log_lines_pass() -> None:
    assert scan_logs.scan(CLEAN, ["a-long-secret-value"]) == []


def test_phone_numbers_addresses_customer_text_and_keys_are_found() -> None:
    lines = [
        "customer 9876543210 said hi",
        "call +91-9876543210",
        "new address Flat 12, Lake View, pincode 411014",
        "message: நாளை மாலை",
        "header x-api-key: a-long-secret-value",
    ]
    kinds = {kind for _, kind in scan_logs.scan(lines, ["a-long-secret-value"])}
    assert kinds == {"phone number", "pincode", "address", "Hindi or Tamil text", "key or password"}
    assert [number for number, kind in scan_logs.scan(lines, []) if kind == "phone number"] == [1, 2]
