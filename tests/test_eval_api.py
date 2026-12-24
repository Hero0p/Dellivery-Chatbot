"""The eval endpoints, exactly as CLAUDE.md defines them, against the fake TMS."""

# ==========================================
# 1. SETUP
# ==========================================
import logging
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from src import conversation, main
from tests import fake_tms

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)  # Tuesday 10:00 IST, the fake TMS's today
KEY = "secret-eval-key-123"
client = TestClient(main.app)  # without "with", so the startup checks and pool of a real run are skipped


@pytest.fixture
def hooks(clean_db: str, fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Eval hooks on, a clock fixed on the fake TMS's today, and the fake TMS."""
    monkeypatch.setenv("EVAL_HOOKS_ENABLED", "true")
    monkeypatch.setattr(conversation, "utc_now", lambda: NOW)
    return fake


def start(awb: str) -> Any:
    return client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": KEY})


def message(conversation_id: int, text: str) -> Any:
    return client.post(f"/api/eval/conversations/{conversation_id}/messages", json={"text": text})


# ==========================================
# 2. THE CONTRACT
# ==========================================
def test_a_whole_conversation_through_the_endpoints(hooks: dict[str, Any]) -> None:
    awb = fake_tms.add_ndr(hooks)["awb"]
    started = start(awb)
    assert started.status_code == 200
    body = started.json()
    assert set(body) == {"conversation_id", "messages"} and body["messages"][0]["text"].startswith("Hi Test Customer")

    summary = message(body["conversation_id"], "Kal shaam aa jao")
    assert summary.status_code == 200 and summary.json()["messages"][0]["text"].startswith("Please confirm")
    booked = message(body["conversation_id"], "Haan").json()
    # The answer comes only after the TMS write has finished.
    assert booked == {"messages": [{"text": "Aapki delivery kal (Wed 23 Dec), shaam ke liye book ho gayi hai."}]}
    assert hooks["shipments"][awb]["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}
    # Only the one shipment was fetched, with ?awb=, never the whole feed.
    feed_calls = [path for method, path, _ in hooks["calls"] if path == "/v1/ndr"]
    assert len(feed_calls) == 1


def test_after_stop_the_endpoint_returns_no_messages(hooks: dict[str, Any]) -> None:
    conversation_id = start(fake_tms.add_ndr(hooks)["awb"]).json()["conversation_id"]
    assert message(conversation_id, "STOP").json()["messages"][0]["text"] == "Okay. You will not get any more messages from us."
    assert message(conversation_id, "Kal shaam aa jao").json() == {"messages": []}


def test_the_endpoints_do_not_exist_unless_turned_on(clean_db: str, fake: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVAL_HOOKS_ENABLED", raising=False)
    awb = fake_tms.add_ndr(fake)["awb"]
    assert start(awb).status_code == 404
    assert message(1, "hello").status_code == 404
    assert fake["calls"] == []


def test_unknown_awb_and_unknown_conversation_are_404(hooks: dict[str, Any]) -> None:
    assert start("NO-SUCH-AWB").status_code == 404
    assert message(999999, "hello").status_code == 404


def test_a_tms_outage_is_a_clean_502(hooks: dict[str, Any]) -> None:
    awb = fake_tms.add_ndr(hooks)["awb"]
    hooks["plan"] = ["500", "500", "500", "500"]
    response = start(awb)
    assert response.status_code == 502 and "INTERNAL" not in response.text


# ==========================================
# 3. THE TMS KEY NEVER COMES BACK
# ==========================================
def test_the_key_is_never_in_a_response_or_a_log(hooks: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    awb = fake_tms.add_ndr(hooks)["awb"]
    responses = [start(awb), start("NO-SUCH-AWB")]
    conversation_id = responses[0].json()["conversation_id"]
    responses += [message(conversation_id, "Tomorrow evening"), message(conversation_id, "Yes")]
    # A request with a missing field must not echo the body, which holds the key.
    responses.append(client.post("/api/eval/conversations", json={"tms_api_key": KEY}))
    assert responses[-1].status_code == 422 and responses[-1].json() == {"detail": [{"field": "body.awb", "problem": "Field required"}]}
    for response in responses:
        assert KEY not in response.text
    assert KEY not in caplog.text
