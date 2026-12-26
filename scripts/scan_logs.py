"""
Search logs for what must never be in them (CLAUDE.md rules 7 and 8): phone numbers, addresses,
customer text and keys. docs/plan.md, Phase 9.

Reads the log files named, or standard input, such as logs downloaded from Railway. Looks for:
- phone numbers: 10 digits starting with 6 to 9, with or without +91 or 0 in front;
- addresses: a 6-digit pincode, or a house, flat or street word next to a number;
- customer text in Hindi or Tamil script: the app never logs a message, so any is a leak;
- keys: the values of TMS_API_KEY, GEMINI_API_KEY, KEY_ENCRYPTION_SECRET, OPS_PASSWORD and
  SESSION_SECRET in .env, plus any given with --secret-file (one per line, such as sandbox keys).

Prints where each hit is and what kind it is, never the text itself, so the output is safe to share.
Exits 1 if anything is found. Run from the project root:
    python -m scripts.scan_logs app.log [more.log ...] [--secret-file keys.txt]
"""

# ==========================================
# 1. SETUP
# ==========================================
import argparse
import re
import sys
from collections import Counter
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
SECRET_SETTINGS = ("TMS_API_KEY", "GEMINI_API_KEY", "KEY_ENCRYPTION_SECRET", "OPS_PASSWORD", "SESSION_SECRET")
PATTERNS = {
    "phone number": re.compile(r"(?<![\w.])(?:\+?91[\s-]?|0)?[6-9]\d{9}(?![\w.])"),
    "pincode": re.compile(r"(?<![\w.:-])[1-9]\d{5}(?![\w.:-])"),
    "address": re.compile(
        r"\b(?:flat|house|plot|door|h\.?\s?no|sector|lane|street|road|nagar|colony|apartments?|cross|block)\b[^\n]{0,20}\d"
        r"|\d[^\n]{0,20}\b(?:flat|house|plot|sector|lane|street|road|nagar|colony|apartments?|cross|block)\b",
        re.IGNORECASE,
    ),
    "Hindi or Tamil text": re.compile(r"[ऀ-ॿ஀-௿]"),
}


# ==========================================
# 2. SCAN
# ==========================================
def secrets_to_find(secret_file: Path | None) -> list[str]:
    """Keys and passwords from .env, and any extra ones. Short values would match by chance, so
    only those of 8 characters or more are searched for."""
    values = dotenv_values(ROOT / ".env")
    found = [values.get(name) or "" for name in SECRET_SETTINGS]
    if secret_file:
        found += secret_file.read_text(encoding="utf-8").splitlines()
    return [value.strip() for value in found if len(value.strip()) >= 8]


def scan(lines: list[str], secrets: list[str]) -> list[tuple[int, str]]:
    """(line number, kind) for each hit."""
    hits = []
    for number, line in enumerate(lines, start=1):
        for kind, pattern in PATTERNS.items():
            if pattern.search(line):
                hits.append((number, kind))
        if any(secret in line for secret in secrets):
            hits.append((number, "key or password"))
    return hits


# ==========================================
# 3. RUN
# ==========================================
def main() -> None:
    parser = argparse.ArgumentParser(description="Search logs for phone numbers, addresses, customer text and keys.")
    parser.add_argument("files", nargs="*", type=Path, help="log files. Default: standard input.")
    parser.add_argument("--secret-file", type=Path, help="more keys to look for, one per line")
    args = parser.parse_args()
    secrets = secrets_to_find(args.secret_file)
    sources = [(str(path), path.read_text(encoding="utf-8", errors="replace").splitlines()) for path in args.files]
    if not sources:
        sources = [("stdin", sys.stdin.read().splitlines())]

    total = 0
    for name, lines in sources:
        hits = scan(lines, secrets)
        total += len(hits)
        print(f"{name}: {len(lines)} lines, {len(hits)} hits" + (f" ({dict(Counter(kind for _, kind in hits))})" if hits else ""))
        for number, kind in hits[:50]:
            print(f"  line {number}: {kind}")
    print(f"Searched for {len(secrets)} keys and passwords as well.")
    sys.exit(1 if total else 0)


if __name__ == "__main__":
    main()
