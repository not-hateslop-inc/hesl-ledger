"""정합성 규칙 엔진: 거래·정산·지급예정 기록에서 이상 항목을 찾는다.

규칙은 결정적(코드)으로 찾고, AI는 찾은 항목에 대해서만 정정안·보완 요청을 만든다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from hesl.loader import Ledger

LATE_CLAIM_DAYS = 14
APPROVAL_LIMIT = 300_000
PRESIDENT = "노헤슬"
FINANCE = "이헤슬"

SEVERITY = {
    "CATEGORY_MISMATCH": "warning",
    "MISSING_FIELD": "warning",
    "MISSING_LINK": "info",
    "LATE_CLAIM": "info",
    "CONDITIONAL_PAYMENT": "info",
    "APPROVAL_VIOLATION": "error",
}


@dataclass(frozen=True)
class Issue:
    code: str
    record_id: str
    department: str
    message: str
    detail: dict = field(default_factory=dict)

    @property
    def severity(self) -> str:
        return SEVERITY[self.code]


def _records(ledger: Ledger) -> list[tuple[str, pd.DataFrame, str, str, str, list[str]]]:
    """(종류, 표, ID 열, 부서 열, 항목 열, 필수 열 목록)"""
    return [
        ("거래", ledger.txns, "거래 ID", "업무 부서", "분류", ["거래 내역", "증빙 참조"]),
        ("정산", ledger.claims, "정산 ID", "요청 부서", "지출 항목", ["사용 목적", "증빙 참조"]),
        ("지급예정", ledger.payments, "지급예정 ID", "요청 부서", "지출 항목", ["지급 목적", "증빙 참조", "지급 예정일"]),
    ]


def _category_mismatch(ledger: Ledger) -> list[Issue]:
    budget_cat = ledger.budget.set_index("예산 ID")["지출 항목"]
    issues = []
    for kind, df, id_col, dept_col, cat_col, _ in _records(ledger):
        for _, r in df[df["예산 ID"].notna()].iterrows():
            expected = budget_cat.get(r["예산 ID"])
            if expected is None or r[cat_col] == expected:
                continue
            issues.append(Issue(
                "CATEGORY_MISMATCH", r[id_col], r[dept_col],
                f"{kind} 기록의 항목은 '{r[cat_col]}'인데 연결된 예산 {r['예산 ID']}의 항목은 '{expected}'입니다.",
                {"기록 항목": r[cat_col], "예산 항목": expected, "예산 ID": r["예산 ID"]},
            ))
    return issues


def _missing_fields(ledger: Ledger) -> list[Issue]:
    issues = []
    for kind, df, id_col, dept_col, _, required in _records(ledger):
        for _, r in df.iterrows():
            missing = [c for c in required if pd.isna(r[c])]
            if missing:
                issues.append(Issue(
                    "MISSING_FIELD", r[id_col], r[dept_col],
                    f"{kind} 기록에 {', '.join(missing)} 값이 비어 있습니다.",
                    {"누락 필드": missing},
                ))
    return issues


def _missing_link(ledger: Ledger) -> list[Issue]:
    """같은 업무의 다른 지급 건에는 일정 ID가 있는데 이 건만 없는 경우."""
    issues = []
    p = ledger.payments[ledger.payments["관련 업무 ID"].notna()]
    for work_id, group in p.groupby("관련 업무 ID"):
        events = set(group["관련 일정 ID"].dropna())
        if not events:
            continue
        for _, r in group[group["관련 일정 ID"].isna()].iterrows():
            issues.append(Issue(
                "MISSING_LINK", r["지급예정 ID"], r["요청 부서"],
                f"같은 업무({work_id})의 다른 지급 건은 일정 {', '.join(sorted(events))}에 연결돼 있지만 이 건은 일정 ID가 없습니다.",
                {"관련 업무 ID": work_id, "추천 일정 ID": sorted(events)},
            ))
    return issues


def _late_claims(ledger: Ledger) -> list[Issue]:
    issues = []
    c = ledger.claims.dropna(subset=["사용일", "요청일"])
    for _, r in c.iterrows():
        days = (r["요청일"] - r["사용일"]).days
        if days > LATE_CLAIM_DAYS:
            issues.append(Issue(
                "LATE_CLAIM", r["정산 ID"], r["요청 부서"],
                f"사용일 {r['사용일']:%Y-%m-%d} 이후 {days}일 지나 정산 요청됐습니다 (기준 {LATE_CLAIM_DAYS}일).",
                {"지연 일수": days},
            ))
    return issues


def _conditional_payments(ledger: Ledger) -> list[Issue]:
    issues = []
    p = ledger.payments
    cond = p[(p["상태"] == "승인") & p["처리 메모"].fillna("").str.contains("조건")]
    for _, r in cond.iterrows():
        issues.append(Issue(
            "CONDITIONAL_PAYMENT", r["지급예정 ID"], r["요청 부서"],
            f"조건부 지급 건입니다: {r['처리 메모']} (예정일 {r['지급 예정일']:%Y-%m-%d})",
            {"처리 메모": r["처리 메모"]},
        ))
    return issues


def _approval_violations(ledger: Ledger) -> list[Issue]:
    """POL-006~008: 재무 담당자 본인 요청, 30만원 초과, 미편성 건은 회장 최종 승인."""
    issues = []
    for df, id_col, amount_col in ((ledger.claims, "정산 ID", "요청액"), (ledger.payments, "지급예정 ID", "예정액")):
        for _, r in df[df["승인자"].notna()].iterrows():
            amount = r["승인액"] if pd.notna(r["승인액"]) else r[amount_col]
            needs_president = (
                r["요청자"] == FINANCE or amount > APPROVAL_LIMIT or pd.isna(r["예산 ID"])
            )
            if needs_president and r["승인자"] != PRESIDENT:
                issues.append(Issue(
                    "APPROVAL_VIOLATION", r[id_col], r["요청 부서"],
                    f"{amount:,.0f}원 건은 {PRESIDENT} 최종 승인 대상인데 {r['승인자']}이(가) 승인했습니다 (POL-006/007).",
                    {"승인자": r["승인자"], "금액": amount},
                ))
    return issues


CHECKS = [
    _category_mismatch,
    _missing_fields,
    _missing_link,
    _late_claims,
    _conditional_payments,
    _approval_violations,
]


def check_all(ledger: Ledger) -> list[Issue]:
    return [issue for check in CHECKS for issue in check(ledger)]
