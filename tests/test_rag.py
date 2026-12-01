from hesl.permissions import ALL
from hesl.rag import RecordIndex, build_documents
from tests.fakes import fake_encoder


def test_documents_cover_all_record_types(ledger):
    docs = build_documents(ledger)
    prefixes = {d.id.split("-")[0] for d in docs}
    assert prefixes == {"BUD", "TXN", "CLM", "PAY"}
    doc = next(d for d in docs if d.id == "PAY-2026-H2-018")
    assert "산학협력" in doc.text and "조건" in doc.text
    assert doc.department == "운영·기획부"


def test_search_finds_relevant_records(ledger):
    index = RecordIndex(build_documents(ledger), encoder=fake_encoder)
    hits = index.search("해커톤 행사 비용", k=5)
    assert len(hits) == 5
    assert any("해커톤" in h.text for h in hits[:3])
    assert hits[0].score >= hits[-1].score


def test_search_respects_department_scope(ledger):
    index = RecordIndex(build_documents(ledger), encoder=fake_encoder)
    hits = index.search("교육 실습 API 사용료", k=10, departments={"운영·기획부"})
    assert hits and all(h.department == "운영·기획부" for h in hits)


def test_full_scope_searches_everything(ledger):
    index = RecordIndex(build_documents(ledger), encoder=fake_encoder)
    hits = index.search("교육 실습 API 사용료", k=3, departments=ALL)
    assert all(h.department == "교육·지식관리부" for h in hits)


def test_error_empty_query_returns_nothing(ledger):
    index = RecordIndex(build_documents(ledger), encoder=fake_encoder)
    assert index.search("   ", k=5) == []
