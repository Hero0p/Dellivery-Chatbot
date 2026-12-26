"""One Postgres connection pool and the SQL functions. Plain SQL, bound parameters only."""

# ==========================================
# 1. SETUP
# ==========================================
import base64
import hashlib
import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

POOL: ConnectionPool | None = None
CONNINFO = ""  # kept for the background job's own connection, which holds its lock
JOB_LOCK_ID = 5_017_001  # any fixed number: the advisory lock that lets one process run the jobs
WAITING_STATES = ("OPENED", "COLLECTING", "CONFIRMING")  # the bot has asked and waits for the customer

# Columns of a write plus what is needed to send it: the tenant (for the key) and the AWB.
WRITE_SELECT = """
    SELECT w.id, w.conversation_id, w.action, w.payload, w.idempotency_key,
           w.status, w.tries, w.last_error, s.id AS shipment_id, s.tenant_id, s.awb
    FROM tms_writes w
    JOIN conversations c ON c.id = w.conversation_id
    JOIN shipments s ON s.id = c.shipment_id
"""


# ==========================================
# 2. CONNECTION POOL
# ==========================================
def open_pool(conninfo: str | None = None) -> None:
    """Open the one pool. The app passes nothing and logs in as ndr_app through DATABASE_URL."""
    global POOL, CONNINFO
    conninfo = conninfo or os.environ.get("DATABASE_URL", "")
    if not conninfo:
        raise RuntimeError("Set DATABASE_URL in .env: the ndr_app login for Postgres.")
    CONNINFO = conninfo
    POOL = ConnectionPool(
        conninfo,
        min_size=1,
        max_size=5,
        kwargs={"row_factory": dict_row},
        check=ConnectionPool.check_connection,  # Railway may drop idle connections
        open=True,
    )


def close_pool() -> None:
    global POOL
    if POOL is not None:
        POOL.close()
        POOL = None


@contextmanager
def connection() -> Iterator[psycopg.Connection]:
    """A connection whose transaction commits when the block ends, or rolls back on an error."""
    if POOL is None:
        raise RuntimeError("Call db.open_pool() first.")
    with POOL.connection() as conn:
        yield conn


# ==========================================
# 3. TMS KEYS
# ==========================================
def hash_key(api_key: str) -> str:
    """How a key is looked up. TMS keys are long and random, so a plain SHA-256 is enough."""
    return hashlib.sha256(api_key.encode()).hexdigest()


def fernet() -> Fernet:
    secret = os.environ.get("KEY_ENCRYPTION_SECRET", "")
    if not secret:
        raise RuntimeError("Set KEY_ENCRYPTION_SECRET in .env: it encrypts the stored TMS keys.")
    # Fernet needs exactly 32 bytes. SHA-256 turns any long secret into that.
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def save_tenant(api_key: str) -> int:
    """The tenant id for this key, adding the tenant the first time the key is seen."""
    key_hash = hash_key(api_key)
    with connection() as conn:
        row = conn.execute(
            "INSERT INTO tenants (key_hash, encrypted_key) VALUES (%s, %s)"
            " ON CONFLICT (key_hash) DO NOTHING RETURNING id",
            (key_hash, fernet().encrypt(api_key.encode()).decode()),
        ).fetchone()
        if row is None:
            row = conn.execute("SELECT id FROM tenants WHERE key_hash = %s", (key_hash,)).fetchone()
    return row["id"]


def get_tenant_key(tenant_id: int) -> str:
    """The decrypted TMS key. Never log or return it outside the TMS client."""
    with connection() as conn:
        row = conn.execute("SELECT encrypted_key FROM tenants WHERE id = %s", (tenant_id,)).fetchone()
    if row is None:
        raise RuntimeError(f"No tenant {tenant_id}.")
    try:
        return fernet().decrypt(row["encrypted_key"].encode()).decode()
    except InvalidToken:
        raise RuntimeError("Cannot decrypt a stored TMS key: KEY_ENCRYPTION_SECRET has changed.") from None


