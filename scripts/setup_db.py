"""
Create the tables, the limited ndr_app role and the brand settings, then give ndr_app its
password. Safe to re-run.

Reads two settings from .env:
- OWNER_DATABASE_URL: the owner login. Used only here, never by the app.
- DATABASE_URL: the ndr_app login the app uses. Its password is set on the role.

Run from the project root: python -m scripts.setup_db
"""

# ==========================================
# 1. SETUP
# ==========================================
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).resolve().parent.parent
BRANDS_SQL = ROOT / "scripts" / "brands.sql"
SQL_FILES = [ROOT / "scripts" / "schema.sql", ROOT / "scripts" / "roles.sql", BRANDS_SQL]


# ==========================================
# 2. TABLES, ROLE AND PASSWORD
# ==========================================
def apply_sql(owner_url: str) -> None:
    """Run schema.sql, roles.sql, then brands.sql, in one transaction."""
    with psycopg.connect(owner_url) as conn:
        for path in SQL_FILES:
            conn.execute(path.read_text(encoding="utf-8"))


def set_app_password(owner_url: str, app_url: str) -> None:
    """Give ndr_app the password from DATABASE_URL, so the password lives only in .env."""
    app = conninfo_to_dict(app_url)
    if app.get("user") != "ndr_app" or not app.get("password"):
        sys.exit("DATABASE_URL must log in as ndr_app with a password, e.g. postgresql://ndr_app:<password>@host/db")
    with psycopg.connect(owner_url) as conn:
        # ALTER ROLE takes no bound parameters, so the password is quoted as a literal.
        conn.execute(sql.SQL("ALTER ROLE ndr_app PASSWORD {}").format(sql.Literal(app["password"])))


# ==========================================
# 3. RUN
# ==========================================
def main() -> None:
    load_dotenv(ROOT / ".env")
    owner_url = os.environ.get("OWNER_DATABASE_URL", "")
    app_url = os.environ.get("DATABASE_URL", "")
    if not owner_url or not app_url:
        sys.exit("Set OWNER_DATABASE_URL and DATABASE_URL in .env first.")

    apply_sql(owner_url)
    set_app_password(owner_url, app_url)
    with psycopg.connect(app_url) as conn:
        user = conn.execute("SELECT current_user").fetchone()[0]
    print(f"Tables and role ready. The app logs in as {user}.")


if __name__ == "__main__":
    main()
