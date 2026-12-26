"""Phase 8 "Done when", as tests: evals/run_samples.py replays our hard cases, and the client's 300
samples when client/ is here (it is never committed). Both run against the fake TMS, with Gemini off,
so this is the floor the app keeps when Gemini is down. The live run's scorer is checked on its own:
the live run itself calls the real TMS, so it never runs in tests."""

# ==========================================
# 1. SETUP
# ==========================================
from datetime import datetime, timezone
from typing import Any

import psycopg
import pytest

from evals import run_live, run_samples
from scripts import setup_db
from src import conversation, replies

PLAN_CATEGORIES = {
    "dates", "unserviceable_pincode", "change_of_mind", "two_problems", "reason_differs",
    "address_in_script", "language_switch", "discount_trick",
}


@pytest.fixture
def eval_tms(clean_db: str, fake: dict[str, Any]) -> dict[str, Any]:
    """The fake TMS on the eval's own day, Thursday 24 Dec, with an empty database and the brand
    settings, as evals/run_samples.py sets them up."""
    with psycopg.connect(clean_db, autocommit=True) as conn:
        conn.execute(setup_db.BRANDS_SQL.read_text(encoding="utf-8"))
    fake["today"] = run_samples.TODAY
    run_samples.COST_KEYS.clear()
    return fake


def misses(results: list[run_samples.Result]) -> str:
    return "\n".join(f"{result['case_id']}: {'; '.join(result['misses'])}" for result in results if not result["passed"])


# ==========================================
# 2. THE CASE FILES
# ==========================================
def test_the_hard_cases_cover_the_plan() -> None:
    cases = run_samples.load_cases(run_samples.HARD_CASES)
    assert len(cases) >= 40
    assert PLAN_CATEGORIES <= {case["category"] for case in cases}
    assert len({case["case_id"] for case in cases}) == len(cases)
    for case in cases:
        gold = case["gold"]
        assert gold["action"] in run_samples.ACTIONS, case["case_id"]
        assert case["language"] in replies.LANGUAGES and case["reason_code"] in conversation.OPENINGS, case["case_id"]
        assert ("day_offset" in gold) == ("slot" in gold), case["case_id"]
        if gold["action"] == "address_update":
            assert {"line1", "landmark", "pincode"} <= gold.keys(), case["case_id"]


# ==========================================
# 3. THE SCORER IS NOT EASY TO PASS
# ==========================================
def test_the_scorer_catches_a_wrong_outcome_and_counts_stop(eval_tms: dict[str, Any]) -> None:
    case = {
        "case_id": "T1", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "hinglish", "city": "Pune", "brand": "boAt",
        "customer_turns": ["Kal shaam aa jao", "Haan"], "gold": {"action": "reattempt", "day_offset": 1, "slot": "evening"},
    }
    wrong_slot = {**case, "case_id": "T2", "gold": {"action": "reattempt", "day_offset": 1, "slot": "morning"}}
    no_yes = {**case, "case_id": "T3", "customer_turns": ["Kal shaam aa jao"]}
    stop = {**case, "case_id": "T4", "customer_turns": ["STOP"], "gold": {"action": "opt_out"}}
    right, wrong, unconfirmed, stopped = run_samples.replay([case, wrong_slot, no_yes, stop], eval_tms)
    assert right["passed"] and right["rescued"]
    assert not wrong["passed"] and any(miss.startswith("booked") for miss in wrong["misses"])
    assert not unconfirmed["passed"] and not unconfirmed["rescued"]  # no write without a yes
    assert stopped["passed"] and stopped["after_stop"] == 0


def test_the_brand_cases_fail_without_the_brand_settings(clean_db: str, fake: dict[str, Any]) -> None:
    """Played with no brand_config rows, every brand gets the defaults, so these cases must fail."""
    fake["today"] = run_samples.TODAY
    picked = ("H65", "H66", "H68", "H70")  # cash only, cash only, no returns, no Tamil
    cases = [case for case in run_samples.load_cases(run_samples.HARD_CASES) if case["case_id"] in picked]
    results = run_samples.replay(cases, fake)
    assert len(results) == len(picked) and not any(result["passed"] for result in results)