# ==========================================
# 4. SHIPMENTS AND CONVERSATIONS
# ==========================================
def save_shipments(tenant_id: int, ndrs: list[dict[str, Any]]) -> int:
    """Store NDRs from the TMS feed. Ones already stored are skipped. Returns how many were new."""
    rows = [
        (
            tenant_id,
            ndr["awb"],
            ndr["ndr_id"],
            ndr["reason_code"],
            ndr["brand"],
            ndr["customer"]["phone"],
            ndr["customer"].get("preferred_language"),
            Jsonb(ndr),
        )
        for ndr in ndrs
    ]
    with connection() as conn, conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO shipments (tenant_id, awb, ndr_id, reason, brand, phone, language, raw)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (tenant_id, ndr_id) DO NOTHING",
            rows,
        )
        return cur.rowcount


def shipment_id_for(tenant_id: int, ndr_id: str) -> int:
    with connection() as conn:
        row = conn.execute("SELECT id FROM shipments WHERE tenant_id = %s AND ndr_id = %s", (tenant_id, ndr_id)).fetchone()
    if row is None:
        raise RuntimeError(f"No shipment for NDR {ndr_id}.")
    return row["id"]


def start_conversation(shipment_id: int, proactive: bool = False) -> int:
    """The conversation for this shipment, created with a long random chat token if there is none.
    proactive: the background job started it, so reminders and quiet hours apply."""
    with connection() as conn:
        row = conn.execute(
            "INSERT INTO conversations (shipment_id, token, proactive) VALUES (%s, %s, %s)"
            " ON CONFLICT (shipment_id) DO NOTHING RETURNING id",
            (shipment_id, secrets.token_urlsafe(32), proactive),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT id FROM conversations WHERE shipment_id = %s", (shipment_id,)
            ).fetchone()
    return row["id"]


# The brand's row in brand_config. All three are NULL when the brand has none: conversation.py then
# uses the defaults.
BRAND_COLUMNS = " b.tone AS brand_tone, b.languages AS brand_languages, b.allowed_actions AS brand_actions"
BRAND_JOIN = " LEFT JOIN brand_config b ON b.brand = s.brand"


def get_conversation(conversation_id: int) -> dict[str, Any] | None:
    """The conversation with what it needs from its shipment. raw is the NDR as the TMS sent it."""
    with connection() as conn:
        return conn.execute(
            "SELECT c.id, c.state, c.language, c.draft, c.asking, c.proactive, c.remind_at, c.reminded,"
            " c.failed_answers, c.taken_over_at, s.id AS shipment_id, s.tenant_id, s.awb,"
            " s.reason, s.brand, s.phone, s.language AS language_hint, s.raw," + BRAND_COLUMNS +
            " FROM conversations c JOIN shipments s ON s.id = c.shipment_id" + BRAND_JOIN + " WHERE c.id = %s",
            (conversation_id,),
        ).fetchone()


def save_conversation(convo: dict[str, Any]) -> None:
    """Save where the conversation is. A change of state is added to our timeline as well."""
    with connection() as conn:
        # The CTE reads the row before the update, so old.state is the state being left.
        row = conn.execute(
            "WITH old AS (SELECT state FROM conversations WHERE id = %s)"
            " UPDATE conversations c SET state = %s, language = %s, draft = %s, asking = %s,"
            " failed_answers = %s, updated_at = now()"
            " FROM old WHERE c.id = %s RETURNING old.state AS old_state, c.shipment_id",
            (convo["id"], convo["state"], convo["language"], Jsonb(convo["draft"]), convo["asking"],
             convo["failed_answers"], convo["id"]),
        ).fetchone()
        if row["old_state"] != convo["state"]:
            add_timeline_event(conn, row["shipment_id"], "STATE_CHANGED", {"from": row["old_state"], "to": convo["state"]})


