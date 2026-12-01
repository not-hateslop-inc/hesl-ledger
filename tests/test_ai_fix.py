import pytest

from hesl.ai_fix import categories, draft_supplement_request, suggest_category
from hesl.evidence import CONFIRMED, NEEDS_REVIEW
from hesl.llm import LLM, LLMError
from hesl.rules import check_all
from tests.fakes import FakeClient


def _issue(ledger, record_id, code):
    return next(i for i in check_all(ledger) if i.record_id == record_id and i.code == code)


def test_categories_come_from_budget_sheet(ledger):
    cats = categories(ledger)
    assert "채용·홍보비" in cats and "외부 전문가비" in cats
    assert len(cats) == len(set(cats))


def test_suggestion_category_comes_from_evidence_and_ai_explains(ledger):
    client = FakeClient(['{"explanation": "원천 정산과 과거 같은 지출이 모두 채용·홍보비입니다."}'])
    s = suggest_category(LLM(client=client, model="m"), ledger, _issue(ledger, "TXN-2025-H2-018", "CATEGORY_MISMATCH"))
    assert s.verdict == CONFIRMED
    assert s.category == "채용·홍보비"
    assert s.reason.startswith("원천 정산")
    prompt = client.calls[0]["messages"][-1]["content"]
    assert "CLM-2025-H2-005" in prompt and CONFIRMED in prompt


def test_ai_cannot_override_evidence_category(ledger):
    client = FakeClient(['{"category": "회식비", "explanation": "회식비로 보입니다."}'])
    s = suggest_category(LLM(client=client, model="m"), ledger, _issue(ledger, "TXN-2025-H2-018", "CATEGORY_MISMATCH"))
    assert s.category == "채용·홍보비"


def test_weak_evidence_gives_no_category(ledger):
    client = FakeClient(['{"explanation": "거래처 이력만으로는 판단이 어려워 담당자 확인이 필요합니다."}'])
    s = suggest_category(LLM(client=client, model="m"), ledger, _issue(ledger, "PAY-2026-H2-018", "CATEGORY_MISMATCH"))
    assert s.verdict == NEEDS_REVIEW
    assert s.category is None


def test_supplement_request_mentions_missing_fields(ledger):
    client = FakeClient(['{"message": "CLM-2026-H2-003 건의 증빙 참조를 입력해 주세요."}'])
    text = draft_supplement_request(LLM(client=client, model="m"), ledger, _issue(ledger, "CLM-2026-H2-003", "MISSING_FIELD"))
    assert "증빙" in text
    assert "POL-011" in client.calls[0]["messages"][0]["content"]


def test_error_empty_explanation(ledger):
    client = FakeClient(['{"explanation": ""}'])
    with pytest.raises(LLMError):
        suggest_category(LLM(client=client, model="m"), ledger, _issue(ledger, "TXN-2025-H2-018", "CATEGORY_MISMATCH"))


def test_error_wrong_issue_type(ledger):
    with pytest.raises(ValueError):
        suggest_category(LLM(client=FakeClient([]), model="m"), ledger, _issue(ledger, "CLM-2026-H2-002", "LATE_CLAIM"))
