"""
Load every NDR from the TMS into Postgres, as the background job will, and time it.

Uses TMS_BASE_URL, TMS_API_KEY, DATABASE_URL and KEY_ENCRYPTION_SECRET from .env.
Run from the project root: python -m scripts.load_ndrs
"""

# ==========================================
# 1. SETUP
# ==========================================
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from src import db, tms_client

ROOT = Path(__file__).resolve().parent.parent


# ==========================================
# 2. RUN
# ==========================================
def main() -> None:
    load_dotenv(ROOT / ".env")
    api_key = os.environ.get("TMS_API_KEY", "")
    if not api_key:
        sys.exit("Set TMS_API_KEY in .env first.")

    db.open_pool()
    tenant_id = db.save_tenant(api_key)
    started = time.monotonic()
    for status in ("open", "closed"):
        ndrs = tms_client.list_ndrs(api_key, status)
        new = db.save_shipments(tenant_id, ndrs)
        print(f"{status}: {len(ndrs)} NDRs from the TMS, {new} new in Postgres")

    with db.connection() as conn:
        stored = conn.execute("SELECT count(*) AS n FROM shipments WHERE tenant_id = %s", (tenant_id,)).fetchone()
    print(f"{stored['n']} NDRs stored for this key, in {time.monotonic() - started:.0f} seconds")
    db.close_pool()


if __name__ == "__main__":
    main()
