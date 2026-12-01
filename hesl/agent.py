"""권한 인식 질의 에이전트.

- LLM은 도구(function calling)를 골라 호출하고, 도구 결과만 근거로 답한다.
- 도구는 사용자 권한으로 필터된 Ledger만 본다. 권한 밖 요청은 도구가 거절한다.
- 답변의 금액·기록 ID를 도구 결과와 대조해, 근거 없는 값은 경고로 표시한다.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field

import pandas as pd

from hesl.finance import budget_status, fund_status
from hesl.llm import LLM
from hesl.loader import Ledger, find_record
from hesl.permissions import ALL, USERS, filter_ledger, visible_departments
from hesl.rag import RecordIndex
from hesl.rules import check_all

CURRENT_HALF = "2026-H2"
AS_OF = "2026-11-26"
MAX_STEPS = 6
ID_RE = re.compile(r"(?<![A-Za-z0-9])(?:BUD|TXN|CLM|PAY)-\d{4}-H[12]-\d{3}(?!\d)")  # 한글이 바로 붙어도 인식
DENIED_MSG = "조회 권한이 없습니다 (권한기준 POL-003/POL-004: 부서 담당자는 자기 부서 기록만 조회)."

TOOLS = [
    {"type": "function", "function": {
        "name": "get_fund_status",
        "description": "회사 전체 자금 현황: 기초 잔액, 수입, 지출, 현재 잔액, 승인 미지급, 지급 반영 잔액, 검토 전 요청, 남은 예상 입금.",
        "parameters": {"type": "object", "properties": {
            "half": {"type": "string", "description": "반기, 예: 2026-H2"}}, "required": ["half"]}}},
    {"type": "function", "function": {
        "name": "get_budget",
        "description": "예산 ID별 편성액·집행액·승인 미지급액·잔여 예산·미지급 반영 잔여 예산과 근거 ID.",
        "parameters": {"type": "object", "properties": {
            "half": {"type": "string", "description": "반기, 예: 2026-H2"},
            "department": {"type": "string", "description": "부서 이름 (선택)"},
            "category": {"type": "string", "description": "지출 항목 (선택), 예: 외부 전문가비"}},
            "required": ["half"]}}},
    {"type": "function", "function": {
        "name": "list_upcoming_payments",
        "description": "아직 지급되지 않은 정산요청·지급예정 건 (승인 대기, 승인 후 미지급)과 합계. 예산 ID나 예산의 지출 항목으로 좁힐 수 있다.",
        "parameters": {"type": "object", "properties": {
            "half": {"type": "string"},
            "budget_id": {"type": "string", "description": "예산 ID (선택)"},
            "category": {"type": "string", "description": "연결된 예산의 지출 항목 (선택)"}},
            "required": ["half"]}}},
    {"type": "function", "function": {
        "name": "calculate_sum",
        "description": "여러 금액의 합계를 계산한다. 합계가 필요하면 직접 더하지 말고 반드시 이 도구를 쓴다.",
        "parameters": {"type": "object", "properties": {
            "amounts": {"type": "array", "items": {"type": "number"}}}, "required": ["amounts"]}}},
    {"type": "function", "function": {
        "name": "search_records",
        "description": "거래·정산·지급예정·예산 기록을 의미 검색한다. 과거 비용, 비슷한 지출을 찾을 때 사용.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "k": {"type": "integer", "default": 8}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "get_record",
        "description": "기록 ID(BUD/TXN/CLM/PAY-...)로 원본 행 전체를 조회한다.",
        "parameters": {"type": "object", "properties": {
            "record_id": {"type": "string"}}, "required": ["record_id"]}}},
    {"type": "function", "function": {
        "name": "list_issues",
        "description": "정합성 점검에서 찾은 이상 항목(분류 불일치, 누락, 지연 정산, 조건부 지급 등).",
        "parameters": {"type": "object", "properties": {}}}},
]


@dataclass
class Answer:
    text: str
    evidence_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    denied: bool = False
    revised: bool = False  # 근거 없는 금액 때문에 한 번 다시 쓴 답변인지
    tool_log: list[dict] = field(default_factory=list)


def _jsonable(v):
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, pd.Timestamp):
        return f"{v:%Y-%m-%d}"
    if isinstance(v, float):
        if math.isnan(v):
            return None
        return int(v) if v.is_integer() else v
    if v is pd.NA or v is pd.NaT:
        return None
    if hasattr(v, "item"):  # numpy 스칼라
        return _jsonable(v.item())
    return v


def _numbers(obj, out: set[float]) -> set[float]:
    if isinstance(obj, dict):
        for x in obj.values():
            _numbers(x, out)
    elif isinstance(obj, list):
        for x in obj:
            _numbers(x, out)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out.add(float(obj))
    return out


AMOUNT_RE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(만\s*원|원)")


def find_unsupported_amounts(text: str, allowed: set[float]) -> list[str]:
    """답변 속 'N원 / N만원' 금액 중 도구 결과에 없는 것."""
    bad = []
    for num, unit in AMOUNT_RE.findall(text):
        value = float(num.replace(",", ""))
        if unit.startswith("만"):
            value *= 10_000
        if value >= 1_000 and value not in allowed:
            bad.append(f"{value:,.0f}원")
    return bad


class Agent:
    def __init__(self, llm: LLM, ledger: Ledger, user: str, index: RecordIndex):
        self.llm = llm
        self.user = user
        self.full = ledger
        self.view = filter_ledger(ledger, user)
        self.depts = visible_departments(ledger, user)
        self.index = index

    # ---------- 도구 ----------
    def _denied(self):
        return {"error": DENIED_MSG, "denied": True}

    def get_fund_status(self, half: str = CURRENT_HALF):
        if self.depts is not ALL:
            return {"error": "회사 전체 자금 현황은 회장·재무 담당자만 볼 수 있습니다 (POL-001/002).", "denied": True}
        s = fund_status(self.full, half)
        return {k: v for k, v in s.__dict__.items()}

    def get_budget(self, half: str = CURRENT_HALF, department: str | None = None, category: str | None = None):
        if department and self.depts is not ALL and department not in self.depts:
            return self._denied()
        df = budget_status(self.view, half)
        if department:
            df = df[df["사용 부서"] == department]
        if category:
            df = df[df["지출 항목"] == category]
        return {"half": half, "rows": df.to_dict("records")}

    def calculate_sum(self, amounts: list[float]):
        return {"amounts": amounts, "sum": float(sum(amounts))}

    def list_upcoming_payments(self, half: str = CURRENT_HALF, budget_id: str | None = None,
                               category: str | None = None):
        rows = self._upcoming(half)
        if budget_id:
            rows = [r for r in rows if r["예산 ID"] == budget_id]
        if category:
            budget_cat = self.full.budget.set_index("예산 ID")["지출 항목"]
            rows = [r for r in rows if budget_cat.get(r["예산 ID"]) == category]
        return {"half": half, "items": rows, "합계": float(sum(r["금액"] for r in rows))}

    def _upcoming(self, half: str) -> list[dict]:
        rows = []
        statuses = ["승인", "요청", "검토 중"]
        c = self.view.claims
        for _, r in c[(c["반기"] == half) & c["상태"].isin(statuses)].iterrows():
            rows.append({"ID": r["정산 ID"], "상태": r["상태"], "부서": r["요청 부서"], "내용": r["사용 목적"],
                         "금액": r["승인액"] if pd.notna(r["승인액"]) else r["요청액"],
                         "지급 예정일": r["지급 예정일"], "예산 ID": r["예산 ID"], "메모": r["처리 메모"]})
        p = self.view.payments
        for _, r in p[(p["반기"] == half) & p["상태"].isin(statuses)].iterrows():
            rows.append({"ID": r["지급예정 ID"], "상태": r["상태"], "부서": r["요청 부서"], "내용": r["지급 목적"],
                         "금액": r["승인액"] if pd.notna(r["승인액"]) else r["예정액"],
                         "지급 예정일": r["지급 예정일"], "예산 ID": r["예산 ID"], "메모": r["처리 메모"]})
        return rows

    def search_records(self, query: str, k: int = 8):
        hits = self.index.search(query, k=k, departments=self.depts)
        return {"results": [{"id": h.id, "department": h.department, "text": h.text,
                             "score": round(h.score, 3)} for h in hits]}

    def get_record(self, record_id: str):
        try:
            kind, row = find_record(self.view, record_id)
        except KeyError:
            return {"error": f"{record_id} 기록이 없거나 조회 권한이 없습니다.", "denied": True}
        return {"kind": kind, "record": row.to_dict()}

    def list_issues(self):
        return {"issues": [{"code": i.code, "record_id": i.record_id, "department": i.department,
                            "message": i.message} for i in check_all(self.view)]}

    # ---------- 대화 루프 ----------
    def _system_prompt(self) -> str:
        scope = "전체 부서" if self.depts is ALL else ", ".join(sorted(self.depts))
        return f"""너는 주식회사 헤이트슬롭의 재무·회계 도우미 '헤슬 장부'다.