def next_decision(conversation_id: int) -> int:
    """A new summary is a new decision, so its writes get new idempotency keys."""
    with connection() as conn:
        row = conn.execute(
            "UPDATE conversations SET decision_number = decision_number + 1 WHERE id = %s RETURNING decision_number",
            (conversation_id,),
        ).fetchone()
    return row["decision_number"]


def save_message(conversation_id: int, sender: str, text: str) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO messages (conversation_id, sender, text) VALUES (%s, %s, %s)", (conversation_id, sender, text)
        )


def conversation_for_token(token: str) -> int | None:
    """The conversation behind a /chat/:token link, or None."""
    with connection() as conn:
        row = conn.execute("SELECT id FROM conversations WHERE token = %s", (token,)).fetchone()
    return row["id"] if row else None


def get_messages(conversation_id: int) -> list[dict[str, Any]]:
    with connection() as conn:
        return conn.execute(
            "SELECT sender, text, sent_at FROM messages WHERE conversation_id = %s ORDER BY id", (conversation_id,)
        ).fetchall()


def confirmed_actions(conversation_id: int) -> set[str]:
    """The kinds of TMS write this conversation has had confirmed, e.g. {"address", "reattempt"}."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT action FROM tms_writes WHERE conversation_id = %s AND status = 'CONFIRMED'", (conversation_id,)
        ).fetchall()
    return {row["action"] for row in rows}


def last_confirmed_payload(conversation_id: int, action: str) -> dict[str, Any] | None:
    """What the TMS last confirmed for this action in this conversation, e.g. the booked date and slot."""
    with connection() as conn:
        row = conn.execute(
            "SELECT payload FROM tms_writes WHERE conversation_id = %s AND action = %s AND status = 'CONFIRMED'"
            " ORDER BY id DESC LIMIT 1",
            (conversation_id, action),
        ).fetchone()
    return row["payload"] if row else None


# ==========================================
# 5. OPT-OUTS AND LLM COST
# ==========================================
def save_opt_out(tenant_id: int, phone: str) -> None:
    """By tenant and phone, not by AWB: STOP covers every shipment of this customer (tms_notes.md Q8)."""
    with connection() as conn:
        conn.execute(
            "INSERT INTO opt_outs (tenant_id, phone) VALUES (%s, %s) ON CONFLICT (tenant_id, phone) DO NOTHING",
            (tenant_id, phone),
        )


def is_opted_out(tenant_id: int, phone: str) -> bool:
    with connection() as conn:
        row = conn.execute(
            "SELECT EXISTS (SELECT 1 FROM opt_outs WHERE tenant_id = %s AND phone = %s) AS out", (tenant_id, phone)
        ).fetchone()
    return row["out"]


def save_llm_call(conversation_id: int, model: str, input_tokens: int, output_tokens: int, cost_usd: float) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO llm_calls (conversation_id, model, input_tokens, output_tokens, cost_usd) VALUES (%s, %s, %s, %s, %s)",
            (conversation_id, model, input_tokens, output_tokens, cost_usd),
        )


# ==========================================
# 6. TMS WRITES
# ==========================================
def get_write_context(conversation_id: int) -> dict[str, Any]:
    """What a new write needs: tenant, shipment, AWB and the current decision number."""
    with connection() as conn:
        row = conn.execute(
            "SELECT c.decision_number, s.id AS shipment_id, s.tenant_id, s.awb"
            " FROM conversations c JOIN shipments s ON s.id = c.shipment_id WHERE c.id = %s",
            (conversation_id,),
        ).fetchone()
    if row is None:
        raise RuntimeError(f"No conversation {conversation_id}.")
    return row


def rto_confirmed(shipment_id: int) -> bool:
    with connection() as conn:
        row = conn.execute(
            "SELECT EXISTS (SELECT 1 FROM tms_writes w JOIN conversations c ON c.id = w.conversation_id"
            " WHERE c.shipment_id = %s AND w.action = 'rto' AND w.status = 'CONFIRMED') AS done",
            (shipment_id,),
        ).fetchone()
    return row["done"]


def insert_write(
    conversation_id: int, action: str, payload: dict[str, Any], idempotency_key: str
) -> dict[str, Any]:
    """Step 1 of a safe write: save it as PENDING and commit before the TMS is called.
    If the key is already saved, return that write instead: it is the same decision."""
    with connection() as conn:
        conn.execute(
            "INSERT INTO tms_writes (conversation_id, action, payload, idempotency_key)"
            " VALUES (%s, %s, %s, %s) ON CONFLICT (idempotency_key) DO NOTHING",
            (conversation_id, action, Jsonb(payload), idempotency_key),
        )
        return conn.execute(WRITE_SELECT + " WHERE w.idempotency_key = %s", (idempotency_key,)).fetchone()


def confirm_write(write_id: int, tries: int, found_by: str) -> bool:
    """Mark a write CONFIRMED and add it to our timeline, once. False if it was not PENDING."""
    return finish_write(write_id, "CONFIRMED", tries, None, {"found_by": found_by})


def reject_write(write_id: int, tries: int, error: str) -> bool:
    """Mark a write REJECTED: the TMS gave a real answer that retrying will not change."""
    return finish_write(write_id, "REJECTED", tries, error, {"error": error})


def finish_write(
    write_id: int, status: str, tries: int, error: str | None, details: dict[str, Any]
) -> bool:
    with connection() as conn:
        # "AND status = 'PENDING'" makes this run once, even if a chat and the background job
        # finish the same write at the same moment.
        row = conn.execute(
            "UPDATE tms_writes w SET status = %s, tries = tries + %s, last_error = %s, updated_at = now()"
            " FROM conversations c"
            " WHERE w.id = %s AND w.status = 'PENDING' AND c.id = w.conversation_id"
            " RETURNING w.action, c.shipment_id",
            (status, tries, error, write_id),
        ).fetchone()
        if row is None:
            return False
        add_timeline_event(
            conn,
            row["shipment_id"],
            f"TMS_WRITE_{status}",
            {"write_id": write_id, "action": row["action"], **details},
        )
    return True


def note_write_failure(write_id: int, tries: int, error: str) -> None:
    """Retries ran out and the write is not in the TMS yet. It stays PENDING for the background job."""
    with connection() as conn:
        conn.execute(
            "UPDATE tms_writes SET tries = tries + %s, last_error = %s, updated_at = now()"
            " WHERE id = %s AND status = 'PENDING'",
            (tries, error, write_id),
        )


def pending_writes(min_age_seconds: int) -> list[dict[str, Any]]:
    """PENDING writes, oldest first. Ones touched in the last min_age_seconds are left alone,
    because a chat may still be sending them."""
    with connection() as conn:
        return conn.execute(
            WRITE_SELECT
            + " WHERE w.status = 'PENDING' AND w.updated_at <= now() - make_interval(secs => %s)"
            " ORDER BY w.id",
            (min_age_seconds,),
        ).fetchall()


# ==========================================
# 7. TIMELINE
# ==========================================
def add_timeline_event(
    conn: psycopg.Connection, shipment_id: int, event_type: str, details: dict[str, Any]
) -> None:
    """Insert only: the app role cannot change or delete a timeline event.
    Takes the caller's connection, so the event commits together with the change it records."""
    conn.execute(
        "INSERT INTO timeline_events (shipment_id, type, details) VALUES (%s, %s, %s)",
        (shipment_id, event_type, Jsonb(details)),
    )


