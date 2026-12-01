from dataclasses import replace

import pytest

from hesl.evidence import CONFIRMED, NEEDS_REVIEW, SUSPECT_BUDGET, category_evidence, normalize_purpose


def _by_source(ev):
    return {s.source: s for s in ev.sources}


def test_txn_2025_h2_018_is_confirmed_by_independent_sources(ledger):
    ev = category_evidence(ledger, "TXN-2025-H2-018")
    assert ev.current == "교육 운영비"
    assert ev.verdict == CONFIRMED
    assert ev.suggested == "채용·홍보비"
    src = _by_source(ev)
    assert src["원천 문서"].category == "채용·홍보비" and src["원천 문서"].refs == ["CLM-2025-H2-005"]
    assert {"TXN-2026-H1-018", "TXN-2026-H2-016"} <= set(src["같은 내역 이력"].refs)
    assert src["같은 일정 거래"].refs == ["TXN-2025-H2-019"]
    assert src["예산 연결"].independent is False
    assert ev.independent_support >= 3


def test_month_words_are_ignored_when_matching_history(ledger):
    assert normalize_purpose("3월 교육 실습 API 사용료") == normalize_purpose("10월 교육 실습 API 사용료")
    assert normalize_purpose("하반기 사무용품 구매") == "사무용품 구매"
    ev = category_evidence(ledger, "TXN-2026-H1-001")
    assert ev.verdict == CONFIRMED and ev.suggested == "API·클라우드비"
    assert _by_source(ev)["같은 거래처 이력"].category == "API·클라우드비"


def test_claim_uses_linked_transaction_as_source(ledger):
    ev = category_evidence(ledger, "CLM-2026-H2-008")
    assert _by_source(ev)["원천 문서"].refs == ["TXN-2026-H2-019"]
    assert ev.verdict == CONFIRMED and ev.suggested == "일반 운영비"


def test_weak_evidence_needs_review_instead_of_fix(ledger):
    ev = category_evidence(ledger, "PAY-2026-H2-018")
    assert ev.verdict == NEEDS_REVIEW
    assert ev.suggested is None
    assert ev.leaning == "외부 전문가비"
    assert _by_source(ev)["같은 일정 거래"].category is None  # EVT-017은 항목이 섞여 판단 보류


def test_error_budget_link_wrong_points_at_budget(ledger):
    # 정상 거래(채용 광고, 채용·홍보비)를 일부러 교육 운영비 예산에 잘못 연결
    txns = ledger.txns.copy()
    txns.loc[txns["거래 ID"] == "TXN-2025-H2-019", "예산 ID"] = "BUD-2025-H2-002"
    ev = category_evidence(replace(ledger, txns=txns), "TXN-2025-H2-019")
    assert ev.verdict == SUSPECT_BUDGET
    assert ev.suggested is None
    assert ev.leaning == "채용·홍보비"


def test_error_unknown_record(ledger):
    with pytest.raises(KeyError):
        category_evidence(ledger, "TXN-2099-H1-001")
