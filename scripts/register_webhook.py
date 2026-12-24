"""
Ask the TMS to send ndr.created events for your key to the app's webhook, so a new NDR is polled
within seconds instead of at the next minute. Polling works without it. Run it once per app URL.

Uses TMS_BASE_URL and TMS_API_KEY from .env.
Run from the project root: python -m scripts.register_webhook https://<your-app>
"""

# ==========================================
# 1. SETUP
# ==========================================
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

from src import tms_client  # noqa: E402  (tms_client reads TMS_BASE_URL from .env)


# ==========================================
# 2. RUN
# ==========================================
def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.register_webhook https://<your-app>")
    api_key = os.environ.get("TMS_API_KEY", "")
    if not api_key:
        sys.exit("Set TMS_API_KEY in .env first.")
    url = sys.argv[1].rstrip("/") + "/api/webhooks/ndr"
    answer = tms_client.register_webhook(api_key, url)
    print(f"The TMS will send ndr.created events to {answer.get('url', url)}")


if __name__ == "__main__":
    main()