def save_timeline_event(shipment_id: int, event_type: str, details: dict[str, Any]) -> None:
    """An event that records no other change, such as a booking made by the NDR desk."""
    with connection() as conn:
        add_timeline_event(conn, shipment_id, event_type, details)


def count_timeline_events(shipment_id: int, event_type: str) -> int:
    with connection() as conn:
        return conn.execute(
            "SELECT count(*) AS n FROM timeline_events WHERE shipment_id = %s AND type = %s", (shipment_id, event_type)
        ).fetchone()["n"]


def open_voice_call(shipment_id: int) -> datetime | None:
    """When the last voice call started, or None if it has already ended."""
    with connection() as conn:
        row = conn.execute(
            "SELECT type, at FROM timeline_events WHERE shipment_id = %s"
            " AND type IN ('VOICE_CALL_STARTED', 'VOICE_CALL_ENDED') ORDER BY id DESC LIMIT 1",
            (shipment_id,),
        ).fetchone()
    return row["at"] if row and row["type"] == "VOICE_CALL_STARTED" else None


# ==========================================
# 8. BACKGROUND JOBS
# ==========================================
def job_lock_connection() -> psycopg.Connection:
    """A connection of its own, outside the pool, that holds the jobs lock for as long as it is open.
    Autocommit, so it never holds a transaction open."""
    if not CONNINFO:
        raise RuntimeError("Call db.open_pool() first.")
    return psycopg.connect(CONNINFO, autocommit=True, row_factory=dict_row)


