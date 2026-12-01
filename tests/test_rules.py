from dataclasses import replace

from hesl.rules import check_all

EXPECTED = {
    ("CATEGORY_MISMATCH", "TXN-2025-H2-018"),
    ("CATEGORY_MISMATCH", "TXN-2026-H1-001"),
    ("CATEGORY_MISMATCH", "CLM-2026-H2-008"),
    ("CATEGORY_MISMATCH", "PAY-2026-H2-018"),
    ("MISSING_FIELD", "TXN-2026-H1-019"),
    ("MISSING_FIELD", "CLM-2025-H2-001"),
    ("MISSING_FIELD", "CLM-2026-H2-003"),
    ("MISSING_FIELD", "PAY-2026-H2-019"),
    ("MISSING_LINK", "PAY-2026-H2-003"),
    ("LATE_CLAIM", "CLM-2026-H2-002"),
    ("CONDITIONAL_PAYMENT", "PAY-2026-H2-018"),
}


def test_finds_exactly_the_known_issues(ledger):
    found = {(i.code, i.record_id) for i in check_all(ledger)}
    assert found == EXPECTED


def test_category_mismatch_suggests_budget_category(ledger):
    issue = next(i for i in check_all(ledger) if i.record_id == "TXN-2025-H2-018")
    assert issue.detail["기록 항목"] == "교육 운영비"
    assert issue.detail["예산 항목"] == "채용·홍보비"
    assert issue.detail["예산 ID"] == "BUD-2025-H2-007"


def test_issue_carries_department_and_message(ledger):
    issue = next(i for i in check_all(ledger) if i.record_id == "CLM-2026-H2-002")
    assert issue.department == "운영·기획부"
    assert "31일" in issue.message


def test_approval_violation_detected_when_large_claim_approved_by_finance(ledger):
    claims = ledger.claims.copy()
    idx = claims.index[claims["정산 ID"] == "CLM-2026-H1-003"][0]  # 375,000원, 원래 노헤슬 승인
    claims.loc[idx, "승인자"] = "이헤슬"
    issues = check_all(replace(ledger, claims=claims))
    assert ("APPROVAL_VIOLATION", "CLM-2026-H1-003") in {(i.code, i.record_id) for i in issues}


def test_error_empty_ledger_has_no_issues(ledger):
    empty = replace(
        ledger,
        txns=ledger.txns.iloc[0:0],
        claims=ledger.claims.iloc[0:0],
        payments=ledger.payments.iloc[0:0],
    )
    assert check_all(empty) == []
