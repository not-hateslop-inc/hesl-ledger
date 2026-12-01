import pytest

from hesl.finance import budget_status, fund_status, reconcile


def test_current_half_fund_status_matches_sheet(ledger):
    s = fund_status(ledger, "2026-H2")
    assert s.opening == 11_000_000
    assert s.income == 16_500_000
    assert s.expense == 12_115_000
    assert s.balance == 15_385_000
    assert s.approved_unpaid == 1_548_000
    assert s.balance_after_unpaid == 13_837_000
    assert s.pending_review == 195_000
    assert s.expected_income_remaining == 4_500_000


def test_past_halves_chain_opening_balance(ledger):
    assert fund_status(ledger, "2026-H1").opening == 8_000_000
    assert fund_status(ledger, "2026-H1").balance == 11_000_000


def test_budget_status_for_demo_line(ledger):
    row = budget_status(ledger, "2026-H2").set_index("예산 ID").loc["BUD-2026-H2-010"]
    assert row["편성액"] == 5_400_000
    assert row["집행액"] == 2_200_000
    assert row["승인된 미지급액"] == 1_200_000
    assert row["미지급 반영 잔여 예산"] == 2_000_000
    assert set(row["근거 ID"]) == {"TXN-2026-H2-024", "TXN-2026-H2-025", "PAY-2026-H2-018"}


def test_recomputed_values_match_sheet_for_all_halves(ledger):
    for half in ["2025-H2", "2026-H1", "2026-H2"]:
        assert reconcile(ledger, half) == []


def test_unpaid_list_contains_pending_items(ledger):
    s = fund_status(ledger, "2026-H2")
    assert {"CLM-2026-H2-002", "PAY-2026-H2-003", "PAY-2026-H2-018"} == set(s.unpaid_ids)


def test_error_unknown_half(ledger):
    with pytest.raises(KeyError):
        fund_status(ledger, "2030-H1")
