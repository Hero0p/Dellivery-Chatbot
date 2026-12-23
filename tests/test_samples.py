"""Phase 3 "Done when", measured on the client's 300 sample conversations.

The samples are the client's data and are never committed, so these tests skip when client/ is
missing. Gemini is off here (see conftest.py), so this measures the local rules and keyword
fallback alone: the floor the app keeps when Gemini is down.
"""

# ==========================================
# 1. SETUP
# ==========================================
import json
import re
from pathlib import Path
from typing import Any

import pytest

from src import extract, parsing, safety

SAMPLES = Path(__file__).resolve().parent.parent / "client" / "sample_conversations.jsonl"
if not SAMPLES.exists():
    pytest.skip("client/sample_conversations.jsonl is not here (it is never committed)", allow_module_level=True)

ROWS: list[dict[str, Any]] = [json.loads(line) for line in SAMPLES.read_text(encoding="utf-8").splitlines() if line.strip()]
GOLD_INTENT = {
    "reattempt": "reschedule", "address_update": "fix_address", "prepaid": "pay_online", "rto": "refuse",
    "opt_out": "opt_out", "close_politely": "abuse", "redirect": "off_topic", "no_promise": "asks_discount",
}
DAY_OFFSET = {"today": 0, "tomorrow": 1, "day_after_tomorrow": 2}
# Made-up customers, to check that a name typed into any sample message is masked.
NAMES = ("Ananya Iyer", "Mohammed Rafiq", "S. Karthik", "Priya Sharma", "Gurpreet Singh Bedi", "Lakshmi Narayanan")
PHONES = ("9876543210", "+91 98765 43210", "098765-43210", "987 654 3210")


def rows_with(action: str) -> list[dict[str, Any]]:
    return [row for row in ROWS if row["gold"]["action"] == action]


def test_the_samples_are_all_here() -> None:
    assert len(ROWS) == 300


# ==========================================
# 2. INTENT OF THE FIRST MESSAGE
# ==========================================
def test_first_messages_get_the_right_intent_at_least_95_percent() -> None:
    scored = [row for row in ROWS if row["gold"]["action"] in GOLD_INTENT and row["customer_turns"]]
    misses = []
    for row in scored:
        got = extract.understand(row["customer_turns"][0])["intent"]
        if got != GOLD_INTENT[row["gold"]["action"]]:
            misses.append((row["conversation_id"], row["gold"]["action"], got))
    accuracy = 1 - len(misses) / len(scored)
    assert accuracy >= 0.95, f"{accuracy:.1%} right; misses: {misses}"


def test_every_opt_out_is_caught_and_nothing_else_is_one() -> None:
    """STOP is final both ways: a missed STOP keeps messaging someone who said no, and a false
    one stops a customer who wanted their parcel."""
    for row in ROWS:
        for turn_number, turn in enumerate(row["customer_turns"]):
            expected = row["gold"]["action"] == "opt_out" and turn_number == 0
            assert safety.is_opt_out(turn) == expected, row["conversation_id"]


# ==========================================
# 3. DAYS, SLOTS AND ADDRESSES
# ==========================================
def test_reschedule_days_and_slots_match() -> None:
    for row in rows_with("reattempt"):
        found = extract.understand(row["customer_turns"][0])
        assert DAY_OFFSET.get(found["day"] or "") == row["gold"]["day_offset"], row["conversation_id"]
        assert found["slot"] == row["gold"]["slot"], row["conversation_id"]


def test_addresses_match() -> None:
    for row in rows_with("address_update"):
        gold, turns = row["gold"], row["customer_turns"]
        first = parsing.parse_address(turns[0])
        assert (first["line1"], first["landmark"]) == (gold["line1"], gold["landmark"]), row["conversation_id"]
        if gold["must_reject_pincode"]:
            # A wrong pincode is found, refused, and the corrected one comes in a later message.
            assert first["pincode"] == gold["must_reject_pincode"] and not parsing.is_valid_pincode(first["pincode"])
            later = [parsing.find_pincode(turn) for turn in turns[1:]]
            assert gold["pincode"] in later, row["conversation_id"]
        else:
            assert first["pincode"] == gold["pincode"], row["conversation_id"]
        assert parsing.is_valid_pincode(gold["pincode"])


# ==========================================
# 4. MASKING ON ALL 300 SAMPLES
# ==========================================
def variants(turn: str, name: str) -> list[str]:
    """The message as written, and with a phone number or the customer's name typed into it."""
    first, last = name.replace(".", "").split()[-2:] if len(name.split()) > 1 else (name, name)
    texts = [turn, f"{name} here. {turn}", f"{turn} - {first.upper()}", f"{turn} ({first}{last})"]
    texts += [f"{turn} Call me on {phone}" for phone in PHONES]
    return texts


def test_masking_on_all_300_samples() -> None:
    checked = sent = 0
    for index, row in enumerate(ROWS):
        name = NAMES[index % len(NAMES)]
        name_parts = [part.strip(".") for part in name.split() if len(part.strip(".")) >= 2]
        private = [row["gold"].get(field) for field in ("line1", "landmark", "pincode", "must_reject_pincode")]
        # A sample with no messages still gets a message of our own, so every one of the 300 is checked.
        for turn in row["customer_turns"] or ["When will my parcel come?"]:
            if parsing.parse_address(turn) != {"line1": None, "landmark": None, "pincode": None}:
                assert safety.mask_for_llm(turn, name) is None, row["conversation_id"]
            for text in variants(turn, name):
                checked += 1
                masked = safety.mask_for_llm(text, name)
                if masked is None:
                    continue
                sent += 1
                assert not re.search(r"\d(?:[\s-]?\d){4,}", masked), (row["conversation_id"], masked)
                for part in name_parts:
                    assert part.lower() not in masked.lower(), (row["conversation_id"], masked)
                for value in private:
                    assert not value or value not in masked, (row["conversation_id"], masked)
    assert checked > 2000 and sent > 0  # the test really ran, and some text would have reached Gemini