사용자: {self.user} ({USERS[self.user]}), 조회 범위: {scope}. 데이터 기준일 {AS_OF}, 현재 반기 {CURRENT_HALF}.

규칙:
1. 금액·건수·날짜는 반드시 도구 결과에서만 가져온다. 합계는 calculate_sum 도구로 구하고, 추정하지 말며, 필요한 값이 없으면 없다고 말한다.
   예산 항목별 질문에는 list_upcoming_payments에 budget_id나 category를 넣어 해당 예산 건만 본다.
2. 금액은 '2,000,000원'처럼 원 단위 숫자와 쉼표로 쓴다.
3. 답변에 근거가 된 기록 ID(BUD-/TXN-/CLM-/PAY-...)를 반드시 적는다.
4. 도구가 권한 오류를 돌려주면 조회 권한이 없다고 안내하고 다른 방법으로 우회하지 않는다.
5. 처리 메모의 조건, 분류 불일치 같은 주의 사항이 있으면 함께 알려 준다.
   남은 예산을 물으면 '잔여 예산'과 승인 미지급을 뺀 '미지급 반영 잔여 예산'을 둘 다 구분해 알려 준다.
6. 한국어로 짧고 명확하게 답한다."""

    def _run_tool(self, name: str, args: dict):
        fn = getattr(self, name, None)
        if name not in {t["function"]["name"] for t in TOOLS} or fn is None:
            return {"error": f"알 수 없는 도구: {name}"}
        try:
            return _jsonable(fn(**args))
        except (KeyError, TypeError, ValueError) as e:
            return {"error": f"도구 실행 오류: {e}"}

    def ask(self, question: str, history: list[dict] | None = None) -> Answer:
        messages = [{"role": "system", "content": self._system_prompt()}, *(history or []),
                    {"role": "user", "content": question}]
        log: list[dict] = []
        text = self._loop(messages, log)
        answer = self._verify(text, log)
        bad_amounts = [w for w in answer.warnings if w.startswith("도구 결과에 없는 금액")]
        if bad_amounts:
            # 한 번만 스스로 고치게 한다: 근거 없는 금액을 알려주고 다시 쓰게 함
            messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": (
                "검증 결과 다음 금액은 도구 결과에 없습니다: " + ", ".join(w.split(": ", 1)[1] for w in bad_amounts)
                + ". 도구 결과에 있는 값만 쓰고, 합계가 필요하면 calculate_sum 도구를 써서 답변을 다시 작성하세요."
                " 확인할 수 없는 값은 '확인 불가'라고 쓰세요.")})
            answer = self._verify(self._loop(messages, log), log)
            answer.revised = True
        return answer

    def _loop(self, messages: list[dict], log: list[dict]) -> str:
        for _ in range(MAX_STEPS):
            msg = self.llm.chat(messages, tools=TOOLS)
            if not msg.tool_calls:
                return msg.content or ""
            messages.append({"role": "assistant", "content": msg.content, "tool_calls": [
                {"id": c.id, "type": "function",
                 "function": {"name": c.function.name, "arguments": c.function.arguments}}
                for c in msg.tool_calls]})
            for call in msg.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = self._run_tool(call.function.name, args)
                log.append({"tool": call.function.name, "args": args, "result": result})
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": json.dumps(result, ensure_ascii=False)})
        return "질문을 처리하는 데 단계가 너무 많이 필요합니다. 질문을 나눠서 다시 물어봐 주세요."

    def _verify(self, text: str, log: list[dict]) -> Answer:
        allowed = set()
        for entry in log:
            _numbers(entry["result"], allowed)
        warnings = [f"도구 결과에 없는 금액: {a}" for a in find_unsupported_amounts(text, allowed)]
        evidence = []
        for rid in dict.fromkeys(ID_RE.findall(text)):
            try:
                find_record(self.view, rid)
                evidence.append(rid)
            except KeyError:
                warnings.append(f"확인할 수 없는 기록 ID: {rid}")
        denied = any(isinstance(e["result"], dict) and e["result"].get("denied") for e in log)
        return Answer(text=text, evidence_ids=evidence, warnings=warnings, denied=denied, tool_log=log)
