import pytest

from hesl.budget_plan import CONFIRMED_LINE, REVIEW_LINE, explain_plan, plan_lines, plan_table, to_markdown
from hesl.llm import LLM, LLMError
from tests.fakes import FakeClient


def _line(lines, dept, cat):
    return next(l for l in lines if l.department == dept and l.category == cat)


def test_one_line_per_department_and_category(ledger):
    lines = plan_lines(ledger)
    assert len(lines) == 10
    ext = _line(lines, "운영·기획부", "외부 전문가비")
    assert ext.budget_ids == ["BUD-2025-H2-010", "BUD-2026-H1-010", "BUD-2026-H2-010"]
    # 사용액 = 집행액 + 승인된 미지급액
    assert [h["사용"] for h in ext.history] == [1_990_000, 2_487_500, 3_400_000]
    assert ext.history[-1]["편성"] == 5_400_000


def test_proposal_is_weighted_average_with_buffer(ledger):
    ext = _line(plan_lines(ledger), "운영·기획부", "외부 전문가비")
    # 0.2*1,990,000 + 0.3*2,487,500 + 0.5*3,400,000 = 2,844,250 → ×1.1 → 10만원 올림
    assert ext.proposed == 3_200_000
    assert ext.change == 3_200_000 - 5_400_000
    assert "PAY-2026-H2-018" in ext.evidence_ids and "BUD-2026-H2-010" in ext.evidence_ids


def test_unresolved_mismatch_marks_line_for_review(ledger):
    lines = plan_lines(ledger)
    ext = _line(lines, "운영·기획부", "외부 전문가비")
    assert ext.status == REVIEW_LINE
    assert ext.uncertain == 1_200_000
    assert any("PAY-2026-H2-018" in n and "조건" in n for n in ext.notes)
    assert _line(lines, "교육·지식관리부", "개발 도구비").status == CONFIRMED_LINE


def test_accepted_correction_confirms_line(ledger):
    before = _line(plan_lines(ledger), "운영·기획부", "채용·홍보비")
    after = _line(plan_lines(ledger, corrections={"TXN-2025-H2-018": "채용·홍보비"}), "운영·기획부", "채용·홍보비")
    assert before.status == REVIEW_LINE
    assert after.status == CONFIRMED_LINE
    assert any("정정 반영" in n for n in after.notes)


def test_department_filter(ledger):
    lines = plan_lines(ledger, departments={"운영·기획부"})
    assert {l.department for l in lines} == {"운영·기획부"}
    assert len(lines) == 3


def test_table_and_markdown_export(ledger):
    lines = plan_lines(ledger)
    df = plan_table(lines)
    assert {"부서", "항목", "2026-H2 편성", "2027-H1 제안", "증감", "상태"} <= set(df.columns)
    assert df["2027-H1 제안"].sum() == sum(l.proposed for l in lines)
    md = to_markdown(lines, summary="요약입니다", reasons={lines[0].key: "사유입니다"})
    assert "# 2027-H1 예산안 초안" in md and "요약입니다" in md and "사유입니다" in md
    assert "BUD-2026-H2-010" in md


def test_lines_match_raw_sheet_cells(ledger):
    """로더를 거치지 않고 엑셀 원본 셀로 다시 계산한 값과 10줄 모두 같아야 한다."""
    import math
    import openpyxl
    from tests.conftest import DATA

    rows = list(openpyxl.load_workbook(DATA, data_only=True)["예산"].iter_rows(values_only=True))
    head = next(i for i, r in enumerate(rows) if r and r[0] == "예산 ID")
    raw = {}
    for r in rows[head + 1:]:
        if r and isinstance(r[0], str) and r[0].startswith("BUD-"):
            d = dict(zip(rows[head], r))
            used = float(d["집행액"] or 0) + float(d["승인된 미지급액"] or 0)
            raw.setdefault((d["사용 부서"], d["지출 항목"]), []).append((d["반기"], float(d["편성액"]), used))
    lines = plan_lines(ledger)
    assert len(lines) == len(raw) == 10
    for l in lines:
        hs = sorted(raw[(l.department, l.category)])
        weighted = 0.2 * hs[0][2] + 0.3 * hs[1][2] + 0.5 * hs[2][2]
        proposed = math.ceil(round(weighted * 1.1, 2) / 100_000) * 100_000
        assert [h["사용"] for h in l.history] == [u for _, _, u in hs]
        assert l.history[-1]["편성"] == hs[-1][1]
        assert l.proposed == proposed and l.change == proposed - hs[-1][1]
    assert sum(l.proposed for l in lines) == 15_600_000


def test_markdown_without_ai_reasons_does_not_claim_ai(ledger):
    lines = plan_lines(ledger)
    assert "AI" not in to_markdown(lines)
    assert "AI가 기록을 근거로" in to_markdown(lines, summary="요약", reasons={lines[0].key: "사유"})


def test_markdown_states_unit_as_of_and_minus_sign(ledger):
    md = to_markdown(plan_lines(ledger), as_of="2026-11-26")
    assert "단위: 원" in md
    assert "2026-11-26 기준" in md
    assert "−800,000" in md and "| -" not in md and "(-" not in md


def test_ai_explains_changes_and_amounts_are_checked(ledger):
    lines = plan_lines(ledger, departments={"운영·기획부"})
    key = _line(lines, "운영·기획부", "외부 전문가비").key
    reply = ('{"summary": "운영·기획부는 총 3개 항목입니다.", "reasons": {"%s": '
             '"2026-H2 사용액 3,400,000원 중 조건부 1,200,000원이 있어 3,200,000원을 제안합니다. 999,999원"}}' % key)
    client = FakeClient([reply])
    n = explain_plan(LLM(client=client, model="m"), lines)
    assert n.summary.startswith("운영·기획부")
    assert "3,200,000원" in n.reasons[key]
    assert n.warnings == ["999,999원"]  # 표에 없는 금액
    prompt = client.calls[0]["messages"][-1]["content"]
    assert "산학협력 프로그램 기획 자문 완료금" in prompt  # 주요 지출 내용을 근거로 전달


def test_error_ai_reply_without_reasons(ledger):
    client = FakeClient(['{"summary": "요약"}'])
    with pytest.raises(LLMError):
        explain_plan(LLM(client=client, model="m"), plan_lines(ledger))


def test_error_unknown_correction_record(ledger):
    with pytest.raises(KeyError):
        plan_lines(ledger, corrections={"TXN-2099-H1-001": "일반 운영비"})