def try_job_lock(conn: psycopg.Connection) -> bool:
    """True if this process now runs the jobs. Postgres frees the lock when the connection closes,
    so a stopped or crashed process hands over to the next one."""
    return conn.execute("SELECT pg_try_advisory_lock(%s) AS locked", (JOB_LOCK_ID,)).fetchone()["locked"]


def count_shipments(tenant_id: int) -> int:
    with connection() as conn:
        return conn.execute("SELECT count(*) AS n FROM shipments WHERE tenant_id = %s", (tenant_id,)).fetchone()["n"]


def active_proactive_count(tenant_id: int) -> int:
    """Conversations the job started that are still waiting for the customer or writing."""
    with connection() as conn:
        return conn.execute(
            "SELECT count(*) AS n FROM conversations c JOIN shipments s ON s.id = c.shipment_id"
            " WHERE s.tenant_id = %s AND c.proactive AND c.state = ANY(%s)",
            (tenant_id, [*WAITING_STATES, "WRITING"]),
        ).fetchone()["n"]


def shipments_to_contact(tenant_id: int, limit: int) -> list[int]:
    """Shipments with no conversation yet, newest failed attempt first. Left out: customers who
    opted out, on any of their orders, and deliveries that failed before we first saw this TMS key.
    Those were already in the feed when we started, so they are the desk's backlog."""
    if limit <= 0:
        return []
    with connection() as conn:
        rows = conn.execute(
            "SELECT s.id FROM shipments s JOIN tenants t ON t.id = s.tenant_id"
            " WHERE s.tenant_id = %s"
            " AND (s.raw->>'attempted_at')::timestamptz >= t.created_at"
            " AND NOT EXISTS (SELECT 1 FROM conversations c WHERE c.shipment_id = s.id)"
            " AND NOT EXISTS (SELECT 1 FROM opt_outs o WHERE o.tenant_id = s.tenant_id AND o.phone = s.phone)"
            " ORDER BY (s.raw->>'attempted_at')::timestamptz DESC, s.id DESC LIMIT %s",
            (tenant_id, limit),
        ).fetchall()
    return [row["id"] for row in rows]


def set_reminder(conversation_id: int, remind_at: datetime | None) -> None:
    """Start the wait for a reply after a bot message, or stop it (None). A new wait gets a new reminder."""
    with connection() as conn:
        conn.execute(
            "UPDATE conversations SET remind_at = %s, reminded = false WHERE id = %s", (remind_at, conversation_id)
        )


def mark_reminded(conversation_id: int, handover_at: datetime) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE conversations SET remind_at = %s, reminded = true WHERE id = %s", (handover_at, conversation_id)
        )


