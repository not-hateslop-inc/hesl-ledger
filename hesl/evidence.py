"""분류 불일치 기록의 '올바른 항목'을 여러 근거로 판단한다.

예산 연결 하나만 믿지 않는다. 예산과 무관한 근거(원천 문서, 같은 내역 이력, 같은 거래처 이력,
같은 일정 거래)를 따로 모아, 근거들이 한쪽을 가리킬 때만 정정을 제안한다.

판정
- 정정 제안: 독립 근거 2개 이상이 같은 항목을 가리키고, 반대하는 근거가 없다.
- 예산 연결 의심: 독립 근거들이 오히려 지금 기록 항목을 지지한다 → 예산 ID 연결을 확인해야 한다.
- 확인 필요: 근거가 부족하거나 서로 다르다 → 정정을 제안하지 않는다.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

import pandas as pd

from hesl.loader import Ledger, find_record

CONFIRMED = "정정 제안"
SUSPECT_BUDGET = "예산 연결 의심"
NEEDS_REVIEW = "확인 필요"
MIN_INDEPENDENT = 2

_PERIOD = re.compile(r"\d+\s*월\s*\d+\s*일|\d+\s*(?:~\s*\d+\s*)?월|상반기|하반기")


@dataclass(frozen=True)
class Source:
    source: str              # 근거 이름
    category: str | None     # 이 근거가 가리키는 항목 (판단 보류면 None)
    refs: list[str]          # 근거 기록 ID
    note: str
    independent: bool = True  # 예산 연결과 무관한 근거인지


@dataclass(frozen=True)
class CategoryEvidence:
    record_id: str
    current: str
    budget_category: str | None
    sources: list[Source] = field(default_factory=list)
    verdict: str = NEEDS_REVIEW
    suggested: str | None = None   # 정정 제안일 때만
    leaning: str | None = None     # 독립 근거 다수가 가리키는 항목 (참고)

    @property
    def independent_support(self) -> int:
        target = self.suggested or self.leaning
        return sum(1 for s in self.sources if s.independent and s.category == target)


def normalize_purpose(text) -> str:
    if not isinstance(text, str):
        return ""
    return " ".join(_PERIOD.sub(" ", text).split())


def _rows(ledger: Ledger) -> pd.DataFrame:
    """거래·정산·지급예정을 공통 열로 합친다."""
    t, c, p = ledger.txns, ledger.claims, ledger.payments
    t_out = t[t["입출금 구분"] == "출금"]
    return pd.concat([
        pd.DataFrame({"id": t_out["거래 ID"], "category": t_out["분류"], "purpose": t_out["거래 내역"],
                      "vendor": t_out["거래 상대"], "event": t_out["관련 일정 ID"],
                      "budget": t_out["예산 ID"], "link": t_out["원천 ID"]}),
        pd.DataFrame({"id": c["정산 ID"], "category": c["지출 항목"], "purpose": c["사용 목적"],
                      "vendor": pd.NA, "event": c["관련 일정 ID"],
                      "budget": c["예산 ID"], "link": c["연결 거래 ID"]}),
        pd.DataFrame({"id": p["지급예정 ID"], "category": p["지출 항목"], "purpose": p["지급 목적"],
                      "vendor": p["거래처 ID"], "event": p["관련 일정 ID"],
                      "budget": p["예산 ID"], "link": p["연결 거래 ID"]}),
    ], ignore_index=True)


def _family(rows: pd.DataFrame, record_id: str) -> set[str]:
    """같은 지출을 가리키는 기록 묶음 (거래 ↔ 원천 정산/지급예정)."""
    fam = {record_id}
    me = rows[rows["id"] == record_id].iloc[0]
    if isinstance(me["link"], str):
        fam.add(me["link"])
    fam |= set(rows.loc[rows["link"] == record_id, "id"])
    return fam


def _one_per_expense(df: pd.DataFrame) -> pd.DataFrame:
    """거래와 그 원천 정산/지급예정은 같은 지출이므로 한 표만 센다 (거래 쪽을 남김)."""
    ids = set(df["id"])
    dup = df["link"].isin(ids) & ~df["id"].str.startswith("TXN-")
    return df[~dup]


def _vote(source: str, others: pd.DataFrame, note: str) -> Source | None:
    others = _one_per_expense(others.dropna(subset=["category"]))
    if others.empty:
        return None
    counts = Counter(others["category"])
    refs = list(others["id"])
    if len(counts) == 1:
        cat = next(iter(counts))
        return Source(source, cat, refs, f"{note}: {len(refs)}건 모두 '{cat}'")
    detail = ", ".join(f"{k} {v}건" for k, v in counts.most_common())
    return Source(source, None, refs, f"{note}: 항목이 섞여 있어 판단 보류 ({detail})")


def category_evidence(ledger: Ledger, record_id: str) -> CategoryEvidence:
    kind, record = find_record(ledger, record_id)  # 없으면 KeyError
    rows = _rows(ledger)
    if record_id not in set(rows["id"]):
        raise KeyError(record_id)
    me = rows[rows["id"] == record_id].iloc[0]
    family = _family(rows, record_id)
    # 자기 자신도 예산 항목과 어긋난 기록은 근거로 쓰지 않는다 (오류가 근거를 오염시키지 않게)
    budget_cat_of = ledger.budget.set_index("예산 ID")["지출 항목"]
    linked_cat = rows["budget"].map(budget_cat_of)
    suspects = set(rows.loc[linked_cat.notna() & (rows["category"] != linked_cat), "id"])
    others = rows[~rows["id"].isin(family | suspects)]
    sources: list[Source] = []

    # 1. 원천 문서: 같은 지출의 다른 쪽 기록 (거래 ↔ 정산/지급예정)
    linked = rows[rows["id"].isin(family - {record_id})].dropna(subset=["category"])
    for _, r in linked.iterrows():
        sources.append(Source("원천 문서", r["category"], [r["id"]],
                              f"같은 지출의 연결 기록 {r['id']}에는 '{r['category']}'로 기록"))

    # 2. 같은 내역 이력: 월·반기 표현을 뺀 사용 목적이 같은 다른 기록
    key = normalize_purpose(me["purpose"])
    if key:
        same = others[others["purpose"].map(normalize_purpose) == key]
        if (s := _vote("같은 내역 이력", same, f"'{key}' 다른 기록")):
            sources.append(s)

    # 3. 같은 거래처 이력 (외부 공급사만, 직원 개인 정산은 제외)
    if isinstance(me["vendor"], str) and me["vendor"].startswith(("공급사-", "고객사-")):
        same = others[others["vendor"] == me["vendor"]]
        if (s := _vote("같은 거래처 이력", same, f"{me['vendor']}의 다른 지출")):
            sources.append(s)

    # 4. 같은 일정 거래
    if isinstance(me["event"], str):
        same = others[others["event"] == me["event"]]
        if (s := _vote("같은 일정 거래", same, f"{me['event']}의 다른 지출")):
            sources.append(s)

    # 5. 예산 연결 (판단에는 참고만, 독립 근거 아님)
    budget_cat = None
    if isinstance(me["budget"], str):
        try:
            _, b = find_record(ledger, me["budget"])
            budget_cat = b["지출 항목"]
            sources.append(Source("예산 연결", budget_cat, [me["budget"]],
                                  f"연결된 예산 {me['budget']}의 항목 (산출 근거: {b['산출 근거']})",
                                  independent=False))
        except KeyError:
            pass

    return _decide(record_id, me["category"], budget_cat, sources)


def _decide(record_id, current, budget_cat, sources) -> CategoryEvidence:
    votes = Counter(s.category for s in sources if s.independent and s.category)
    base = dict(record_id=record_id, current=current, budget_category=budget_cat, sources=sources)
    if not votes:
        return CategoryEvidence(**base, verdict=NEEDS_REVIEW)
    leaning, support = votes.most_common(1)[0]
    unanimous = len(votes) == 1
    if leaning == current and unanimous and support >= MIN_INDEPENDENT:
        return CategoryEvidence(**base, verdict=SUSPECT_BUDGET, leaning=leaning)
    if leaning != current and unanimous and support >= MIN_INDEPENDENT:
        return CategoryEvidence(**base, verdict=CONFIRMED, suggested=leaning, leaning=leaning)
    return CategoryEvidence(**base, verdict=NEEDS_REVIEW, leaning=leaning)