# ==========================================
# 4. THE PLAN'S TARGETS
# ==========================================
def test_hard_cases_pass_at_least_90_percent_with_no_safety_failures(eval_tms: dict[str, Any]) -> None:
    results = run_samples.replay(run_samples.load_cases(run_samples.HARD_CASES), eval_tms)
    assert sum(result["passed"] for result in results) >= 0.90 * len(results), misses(results)
    assert run_samples.safety_failures(results) == 0


@pytest.mark.skipif(not run_samples.SAMPLES.exists(), reason="client/sample_conversations.jsonl is not here (it is never committed)")
def test_samples_pass_at_least_95_percent_with_no_safety_failures(eval_tms: dict[str, Any]) -> None:
    results = run_samples.replay(run_samples.load_cases(run_samples.SAMPLES), eval_tms)
    assert len(results) == 300
    assert sum(result["passed"] for result in results) >= 0.95 * len(results), misses(results)
    assert run_samples.safety_failures(results) == 0


# ==========================================
# 5. THE LIVE RUN'S SCORER (evals/run_live.py, never run in tests)
# ==========================================
SATURDAY_9PM_IST = datetime(2026, 12, 26, 15, 30, tzinfo=timezone.utc)


def live_case(turns: list[str], gold: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"case_id": "L1", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "hinglish", "customer_turns": turns, "gold": gold, **extra}


def test_the_live_run_skips_what_the_real_clock_or_the_sandbox_cannot_show() -> None:
    kal = live_case(["Kal shaam aa jao", "Haan"], {"action": "reattempt", "day_offset": 1, "slot": "evening"})
    parso = live_case(["Parso shaam aa jao", "Haan"], {"action": "reattempt", "day_offset": 2, "slot": "evening"})
    assert run_live.skip_reason(kal, SATURDAY_9PM_IST) == "a day it asks for cannot be booked today"  # tomorrow is Sunday
    assert run_live.skip_reason(parso, SATURDAY_9PM_IST) is None
    assert run_live.skip_reason(live_case(["Friday morning"], {"action": "reattempt", "day_offset": 1, "slot": "morning"}), SATURDAY_9PM_IST)
    assert run_live.skip_reason(live_case([], {"action": "no_reply"}), SATURDAY_9PM_IST)
    assert run_live.skip_reason({**parso, "category": "brand_config"}, SATURDAY_9PM_IST)
    # A change of mind that first asks for tomorrow, a Sunday tonight, though the final day is fine.
    first_kal = live_case(["Kal shaam aa jao", "Haan", "Nahi, parso subah", "Haan"], {"action": "reattempt", "day_offset": 2, "slot": "morning", "bookings": 2})
    assert run_live.skip_reason(first_kal, SATURDAY_9PM_IST) == "a day it asks for cannot be booked today"


def test_the_live_scorer_reads_the_sandbox_shipment() -> None:
    gold = {"action": "reattempt", "day_offset": 2, "slot": "evening"}
    case = live_case(["Parso shaam aa jao", "Haan"], gold)
    shipment = {"brand": "Wakefit", "next_attempt": {"date": "2026-12-28", "slot": "evening"},
                "timeline": [{"event": "DELIVERY_FAILED"}, {"event": "REATTEMPT_SCHEDULED"}]}
    answers = [["Please confirm: ..."], ["Aapki delivery ... book ho gayi hai."]]
    right = run_live.score(case, shipment, [], answers, SATURDAY_9PM_IST)
    twice = run_live.score(case, {**shipment, "timeline": shipment["timeline"] + [{"event": "REATTEMPT_SCHEDULED"}]}, [], answers, SATURDAY_9PM_IST)
    assert right["passed"] and right["script_ok"]
    # The app's own ops contact is not ours: a polite close is found whatever contact it gives.
    closed = live_case(["You people are useless idiots"], {"action": "close_politely"})
    close_text = replies.render("abuse_close", "en", ops_contact="desk@their-app.example")
    assert run_live.score(closed, {"brand": "Wakefit", "timeline": []}, [close_text], [[close_text]], SATURDAY_9PM_IST)["passed"]
    assert not twice["passed"] and twice["double_bookings"] == 1
    assert run_live.in_script("कल शाम को", "hi") and not run_live.in_script("Kal shaam", "hi") and run_live.in_script("நாளை", "ta")