def due_reminders(now: datetime) -> list[int]:
    """Conversations the job started whose customer has been silent past remind_at."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT id FROM conversations WHERE proactive AND remind_at <= %s AND state = ANY(%s) ORDER BY remind_at",
            (now, list(WAITING_STATES)),
        ).fetchall()
    return [row["id"] for row in rows]


def conversations_to_resume(min_age_seconds: int) -> list[int]:
    """Conversations the job started that stopped in WRITING with no write still PENDING: the job
    has finished their write, or the process stopped before sending it. Ones touched in the last
    min_age_seconds are left alone, because a chat may still be working on them."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT c.id FROM conversations c WHERE c.proactive AND c.state = 'WRITING'"
            " AND c.updated_at <= now() - make_interval(secs => %s)"
            " AND NOT EXISTS (SELECT 1 FROM tms_writes w WHERE w.conversation_id = c.id AND w.status = 'PENDING')"
            " ORDER BY c.id",
            (min_age_seconds,),
        ).fetchall()
    return [row["id"] for row in rows]


# ==========================================
# 9. OPS CONSOLE
# ==========================================
# Opt-outs are by tenant and phone, so a STOP on another order counts here too, even before
# this conversation's own state shows it.
OPTED_OUT_SQL = "EXISTS (SELECT 1 FROM opt_outs o WHERE o.tenant_id = s.tenant_id AND o.phone = s.phone)"
# Handed over to the desk, nobody there has taken the chat yet, and the customer may still be contacted.
NEEDS_HUMAN_SQL = f"(c.state = 'HUMAN' AND c.taken_over_at IS NULL AND NOT {OPTED_OUT_SQL})"
CONSOLE_ROW = f"""
    SELECT c.id, c.state, c.proactive, c.taken_over_at, c.needs_review, c.review_reason, s.awb, s.brand, s.reason,
           s.raw->'address'->>'city' AS city, coalesce(c.language, s.language) AS language,
           {OPTED_OUT_SQL} AS opted_out, {NEEDS_HUMAN_SQL} AS needs_human,
           left(last.text, 140) AS last_text, last.sender AS last_sender,
           greatest(c.updated_at, last.sent_at) AS last_activity
    FROM conversations c
    JOIN shipments s ON s.id = c.shipment_id
    LEFT JOIN LATERAL (
        SELECT m.text, m.sender, m.sent_at FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1
    ) last ON true
"""
# The list's filters: the name in the request, and the SQL it compares. Only these fixed strings
# reach the SQL; every value is a bound parameter.
CONSOLE_FILTERS = {
    "reason": "s.reason",
    "brand": "s.brand",
    "city": "s.raw->'address'->>'city'",
    "language": "coalesce(c.language, s.language)",
}


def console_list(filters: dict[str, str | None], limit: int = 200) -> dict[str, Any]:
    """Conversations for the list: "needs human" first, then those flagged for review, then the most recent activity."""
    where = ["true"]
    params: list[Any] = []
    status = filters.get("status")
    if status == "needs_human":
        where.append(NEEDS_HUMAN_SQL)
    elif status == "needs_review":
        where.append("c.needs_review")
    elif status == "taken_over":
        where.append("c.state = 'HUMAN' AND c.taken_over_at IS NOT NULL")
    elif status == "OPTED_OUT":
        where.append(f"(c.state = 'OPTED_OUT' OR {OPTED_OUT_SQL})")
    elif status:
        where.append("c.state = %s")
        params.append(status)
    for name, column in CONSOLE_FILTERS.items():
        if filters.get(name):
            where.append(f"{column} = %s")
            params.append(filters[name])
    condition = " AND ".join(where)
    with connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM ({CONSOLE_ROW} WHERE {condition}) listed"
            " ORDER BY needs_human DESC, needs_review DESC, last_activity DESC, id DESC LIMIT %s",
            (*params, limit),
        ).fetchall()
        total = conn.execute(
            f"SELECT count(*) AS n FROM conversations c JOIN shipments s ON s.id = c.shipment_id WHERE {condition}",
            params,
        ).fetchone()["n"]
    return {"conversations": rows, "total": total}


