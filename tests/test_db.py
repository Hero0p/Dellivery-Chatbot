"""The schema, the ndr_app role, stored TMS keys and loading NDRs twice."""

# ==========================================
# 1. SETUP
# ==========================================
import psycopg
import pytest

from scripts import setup_db
from src import db
from tests import fake_tms


# ==========================================
# 2. SCHEMA AND ROLE
# ==========================================
def test_schema_and_roles_can_be_run_again(clean_db: str) -> None:
    setup_db.apply_sql(clean_db)
    setup_db.apply_sql(clean_db)


def test_the_brand_file_sets_up_two_brands_that_behave_differently(clean_db: str) -> None:
    setup_db.apply_sql(clean_db)
    with psycopg.connect(clean_db) as conn:
        conn.execute("UPDATE brand_config SET tone = 'friendly' WHERE brand = 'Lenskart Lite'")  # a hand edit
    setup_db.apply_sql(clean_db)  # puts the file's values back
    with psycopg.connect(clean_db) as conn:
        rows = conn.execute("SELECT brand, tone, languages, allowed_actions FROM brand_config ORDER BY brand").fetchall()
    assert rows == [
        ("Lenskart Lite", "formal", ["en", "hinglish", "hi"], ["reattempt", "address", "prepaid"]),
        ("Sugar Cosmetics", "friendly", ["en", "hinglish", "hi", "ta"], ["reattempt", "address", "rto"]),
    ]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE timeline_events SET type = 'EDITED'",
        "DELETE FROM timeline_events",
        "DELETE FROM tms_writes",
        "CREATE TABLE sneaky (id int)",
        "ALTER TABLE shipments ADD COLUMN sneaky int",
    ],
)
def test_the_app_role_cannot_rewrite_history_or_the_schema(clean_db: str, statement: str) -> None:
    with psycopg.connect(clean_db) as conn:
        conn.execute("SET ROLE ndr_app")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)


def test_the_app_role_can_do_its_work(clean_db: str) -> None:
    with psycopg.connect(clean_db) as conn:
        conn.execute("SET ROLE ndr_app")
        tenant = conn.execute("INSERT INTO tenants (key_hash, encrypted_key) VALUES ('h', 'e') RETURNING id").fetchone()[0]
        conn.execute("UPDATE tenants SET encrypted_key = 'e2' WHERE id = %s", (tenant,))
        shipment = conn.execute(
            "INSERT INTO shipments (tenant_id, awb, ndr_id, reason, brand, phone, raw)"
            " VALUES (%s, 'A', 'N', 'R', 'B', 'P', '{}') RETURNING id",
            (tenant,),
        ).fetchone()[0]
        conn.execute("INSERT INTO timeline_events (shipment_id, type) VALUES (%s, 'TEST')", (shipment,))
        assert conn.execute("SELECT count(*) FROM timeline_events").fetchone()[0] == 1


# ==========================================
# 3. TMS KEYS
# ==========================================
def test_a_tms_key_is_stored_encrypted_and_found_by_hash(clean_db: str) -> None:
    tenant_id = db.save_tenant("secret-tms-key-123")
    assert db.save_tenant("secret-tms-key-123") == tenant_id
    assert db.save_tenant("another-key") != tenant_id
    with db.connection() as conn:
        stored = conn.execute("SELECT key_hash, encrypted_key FROM tenants WHERE id = %s", (tenant_id,)).fetchone()
    assert "secret-tms-key-123" not in stored["key_hash"] + stored["encrypted_key"]
    assert db.get_tenant_key(tenant_id) == "secret-tms-key-123"


def test_a_changed_secret_fails_clearly_without_showing_the_key(clean_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id = db.save_tenant("secret-tms-key-123")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "a-different-secret")
    with pytest.raises(RuntimeError, match="KEY_ENCRYPTION_SECRET") as error:
        db.get_tenant_key(tenant_id)
    assert "secret-tms-key-123" not in str(error.value)


# ==========================================
# 4. SHIPMENTS
# ==========================================
def test_loading_the_same_ndrs_twice_adds_no_duplicates(clean_db: str) -> None:
    fake = fake_tms.new_fake(ndr_count=120)
    tenant_id = db.save_tenant("key-A")
    assert db.save_shipments(tenant_id, fake["ndrs"]) == 120
    assert db.save_shipments(tenant_id, fake["ndrs"]) == 0
    # Another key gets its own copy of the same events.
    assert db.save_shipments(db.save_tenant("key-B"), fake["ndrs"]) == 120
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM shipments").fetchone()["n"] == 240


def test_one_conversation_per_shipment(clean_db: str) -> None:
    fake = fake_tms.new_fake(ndr_count=1)
    tenant_id = db.save_tenant("key-A")
    db.save_shipments(tenant_id, fake["ndrs"])
    with db.connection() as conn:
        shipment_id = conn.execute("SELECT id FROM shipments").fetchone()["id"]
    assert db.start_conversation(shipment_id) == db.start_conversation(shipment_id)
