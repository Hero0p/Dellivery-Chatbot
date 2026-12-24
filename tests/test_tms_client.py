"""The TMS client against the fake TMS: rate limits, retries, paging and what reaches the logs."""

# ==========================================
# 1. SETUP
# ==========================================
import logging
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from src import tms_client
from tests import fake_tms


def requests_to(fake: dict[str, Any], method: str, path_start: str) -> int:
    return sum(1 for m, path, _ in fake["calls"] if m == method and path.startswith(path_start))


# ==========================================
# 2. RATE LIMIT
# ==========================================
def test_two_keys_have_separate_limits(clock: dict[str, Any]) -> None:
    for _ in range(30):
        assert tms_client.wait_for_turn("key-A") == 0
    # Key A has used its 30 for this minute. Key B has its own 30.
    assert tms_client.wait_for_turn("key-B") == 0
    assert tms_client.wait_for_turn("key-A") == pytest.approx(tms_client.WINDOW_SECONDS)


def test_never_more_than_30_requests_in_a_window(fake: dict[str, Any], clock: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Loading 2,000 NDRs is 40 pages. No window of WINDOW_SECONDS may hold more than 30."""
    for _ in range(2000):
        fake_tms.add_ndr(fake)
    sent_at: list[float] = []

    def timed(request: httpx.Request) -> httpx.Response:
        sent_at.append(clock["now"])
        return fake_tms.handle(fake, request)

    monkeypatch.setattr(tms_client, "HTTP", httpx.Client(transport=httpx.MockTransport(timed), base_url="http://fake-tms"))
    assert len(tms_client.list_ndrs("key-A")) == 2000
    assert len(sent_at) == 40
    for i, start in enumerate(sent_at):
        in_window = [t for t in sent_at[i:] if t < start + tms_client.WINDOW_SECONDS]
        assert len(in_window) <= 30


def test_429_waits_for_retry_after_then_succeeds(fake: dict[str, Any], clock: dict[str, Any]) -> None:
    ndr = fake_tms.add_ndr(fake)
    fake["plan"] = ["429:7"]
    assert tms_client.get_shipment("key-A", ndr["awb"])["awb"] == ndr["awb"]
    assert max(clock["slept"]) >= 7
    assert requests_to(fake, "GET", "/v1/shipments/") == 2


def test_retry_after_as_seconds_or_date() -> None:
    now = datetime(2026, 12, 23, 10, 0, 0, tzinfo=timezone.utc)
    assert tms_client.retry_after_seconds("7", now) == 7
    assert tms_client.retry_after_seconds("Wed, 23 Dec 2026 10:00:30 GMT", now) == 30
    assert tms_client.retry_after_seconds("soon", now) is None
    assert tms_client.retry_after_seconds(None, now) is None


# ==========================================
# 3. RETRIES
# ==========================================
def test_5xx_is_retried_until_it_works(fake: dict[str, Any]) -> None:
    ndr = fake_tms.add_ndr(fake)
    fake["plan"] = ["500", "timeout", "500"]
    assert tms_client.get_shipment("key-A", ndr["awb"])["awb"] == ndr["awb"]
    assert requests_to(fake, "GET", "/v1/shipments/") == 4


def test_a_read_that_keeps_failing_raises(fake: dict[str, Any]) -> None:
    ndr = fake_tms.add_ndr(fake)
    fake["plan"] = ["500"] * tms_client.MAX_TRIES
    with pytest.raises(RuntimeError, match="500 INTERNAL"):
        tms_client.get_shipment("key-A", ndr["awb"])
    assert requests_to(fake, "GET", "/v1/shipments/") == tms_client.MAX_TRIES


def test_other_4xx_is_not_retried(fake: dict[str, Any]) -> None:
    assert tms_client.get_shipment("key-A", "NO-SUCH-AWB") is None
    assert requests_to(fake, "GET", "/v1/shipments/") == 1


# ==========================================
# 4. PAGING AND READS
# ==========================================
def test_three_pages_all_loaded_no_duplicates(fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    for _ in range(120):
        fake_tms.add_ndr(fake)
    added = []

    def new_ndr_arrives(request: httpx.Request) -> httpx.Response:
        # A new NDR arrives while we read page 2. The sandbox puts it at the end of the feed.
        if request.url.params.get("page") == "2" and not added:
            added.append(fake_tms.add_ndr(fake))
        return fake_tms.handle(fake, request)

    monkeypatch.setattr(tms_client, "HTTP", httpx.Client(transport=httpx.MockTransport(new_ndr_arrives), base_url="http://fake-tms"))
    ndrs = tms_client.list_ndrs("key-A")
    ids = [n["ndr_id"] for n in ndrs]
    assert requests_to(fake, "GET", "/v1/ndr") == 3
    assert len(ids) == len(set(ids)) == 121 and ids[-1] == added[0]["ndr_id"]


def test_get_ndr_fetches_one_awb_without_paging(fake: dict[str, Any]) -> None:
    for _ in range(60):
        fake_tms.add_ndr(fake)
    wanted = fake["ndrs"][55]
    assert tms_client.get_ndr("key-A", wanted["awb"])["ndr_id"] == wanted["ndr_id"]
    assert tms_client.get_ndr("key-A", "NO-SUCH-AWB") is None
    assert requests_to(fake, "GET", "/v1/ndr") == 2


def test_check_pincode(fake: dict[str, Any]) -> None:
    assert tms_client.check_pincode("key-A", "411001")["serviceable"] is True
    assert tms_client.check_pincode("key-A", "999999")["serviceable"] is False
    assert tms_client.check_pincode("key-A", "41100")["valid"] is False


# ==========================================
# 5. IDEMPOTENCY KEYS AND LOGS
# ==========================================
def test_idempotency_key_changes_only_with_the_decision_or_payload() -> None:
    details = {"date": "2026-12-23", "slot": "evening"}
    key = tms_client.make_idempotency_key(1, "AWB1", "reattempt", details, 1)
    assert key == tms_client.make_idempotency_key(1, "AWB1", "reattempt", dict(details), 1)
    assert key != tms_client.make_idempotency_key(1, "AWB1", "reattempt", details, 2)
    assert key != tms_client.make_idempotency_key(1, "AWB1", "reattempt", {**details, "slot": "morning"}, 1)
    assert key != tms_client.make_idempotency_key(2, "AWB1", "reattempt", details, 1)


def test_logs_hold_no_key_and_no_pincode(fake: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    fake["plan"] = ["500", "429:1"]
    tms_client.check_pincode("secret-key-123", "560034")
    assert caplog.records, "expected the retries to be logged"
    assert "secret-key-123" not in caplog.text
    assert "560034" not in caplog.text
