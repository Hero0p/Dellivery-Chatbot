"""Shared test setup: the fake TMS, a fake Gemini, a clock that never really waits, and a test database."""

# ==========================================
# 1. SETUP
# ==========================================
import json
import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from dotenv import dotenv_values
from psycopg.conninfo import make_conninfo

from scripts import setup_db
from src import db, extract, tms_client
from tests import fake_tms

ROOT = Path(__file__).resolve().parent.parent
TEST_DB = "ndr_test"
# The owner login of a Postgres server where the tests may create and drop a database called ndr_test.
OWNER_URL = os.environ.get("TEST_DATABASE_URL") or dotenv_values(ROOT / ".env").get("TEST_DATABASE_URL")
TABLES = "tenants, shipments, conversations, messages, tms_writes, timeline_events, opt_outs, brand_config, llm_calls"
FAKE_TODAY = date(2026, 12, 22)  # a Tuesday, so the next three days hold no Sunday


# ==========================================
# 2. NO REAL TMS OR GEMINI, NO REAL WAITING
# ==========================================
@pytest.fixture(autouse=True)
def no_real_tms(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts with a TMS client that refuses to send, and an empty rate limiter."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"A test tried to call the real TMS: {request.method} {request.url.path}")

    monkeypatch.setattr(tms_client, "HTTP", httpx.Client(transport=httpx.MockTransport(refuse), base_url="http://tms.invalid"))
    monkeypatch.setattr(tms_client, "SENT_AT", {})
    monkeypatch.setattr(tms_client, "BLOCKED_UNTIL", {})
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-secret-used-only-in-tests")
    monkeypatch.setenv("OPS_CONTACT", "ops@example.test")


@pytest.fixture(autouse=True)
def no_real_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts with Gemini switched off, as if GEMINI_API_KEY were empty, and with a
    client that refuses to send. A test that wants Gemini sets both and uses the fake_gemini fixture."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"A test tried to call the real Gemini: {request.url.path}")

    monkeypatch.setattr(extract, "HTTP", httpx.Client(transport=httpx.MockTransport(refuse)))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)


@pytest.fixture
def fake_gemini(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A fake Gemini. Set "answer" (the JSON text it returns), "status", or "fail" to "timeout".
    "sent" collects every request body, so a test can check exactly what Gemini would have seen."""
    state: dict[str, Any] = {"answer": '{"intent": "unclear", "day": null, "slot": null, "language": "en"}', "status": 200, "fail": None, "sent": [], "headers": []}

    def handle(request: httpx.Request) -> httpx.Response:
        state["sent"].append(json.loads(request.content))
        state["headers"].append((str(request.url), dict(request.headers)))
        if state["fail"] == "timeout":
            raise httpx.ReadTimeout("fake timeout", request=request)
        body = {
            "candidates": [{"content": {"role": "model", "parts": [{"text": state["answer"]}]}}],
            "usageMetadata": {"promptTokenCount": 410, "candidatesTokenCount": 22, "thoughtsTokenCount": 3},
        }
        return httpx.Response(state["status"], json=body)

    monkeypatch.setattr(extract, "HTTP", httpx.Client(transport=httpx.MockTransport(handle)))
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test-model")
    return state


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A clock that moves only when the code sleeps. "slept" lists every wait."""
    state: dict[str, Any] = {"now": 1000.0, "slept": []}

    def fake_sleep(seconds: float) -> None:
        state["slept"].append(seconds)
        state["now"] += seconds

    monkeypatch.setattr(tms_client, "clock", lambda: state["now"])
    monkeypatch.setattr(tms_client, "sleep", fake_sleep)
    return state


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, clock: dict[str, Any]) -> dict[str, Any]:
    """The fake TMS, wired into the client."""
    tms = fake_tms.new_fake(today=FAKE_TODAY)
    monkeypatch.setattr(tms_client, "HTTP", httpx.Client(transport=fake_tms.transport(tms), base_url="http://fake-tms"))
    return tms


# ==========================================
# 3. TEST DATABASE
# ==========================================
@pytest.fixture(scope="session")
def database() -> Iterator[str]:
    """A fresh ndr_test database with schema.sql and roles.sql applied. The pool logs in as the owner;
    test_db.py checks what the ndr_app role may do."""
    if not OWNER_URL:
        pytest.skip("Set TEST_DATABASE_URL to run the database tests (see docs/instructions.md)")
    with psycopg.connect(OWNER_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {TEST_DB}")
    url = make_conninfo(OWNER_URL, dbname=TEST_DB)
    setup_db.apply_sql(url)
    db.open_pool(url)
    yield url
    db.close_pool()


@pytest.fixture
def clean_db(database: str) -> str:
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    return database


@pytest.fixture
def conversation(clean_db: str, fake: dict[str, Any]) -> dict[str, Any]:
    """One NDR in the fake TMS, stored in Postgres with its conversation."""
    ndr = fake_tms.add_ndr(fake)
    tenant_id = db.save_tenant("test-key-A")
    db.save_shipments(tenant_id, [ndr])
    with db.connection() as conn:
        shipment_id = conn.execute("SELECT id FROM shipments WHERE ndr_id = %s", (ndr["ndr_id"],)).fetchone()["id"]
    return {"id": db.start_conversation(shipment_id), "awb": ndr["awb"], "shipment_id": shipment_id, "tenant_id": tenant_id}
