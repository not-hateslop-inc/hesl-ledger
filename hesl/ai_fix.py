"""정합성 점검에서 찾은 항목에 대해 AI가 정정안과 보완 요청 문구를 만든다.

- 분류 정정: 항목은 evidence.py의 근거 판정이 정한다. AI는 근거 표를 받아 판정 이유만 설명한다.
- 보완 요청: 누락 필드와 POL-011 규칙을 근거로 요청자에게 보낼 문구를 만든다.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from hesl.evidence import CategoryEvidence, category_evidence
from hesl.llm import LLM, LLMError
from hesl.loader import Ledger, find_record
from hesl.rules import Issue

EXPLAIN_SYSTEM = """너는 회사 재무·회계 담당자를 돕는 검토 도우미다.
분류 불일치 기록에 대해 코드가 모은 '근거 표'와 '판정'이 주어진다. 판정과 제안 항목은 이미 정해졌고 너는 바꿀 수 없다.
담당자가 바로 이해하도록 판정 이유를 2~3문장 한국어로 설명한다.
- 어떤 근거가 판정을 뒷받침하는지 기록 ID를 들어 설명한다.
- 판정이 '확인 필요'나 '예산 연결 의심'이면 무엇을 확인해야 하는지 구체적으로 적는다.
- 근거 표에 없는 사실이나 금액은 쓰지 않는다.
JSON으로만 답한다: {"explanation": "<설명>"}"""

SUPPLEMENT_SYSTEM = """너는 재무·회계부 담당자 이헤슬을 대신해 보완 요청 메시지를 쓴다.
근거 규칙 POL-011: 필요한 사용 목적·증빙 정보가 미비하면 보완 사유를 기록하고 보완을 요청한 뒤 재검토한다.
요청자에게 보낼 정중하고 짧은 한국어 메시지(3문장 이내)를 쓴다. 기록 ID, 비어 있는 항목, 무엇을 입력해야 하는지를 포함한다.
금액은 주어진 값만 쓴다. JSON으로만 답한다: {"message": "<메시지>"}"""


@dataclass(frozen=True)
class Suggestion:
    record_id: str
    current: str
    category: str | None     # 정정 제안일 때만 값이 있음 (근거가 결정, AI는 바꾸지 못함)
    verdict: str
    reason: str              # AI 설명
    evidence: CategoryEvidence


def categories(ledger: Ledger) -> list[str]:
    return sorted(ledger.budget["지출 항목"].dropna().unique())


def _describe(row: pd.Series) -> str:
    return "\n".join(
        f"- {k}: {v:%Y-%m-%d}" if isinstance(v, pd.Timestamp) else f"- {k}: {v}"
        for k, v in row.items() if pd.notna(v)
    )


def suggest_category(llm: LLM, ledger: Ledger, issue: Issue) -> Suggestion:
    if issue.code != "CATEGORY_MISMATCH":
        raise ValueError(f"분류 정정 대상이 아닙니다: {issue.code}")
    ev = category_evidence(ledger, issue.record_id)
    _, row = find_record(ledger, issue.record_id)
    table = "\n".join(
        f"- [{'독립 근거' if s.independent else '참고(예산)'}] {s.source}: {s.category or '판단 보류'} — {s.note} "
        f"(기록: {', '.join(s.refs[:6])})"
        for s in ev.sources
    )
    user = (
        f"[지출 기록 {issue.record_id}]\n{_describe(row)}\n\n"
        f"[현재 항목] {ev.current}\n[판정] {ev.verdict}\n"
        f"[제안 항목] {ev.suggested or '없음'}\n[독립 근거 다수 의견] {ev.leaning or '없음'}\n\n"
        f"[근거 표]\n{table}"
    )
    data = llm.json(EXPLAIN_SYSTEM, user)
    explanation = data.get("explanation")
    if not isinstance(explanation, str) or not explanation.strip():
        raise LLMError("AI 설명이 비어 있습니다")
    return Suggestion(
        record_id=issue.record_id,
        current=ev.current,
        category=ev.suggested,
        verdict=ev.verdict,
        reason=explanation.strip(),
        evidence=ev,
    )


def draft_supplement_request(llm: LLM, ledger: Ledger, issue: Issue) -> str:
    _, row = find_record(ledger, issue.record_id)
    user = f"[문제]\n{issue.message}\n\n[기록 {issue.record_id}]\n{_describe(row)}"
    data = llm.json(SUPPLEMENT_SYSTEM, user)
    text = data.get("message")
    if not isinstance(text, str) or not text.strip():
        raise LLMError("보완 요청 문구가 비어 있습니다")
    return text.strip()
