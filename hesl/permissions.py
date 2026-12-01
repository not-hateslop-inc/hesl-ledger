"""권한기준 시트를 해석해 사용자별로 볼 수 있는 데이터만 남긴다.

권한 필터는 LLM 앞단(데이터 계층)에서 적용한다. 필터된 Ledger만 AI 도구에 넘긴다.
"""
from __future__ import annotations

from dataclasses import replace

from hesl.loader import Ledger

ALL = frozenset({"*"})  # 전체 부서 조회 표시

USERS = {
    "노헤슬": "회장",
    "이헤슬": "재무·회계부 담당자",
    "김헤슬": "교육·지식관리부 담당자",
    "박헤슬": "운영·기획부 담당자",
}

DEPT_COLUMN = {
    "budget": "사용 부서",
    "txns": "업무 부서",
    "claims": "요청 부서",
    "payments": "요청 부서",
}


def visible_departments(ledger: Ledger, user: str):
    """조회 권한(열람·관리) 규칙에서 사용자가 볼 수 있는 부서 집합. 전체면 ALL."""
    depts: set[str] = set()
    view_rules = ledger.policies[ledger.policies["규칙 유형"].isin(["열람", "관리"])]
    for _, rule in view_rules.iterrows():
        targets = {t.strip() for t in str(rule["적용 대상자"]).split(",")}
        if user not in targets or "조회" not in str(rule["허용 작업"]):
            continue
        scope = str(rule["부서 범위"])
        if scope == "전체":
            return ALL
        depts.add(scope)
    if not depts:
        raise PermissionError(f"'{user}'에게 조회 권한이 없습니다")
    return depts


def filter_ledger(ledger: Ledger, user: str) -> Ledger:
    if user not in USERS:
        raise PermissionError(f"등록되지 않은 사용자: {user}")
    depts = visible_departments(ledger, user)
    if depts is ALL:
        return ledger
    filtered = {
        key: getattr(ledger, key)[getattr(ledger, key)[col].isin(depts)].reset_index(drop=True)
        for key, col in DEPT_COLUMN.items()
    }
    # 회사 전체 잔액 요약은 전체 조회 권한자만 본다
    return replace(ledger, summary=ledger.summary.iloc[0:0], **filtered)
