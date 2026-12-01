"""자금 현황과 예산 집행 현황을 원장(거래·정산·지급예정)에서 직접 계산한다.

LLM은 여기서 계산한 숫자만 인용한다. 시트의 요약값은 reconcile()로 검증만 한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from hesl.loader import Ledger

APPROVED = "승인"           # 승인됐지만 아직 지급 전
PENDING = ("요청", "검토 중")  # 검토 전


@dataclass(frozen=True)
class FundStatus:
    half: str
    opening: float
    income: float
    expense: float
    balance: float
    approved_unpaid: float
    balance_after_unpaid: float
    pending_review: float
    expected_income_remaining: float
    unpaid_ids: list[str] = field(default_factory=list)
    pending_ids: list[str] = field(default_factory=list)


def _txns_of(ledger: Ledger, half: str) -> pd.DataFrame:
    return ledger.txns[ledger.txns["반기"] == half]


def _open_items(ledger: Ledger, half: str, statuses) -> pd.DataFrame:
    """정산요청·지급예정 중 해당 상태인 건을 하나의 표로 (ID, 예산 ID, 금액)."""
    c = ledger.claims[(ledger.claims["반기"] == half) & ledger.claims["상태"].isin(statuses)]
    p = ledger.payments[(ledger.payments["반기"] == half) & ledger.payments["상태"].isin(statuses)]
    approved = statuses == (APPROVED,)
    return pd.concat([
        pd.DataFrame({"ID": c["정산 ID"], "예산 ID": c["예산 ID"],
                      "금액": c["승인액"] if approved else c["요청액"]}),
        pd.DataFrame({"ID": p["지급예정 ID"], "예산 ID": p["예산 ID"],
                      "금액": p["승인액"] if approved else p["예정액"]}),
    ], ignore_index=True)


def _opening(ledger: Ledger, half: str) -> float:
    halves = sorted(ledger.summary.index)
    if half not in halves:
        raise KeyError(half)
    balance = float(ledger.summary.loc[halves[0], "기초 잔액"])
    for h in halves[: halves.index(half)]:
        t = _txns_of(ledger, h)
        balance += t.loc[t["입출금 구분"] == "입금", "금액"].sum() - t.loc[t["입출금 구분"] == "출금", "금액"].sum()
    return balance


def fund_status(ledger: Ledger, half: str) -> FundStatus:
    opening = _opening(ledger, half)
    t = _txns_of(ledger, half)
    income = float(t.loc[t["입출금 구분"] == "입금", "금액"].sum())
    expense = float(t.loc[t["입출금 구분"] == "출금", "금액"].sum())
    unpaid = _open_items(ledger, half, (APPROVED,))
    pending = _open_items(ledger, half, PENDING)
    balance = opening + income - expense
    expected = float(ledger.summary.loc[half, "예상 수입"])
    return FundStatus(
        half=half,
        opening=opening,
        income=income,
        expense=expense,
        balance=balance,
        approved_unpaid=float(unpaid["금액"].sum()),
        balance_after_unpaid=balance - float(unpaid["금액"].sum()),
        pending_review=float(pending["금액"].sum()),
        expected_income_remaining=max(expected - income, 0.0),
        unpaid_ids=list(unpaid["ID"]),
        pending_ids=list(pending["ID"]),
    )


def budget_status(ledger: Ledger, half: str) -> pd.DataFrame:
    """예산 ID별 편성·집행·미지급·잔여와 근거 ID."""
    b = ledger.budget[ledger.budget["반기"] == half]
    t = _txns_of(ledger, half)
    out = t[t["입출금 구분"] == "출금"]
    unpaid = _open_items(ledger, half, (APPROVED,))
    rows = []
    for _, r in b.iterrows():
        bid = r["예산 ID"]
        spent = out[out["예산 ID"] == bid]
        owed = unpaid[unpaid["예산 ID"] == bid]
        executed = float(spent["금액"].sum())
        owed_sum = float(owed["금액"].sum())
        rows.append({
            "예산 ID": bid,
            "사용 부서": r["사용 부서"],
            "담당자명": r["담당자명"],
            "지출 항목": r["지출 항목"],
            "편성액": float(r["편성액"]),
            "집행액": executed,
            "승인된 미지급액": owed_sum,
            "잔여 예산": float(r["편성액"]) - executed,
            "미지급 반영 잔여 예산": float(r["편성액"]) - executed - owed_sum,
            "근거 ID": list(spent["거래 ID"]) + list(owed["ID"]),
        })
    return pd.DataFrame(rows)


SUMMARY_CHECKS = {
    "기초 잔액": "opening",
    "실제 수입": "income",
    "실제 지출": "expense",
    "잔액": "balance",
    "승인된 미지급액": "approved_unpaid",
    "지급 반영 잔액": "balance_after_unpaid",
    "검토 전 요청액": "pending_review",
}
BUDGET_CHECKS = ["집행액", "승인된 미지급액", "잔여 예산", "미지급 반영 잔여 예산"]


def reconcile(ledger: Ledger, half: str) -> list[dict]:
    """원장에서 다시 계산한 값과 시트에 적힌 값이 다른 곳을 돌려준다 (같으면 빈 목록)."""
    diffs = []
    s = fund_status(ledger, half)
    sheet = ledger.summary.loc[half]
    for col, attr in SUMMARY_CHECKS.items():
        if pd.notna(sheet[col]) and float(sheet[col]) != getattr(s, attr):
            diffs.append({"대상": half, "항목": col, "시트 값": float(sheet[col]), "계산 값": getattr(s, attr)})
    computed = budget_status(ledger, half).set_index("예산 ID")
    for _, r in ledger.budget[ledger.budget["반기"] == half].iterrows():
        for col in BUDGET_CHECKS:
            calc = computed.loc[r["예산 ID"], col]
            if pd.notna(r[col]) and float(r[col]) != calc:
                diffs.append({"대상": r["예산 ID"], "항목": col, "시트 값": float(r[col]), "계산 값": calc})
    return diffs