def console_filter_options() -> dict[str, list[str]]:
    """The values each filter can take, from the conversations we have."""
    with connection() as conn:
        return {
            name: [
                row["value"]
                for row in conn.execute(
                    f"SELECT DISTINCT {column} AS value FROM conversations c JOIN shipments s ON s.id = c.shipment_id"
                    f" WHERE {column} IS NOT NULL ORDER BY 1"
                ).fetchall()
            ]
            for name, column in CONSOLE_FILTERS.items()
        }


def configured_brands() -> list[str]:
    """The brands with their own settings, for the console's demo button."""
    with connection() as conn:
        return [row["brand"] for row in conn.execute("SELECT brand FROM brand_config ORDER BY brand").fetchall()]


def unopened_shipment(tenant_id: int, brand: str, reason: str, language: str) -> str | None:
    """The AWB of a saved NDR of this brand and reason with no conversation and no opt-out yet,
    in this language if there is one. Used to demo a brand the sandbox cannot create."""
    with connection() as conn:
        row = conn.execute(
            "SELECT s.awb FROM shipments s WHERE s.tenant_id = %s AND s.brand = %s AND s.reason = %s"
            " AND NOT EXISTS (SELECT 1 FROM conversations c WHERE c.shipment_id = s.id)"
            f" AND NOT {OPTED_OUT_SQL}"
            " ORDER BY s.language IS NOT DISTINCT FROM %s DESC, s.id LIMIT 1",
            (tenant_id, brand, reason, language),
        ).fetchone()
    return row["awb"] if row else None


def console_conversation(conversation_id: int) -> dict[str, Any] | None:
    """One conversation for the desk: its chat, the NDR, our timeline and the TMS writes.
    Nothing here holds a TMS key, and the idempotency keys are left out as well."""
    with connection() as conn:
        convo = conn.execute(
            "SELECT c.id, c.state, c.language, c.draft, c.asking, c.proactive, c.remind_at, c.reminded,"
            " c.taken_over_at, c.needs_review, c.review_reason, c.token, c.created_at, c.updated_at,"
            " s.id AS shipment_id, s.awb, s.brand, s.reason,"
            f" s.language AS language_hint, s.raw, {OPTED_OUT_SQL} AS opted_out," + BRAND_COLUMNS +
            " FROM conversations c JOIN shipments s ON s.id = c.shipment_id" + BRAND_JOIN + " WHERE c.id = %s",
            (conversation_id,),
        ).fetchone()
        if convo is None:
            return None
        convo["messages"] = conn.execute(
            "SELECT id, sender, text, sent_at FROM messages WHERE conversation_id = %s ORDER BY id", (conversation_id,)
        ).fetchall()
        convo["writes"] = conn.execute(
            "SELECT id, action, payload, status, tries, last_error, created_at, updated_at"
            " FROM tms_writes WHERE conversation_id = %s ORDER BY id",
            (conversation_id,),
        ).fetchall()
        convo["timeline"] = conn.execute(
            "SELECT type, details, at FROM timeline_events WHERE shipment_id = %s ORDER BY id", (convo["shipment_id"],)
        ).fetchall()
        convo["llm"] = conn.execute(
            "SELECT count(*) AS calls, coalesce(sum(cost_usd), 0) AS cost_usd FROM llm_calls WHERE conversation_id = %s",
            (conversation_id,),
        ).fetchone()
    return convo


def set_taken_over(conversation_id: int, taken_over_at: datetime | None, event_type: str, details: dict[str, Any]) -> None:
    """Start (a time) or end (None) a takeover by the NDR desk, and record it in our timeline."""
    with connection() as conn:
        row = conn.execute(
            "UPDATE conversations SET taken_over_at = %s, remind_at = NULL, updated_at = now() WHERE id = %s"
            " RETURNING shipment_id",
            (taken_over_at, conversation_id),
        ).fetchone()
        add_timeline_event(conn, row["shipment_id"], event_type, details)


