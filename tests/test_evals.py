"""Phase 8 "Done when", as tests: evals/run_samples.py replays our hard cases, and the client's 300
samples when client/ is here (it is never committed). Both run against the fake TMS, with Gemini off,
so this is the floor the app keeps when Gemini is down."""

# ==========================================
# 1. SETUP
# ==========================================
from typing import Any

import pytest

from evals import run_samples
from src import conversation, replies

PLAN_CATEGORIES = {
    "dates", "unserviceable_pincode", "change_of_mind", "two_problems", "reason_differs",
    "address_in_script", "language_switch", "discount_trick",
}


@pytest.fixture
def eval_tms(clean_db: str, fake: dict[str, Any]) -> dict[str, Any]:
    """The fake TMS on the eval's own day, Thursday 24 Dec, with an empty database."""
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
