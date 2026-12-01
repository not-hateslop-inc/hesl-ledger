import json

from hesl.agent import Agent, find_unsupported_amounts
from hesl.llm import LLM
from hesl.rag import RecordIndex, build_documents
from tests.fakes import FakeClient, fake_encoder, message, tool_call


def _agent(ledger, user, replies):
    client = FakeClient(replies)
    index = RecordIndex(build_documents(ledger), encoder=fake_encoder)
    return Agent(LLM(client=client, model="m"), ledger, user, index), client


def _tool_output(client, step):
    return json.loads(client.calls[step]["messages"][-1]["content"])


def test_demo_question_uses_budget_tool_and_cites_evidence(ledger):
    agent, client = _agent(ledger, "박헤슬", [
        message(tool_calls=[tool_call("get_budget", {"half": "2026-H2", "category": "외부 전문가비"})]),
        message("BUD-2026-H2-010의 미지급 반영 잔여 예산은 2,000,000원입니다. "
                "승인 미지급 1,200,000원은 PAY-2026-H2-018입니다."),
    ])
    ans = agent.ask("이번 반기 외부 전문가비 남은 예산이랑 앞으로 나갈 돈 알려줘")
    out = _tool_output(client, 1)
    assert out["rows"][0]["예산 ID"] == "BUD-2026-H2-010"
    assert out["rows"][0]["미지급 반영 잔여 예산"] == 2_000_000
    assert ans.evidence_ids == ["BUD-2026-H2-010", "PAY-2026-H2-018"]
    assert ans.warnings == []
    assert not ans.denied


def test_finance_user_gets_company_fund_status(ledger):
    agent, client = _agent(ledger, "이헤슬", [
        message(tool_calls=[tool_call("get_fund_status", {"half": "2026-H2"})]),
        message("현재 잔액은 15,385,000원입니다."),
    ])
    ans = agent.ask("지금 잔액 얼마야?")
    assert _tool_output(client, 1)["balance"] == 15_385_000
    assert ans.warnings == []


def test_search_tool_returns_only_visible_records(ledger):
    agent, client = _agent(ledger, "김헤슬", [
        message(tool_calls=[tool_call("search_records", {"query": "해커톤 멘토 용역"})]),
        message("관련 기록이 없습니다."),
    ])
    agent.ask("해커톤 멘토 비용?")
    hits = _tool_output(client, 1)["results"]
    assert all(h["department"] == "교육·지식관리부" for h in hits)


def test_amount_check_accepts_man_won_units():
    assert find_unsupported_amounts("잔여는 200만원입니다", {2_000_000}) == []


def test_sum_tool_and_upcoming_filter_make_totals_citable(ledger):
    agent, client = _agent(ledger, "박헤슬", [
        message(tool_calls=[tool_call("list_upcoming_payments", {"half": "2026-H2", "budget_id": "BUD-2026-H2-010"})]),
        message(tool_calls=[tool_call("calculate_sum", {"amounts": [1_000_000, 1_200_000]}, "call_2")]),
        message("집행 합계는 2,200,000원, 앞으로 나갈 돈은 1,200,000원입니다."),
    ])
    ans = agent.ask("합계 알려줘")
    upcoming = _tool_output(client, 1)
    assert [i["ID"] for i in upcoming["items"]] == ["PAY-2026-H2-018"]
    assert upcoming["합계"] == 1_200_000
    assert _tool_output(client, 2)["sum"] == 2_200_000
    assert ans.warnings == []


def test_unsupported_amount_triggers_one_rewrite(ledger):
    agent, client = _agent(ledger, "박헤슬", [
        message(tool_calls=[tool_call("get_budget", {"half": "2026-H2", "category": "외부 전문가비"})]),
        message("남은 예산은 3,500,000원입니다."),
        message("미지급 반영 잔여 예산은 2,000,000원입니다 (BUD-2026-H2-010)."),
    ])
    ans = agent.ask("남은 예산?")
    assert "3,500,000원" in client.calls[2]["messages"][-1]["content"]
    assert ans.revised
    assert ans.warnings == []
    assert ans.text.startswith("미지급 반영")


def test_error_other_department_is_denied(ledger):
    agent, client = _agent(ledger, "박헤슬", [
        message(tool_calls=[tool_call("get_budget", {"half": "2026-H2", "department": "교육·지식관리부"})]),
        message("교육·지식관리부 예산은 조회 권한이 없습니다."),
    ])
    ans = agent.ask("교육·지식관리부 예산은?")
    assert "error" in _tool_output(client, 1)
    assert ans.denied


def test_error_fund_status_denied_for_department_user(ledger):
    agent, client = _agent(ledger, "박헤슬", [
        message(tool_calls=[tool_call("get_fund_status", {"half": "2026-H2"})]),
        message("회사 전체 잔액은 볼 수 없습니다."),
    ])
    ans = agent.ask("회사 잔액?")
    assert ans.denied


def test_error_made_up_amount_is_flagged(ledger):
    agent, _ = _agent(ledger, "박헤슬", [
        message(tool_calls=[tool_call("get_budget", {"half": "2026-H2", "category": "외부 전문가비"})]),
        message("남은 예산은 3,500,000원입니다."),
        message("다시 봐도 3,500,000원입니다."),  # 재작성 후에도 근거 없음
    ])
    ans = agent.ask("남은 예산?")
    assert any("3,500,000" in w for w in ans.warnings)


def test_error_unknown_or_hidden_record_id_not_cited(ledger):
    agent, _ = _agent(ledger, "박헤슬", [
        message("TXN-2026-H2-013 기록을 참고하세요."),  # 교육·지식관리부 기록 → 박헤슬은 볼 수 없음
    ])
    ans = agent.ask("아무거나")
    assert ans.evidence_ids == []
    assert any("TXN-2026-H2-013" in w for w in ans.warnings)
