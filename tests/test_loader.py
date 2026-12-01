import openpyxl
import pandas as pd
import pytest

from hesl.loader import load_ledger


def test_loads_all_tables_with_expected_sizes(ledger):
    assert len(ledger.summary) == 3
    assert len(ledger.budget) == 30
    assert len(ledger.txns) == 90
    assert len(ledger.claims) == 26
    assert len(ledger.payments) == 51
    assert len(ledger.policies) == 12


def test_summary_is_indexed_by_half_with_numeric_values(ledger):
    row = ledger.summary.loc["2026-H2"]
    assert row["실제 수입"] == 16_500_000
    assert row["승인된 미지급액"] == 1_548_000


def test_money_and_date_columns_are_typed(ledger):
    assert pd.api.types.is_numeric_dtype(ledger.txns["금액"])
    assert pd.api.types.is_datetime64_any_dtype(ledger.txns["거래일"])
    assert pd.api.types.is_datetime64_any_dtype(ledger.payments["지급 예정일"])


def test_blank_cells_become_missing_not_empty_string(ledger):
    row = ledger.txns.set_index("거래 ID").loc["TXN-2026-H1-019"]
    assert pd.isna(row["거래 내역"])


def test_claims_and_payments_get_half_from_budget_id(ledger):
    assert ledger.claims.set_index("정산 ID").loc["CLM-2026-H2-002", "반기"] == "2026-H2"
    assert ledger.payments.set_index("지급예정 ID").loc["PAY-2025-H2-001", "반기"] == "2025-H2"


def test_find_record_by_any_id(ledger):
    from hesl.loader import find_record
    kind, row = find_record(ledger, "PAY-2026-H2-018")
    assert kind == "지급예정"
    assert row["승인액"] == 1_200_000
    assert find_record(ledger, "BUD-2026-H2-010")[0] == "예산"


def test_error_find_unknown_record(ledger):
    from hesl.loader import find_record
    with pytest.raises(KeyError):
        find_record(ledger, "TXN-9999-H1-001")


def test_error_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_ledger(tmp_path / "nope.xlsx")


def test_error_missing_required_sheet(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.title = "예산"
    path = tmp_path / "partial.xlsx"
    wb.save(path)
    with pytest.raises(ValueError, match="거래내역"):
        load_ledger(path)