def flag_for_review(conversation_id: int, reason: str) -> None:
    """Ask the desk to read this chat. The first reason is kept; flagging again changes nothing."""
    with connection() as conn:
        row = conn.execute(
            "UPDATE conversations SET needs_review = true, review_reason = %s WHERE id = %s AND NOT needs_review"
            " RETURNING shipment_id",
            (reason, conversation_id),
        ).fetchone()
        if row:
            add_timeline_event(conn, row["shipment_id"], "FLAGGED_FOR_REVIEW", {"reason": reason})


def clear_review(conversation_id: int) -> bool:
    """The desk has read the chat. False if there is no such conversation."""
    with connection() as conn:
        # The CTE reads the row before the update, as in save_conversation().
        row = conn.execute(
            "WITH old AS (SELECT needs_review FROM conversations WHERE id = %s)"
            " UPDATE conversations c SET needs_review = false, review_reason = NULL FROM old WHERE c.id = %s"
            " RETURNING c.shipment_id, old.needs_review AS was_flagged",
            (conversation_id, conversation_id),
        ).fetchone()
        if row and row["was_flagged"]:
            add_timeline_event(conn, row["shipment_id"], "REVIEWED", {})
    return row is not None


def has_pending_write(conversation_id: int) -> bool:
    with connection() as conn:
        return conn.execute(
            "SELECT EXISTS (SELECT 1 FROM tms_writes WHERE conversation_id = %s AND status = 'PENDING') AS pending",
            (conversation_id,),
        ).fetchone()["pending"]


def console_metrics() -> dict[str, Any]:
    """The counts behind the metrics (docs/plan.md, Phase 6). Over contacted conversations only:
    contacted means the bot or the desk sent at least one message. Resolved means a re-attempt or
    RTO confirmed in the TMS, or an opt-out. Booked means a re-attempt confirmed in the TMS. The time
    to resolve runs from our first message to the first confirmed final write: re-attempt, RTO or
    opt-out. A later change of mind does not move it. An opt-out still waiting for the TMS counts
    as resolved but has no time yet."""
    with connection() as conn:
        return conn.execute(
            """
            WITH per_conversation AS (
                SELECT c.id,
                       (SELECT min(m.sent_at) FROM messages m
                         WHERE m.conversation_id = c.id AND m.sender IN ('bot', 'agent')) AS first_sent,
                       (SELECT min(w.updated_at) FROM tms_writes w
                         WHERE w.conversation_id = c.id AND w.status = 'CONFIRMED'
                           AND w.action IN ('reattempt', 'rto', 'opt_out')) AS resolved_at,
                       EXISTS (SELECT 1 FROM tms_writes w
                         WHERE w.conversation_id = c.id AND w.status = 'CONFIRMED' AND w.action = 'reattempt') AS booked,
                       EXISTS (SELECT 1 FROM tms_writes w
                         WHERE w.conversation_id = c.id AND w.status = 'CONFIRMED' AND w.action = 'rto') AS rto,
                       c.state = 'OPTED_OUT' AS opted_out
                FROM conversations c
            )
            SELECT count(*) FILTER (WHERE first_sent IS NOT NULL) AS contacted,
                   count(*) FILTER (WHERE first_sent IS NOT NULL AND (booked OR rto OR opted_out)) AS resolved,
                   count(*) FILTER (WHERE first_sent IS NOT NULL AND booked) AS booked,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM resolved_at - first_sent))
                       FILTER (WHERE first_sent IS NOT NULL AND resolved_at IS NOT NULL) AS median_resolve_seconds,
                   (SELECT coalesce(sum(cost_usd), 0) FROM llm_calls) AS llm_cost_usd
            FROM per_conversation
            """
        ).fetchone()
