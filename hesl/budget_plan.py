"""2027-H1 예산안 초안: 3개 반기 실적으로 항목별 제안액을 계산하고, AI는 증감 사유만 쓴다.

- 줄 단위: 부서 × 지출 항목 (예산 표의 한 줄이 반기마다 반복됨)
- 사용액 = 집행액 + 승인된 미지급액 (예산 ID 기준, 시트 집행액과 같은 방식)
- 제안액 = 반기 사용액 가중 평균(오래된 순 20/30/50%) × 1.1 여유분 → 10만원 단위 올림
- 데이터 품질: 분류 불일치가 해결(정정 수락)되지 않은 기록이 있으면 그 줄은 '확인 필요'
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from hesl.agent import find_unsupported_amounts
from hesl.evidence import category_evidence
from hesl.finance import APPROVED, PENDING
from hesl.llm import LLM, LLMError
from hesl.loader import Ledger, find_record
from hesl.permissions import ALL
from hesl.rules import check_all

TARGET = "2027-H1"
WEIGHTS = (0.2, 0.3, 0.5)
BUFFER = 1.1
ROUND_UNIT = 100_000
CONFIRMED_LINE = "확정"
REVIEW_LINE = "확인 필요"
ISSUE_LABEL = {
    "MISSING_FIELD": "필수값 누락",
    "MISSING_LINK": "연결 누락",
    "LATE_CLAIM": "지연 정산",
    "CONDITIONAL_PAYMENT": "조건부 지급",
    "APPROVAL_VIOLATION": "승인 규칙 위반",
}


@dataclass(frozen=True)
class PlanLine:
    department: str
    category: str
    budget_ids: list[str]
    history: list[dict]            # [{"반기", "편성", "사용"}] 오래된 순
    weighted: float
    proposed: int
    change: int                    # 제안액 - 최근 반기 편성액
    status: str
    uncertain: float               # 분류 불일치 미해결 기록 금액 합
    notes: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    spend: dict = field(default_factory=dict)  # 반기 -> [(ID, 내용, 금액)] 금액 큰 순

    @property
    def key(self) -> str:
        return f"{self.department} / {self.category}"


@dataclass(frozen=True)
class PlanNarrative:
    summary: str
    reasons: dict[str, str]
    warnings: list[str]


def _spend_records(ledger: Ledger) -> pd.DataFrame:
    """반기별 사용 기록: 출금 거래 + 승인된 미지급 정산/지급예정."""
    t = ledger.txns[ledger.txns["입출금 구분"] == "출금"]
    c = ledger.claims[ledger.claims["상태"] == APPROVED]
    p = ledger.payments[ledger.payments["상태"] == APPROVED]
    return pd.concat([
        pd.DataFrame({"ID": t["거래 ID"], "예산 ID": t["예산 ID"], "금액": t["금액"], "내용": t["거래 내역"]}),
        pd.DataFrame({"ID": c["정산 ID"], "예산 ID": c["예산 ID"], "금액": c["승인액"], "내용": c["사용 목적"]}),
        pd.DataFrame({"ID": p["지급예정 ID"], "예산 ID": p["예산 ID"], "금액": p["승인액"], "내용": p["지급 목적"]}),
    ], ignore_index=True).dropna(subset=["예산 ID"])


def _record_amount(kind: str, row: pd.Series) -> float:
    if kind == "거래":
        return float(row["금액"])
    for col in ("승인액", "요청액", "예정액"):
        if col in row and pd.notna(row[col]):
            return float(row[col])
    return 0.0


def _round_up(value: float) -> int:
    return int(math.ceil(round(value, 2) / ROUND_UNIT) * ROUND_UNIT)


def plan_lines(ledger: Ledger, corrections: dict[str, str] | None = None, departments=ALL) -> list[PlanLine]:
    corrections = corrections or {}
    for rid in corrections:
        find_record(ledger, rid)  # 없는 기록이면 KeyError

    b = ledger.budget
    halves = sorted(b["반기"].unique())
    latest = halves[-1]
    weights = WEIGHTS[-len(halves):]
    weights = [w / sum(weights) for w in weights]
    spend = _spend_records(ledger)

    # 예산 ID → 그 줄에 붙는 데이터 품질 메모
    notes: dict[str, list[str]] = {}
    uncertain: dict[str, float] = {}
    unresolved: set[str] = set()
    for i in check_all(ledger):
        kind, row = find_record(ledger, i.record_id)
        bid = row.get("예산 ID")
        if not isinstance(bid, str):
            continue
        if i.code == "CATEGORY_MISMATCH":
            if i.record_id in corrections:
                note = f"{i.record_id}: 분류 정정 반영 (→ {corrections[i.record_id]})"
            else:
                amount = _record_amount(kind, row)
                verdict = category_evidence(ledger, i.record_id).verdict
                note = f"{i.record_id}: 분류 불일치 미해결 ({verdict}), {amount:,.0f}원"
                uncertain[bid] = uncertain.get(bid, 0.0) + amount
                unresolved.add(bid)
        else:
            note = f"[{ISSUE_LABEL[i.code]}] {i.record_id}: {i.message}"
        notes.setdefault(bid, []).append(note)

    for df, id_col, amt_col in ((ledger.claims, "정산 ID", "요청액"), (ledger.payments, "지급예정 ID", "예정액")):
        pend = df[(df["반기"] == latest) & df["상태"].isin(PENDING)]
        for _, r in pend.iterrows():
            notes.setdefault(r["예산 ID"], []).append(
                f"검토 전 요청 {r[id_col]} {r[amt_col]:,.0f}원 (승인 전이라 사용액에 미포함)")

    lines = []
    for (dept, cat), g in b.groupby(["사용 부서", "지출 항목"], sort=False):
        if departments is not ALL and dept not in departments:
            continue
        g = g.sort_values("반기")
        bids = list(g["예산 ID"])
        history, by_half = [], {}
        for _, r in g.iterrows():
            s = spend[spend["예산 ID"] == r["예산 ID"]].sort_values("금액", ascending=False)
            history.append({"반기": r["반기"], "편성": float(r["편성액"]), "사용": float(s["금액"].sum())})
            by_half[r["반기"]] = list(s[["ID", "내용", "금액"]].itertuples(index=False, name=None))
        used = [h["사용"] for h in history]
        w = weights[-len(used):]
        weighted = sum(u * x for u, x in zip(used, w)) / sum(w)
        proposed = _round_up(weighted * BUFFER)
        line_notes = [n for bid in bids for n in notes.get(bid, [])]
        lines.append(PlanLine(
            department=dept, category=cat, budget_ids=bids, history=history,
            weighted=weighted, proposed=proposed, change=proposed - int(history[-1]["편성"]),
            status=REVIEW_LINE if unresolved & set(bids) else CONFIRMED_LINE,
            uncertain=sum(uncertain.get(bid, 0.0) for bid in bids),
            notes=line_notes,
            evidence_ids=bids + [rid for rid, _, _ in by_half.get(history[-1]["반기"], [])],
            spend=by_half,
        ))
    return lines


def plan_table(lines: list[PlanLine]) -> pd.DataFrame:
    rows = []
    for l in lines:
        row = {"부서": l.department, "항목": l.category}
        row.update({f"{h['반기']} 사용": h["사용"] for h in l.history})
        latest = l.history[-1]["반기"]
        row.update({
            f"{latest} 편성": l.history[-1]["편성"],
            "가중 평균": round(l.weighted),
            f"{TARGET} 제안": l.proposed,
            "증감": l.change,
            "상태": l.status,
            "확인 필요 금액": l.uncertain,
            "근거 ID": ", ".join(l.budget_ids),
        })
        rows.append(row)
    return pd.DataFrame(rows)


EXPLAIN_SYSTEM = f"""너는 회사 재무 담당자가 {TARGET} 예산안을 회장에게 제출(POL-010)하도록 돕는다.
항목별 숫자(사용액, 편성액, 제안액)는 코드가 이미 계산했다. 너는 숫자를 새로 만들거나 계산하지 않는다.
- 각 줄마다 증감 사유를 1~2문장 한국어로 쓴다. '주요 지출' 내용과 '메모'를 근거로 왜 늘거나 줄었는지 설명한다.
- 상태가 '확인 필요'면 무엇을 먼저 확인해야 하는지 쓴다.
- 금액은 표에 있는 값만 그대로 쓴다. 기록 ID를 근거로 들 수 있다.
- summary에는 전체 방향을 2~3문장으로 쓴다.
JSON으로만 답한다: {{"summary": "<요약>", "reasons": {{"<줄 키>": "<사유>"}}}}"""


def _describe(l: PlanLine) -> tuple[str, set[float]]:
    amounts = {l.weighted, round(l.weighted), float(l.proposed), float(l.change), float(abs(l.change)), l.uncertain}
    hist = " → ".join(f"{h['반기']} 편성 {h['편성']:,.0f}원/사용 {h['사용']:,.0f}원" for h in l.history)
    for h in l.history:
        amounts |= {h["편성"], h["사용"]}
    spend_lines = []
    for half, items in l.spend.items():
        top = ", ".join(f"{rid} {txt} {amt:,.0f}원" for rid, txt, amt in items[:3])
        amounts |= {float(a) for _, _, a in items}
        spend_lines.append(f"  - {half}: {top or '없음'}")
    text = (f"[{l.key}] 상태: {l.status}\n"
            f"- 실적: {hist}\n"
            f"- 가중 평균 {l.weighted:,.0f}원 → 제안 {l.proposed:,.0f}원 (최근 편성 대비 {l.change:+,.0f}원)\n"
            f"- 주요 지출:\n" + "\n".join(spend_lines) + "\n"
            f"- 메모: {' / '.join(l.notes) or '없음'}")
    return text, amounts


def explain_plan(llm: LLM, lines: list[PlanLine]) -> PlanNarrative:
    parts, allowed = [], set()
    for l in lines:
        text, amounts = _describe(l)
        parts.append(text)
        allowed |= amounts
    allowed |= {float(sum(l.proposed for l in lines)), float(sum(l.history[-1]["편성"] for l in lines))}
    data = llm.json(EXPLAIN_SYSTEM, "\n\n".join(parts))
    summary, reasons = data.get("summary"), data.get("reasons")
    if not isinstance(summary, str) or not isinstance(reasons, dict):
        raise LLMError("예산안 설명 형식이 올바르지 않습니다 (summary, reasons 필요)")
    keys = {l.key for l in lines}
    reasons = {k: str(v).strip() for k, v in reasons.items() if k in keys}
    warnings = find_unsupported_amounts(" ".join([summary, *reasons.values()]), allowed)
    return PlanNarrative(summary=summary.strip(), reasons=reasons, warnings=warnings)


MINUS = "−"  # 감소 표시 (앱 화면과 같은 기호)


def _signed(value: float, plus: bool = False) -> str:
    if value < 0:
        return f"{MINUS}{abs(value):,.0f}"
    return f"{'+' if plus else ''}{value:,.0f}"


def to_markdown(lines: list[PlanLine], summary: str = "", reasons: dict[str, str] | None = None,
                as_of: str | None = None) -> str:
    reasons = reasons or {}
    df = plan_table(lines).drop(columns=["근거 ID"])
    num_cols = [c for c in df.columns if c not in ("부서", "항목", "상태")]
    header = "| " + " | ".join(df.columns) + " |\n|" + "---|" * len(df.columns)
    body = "\n".join(
        "| " + " | ".join(_signed(r[c]) if c in num_cols else str(r[c]) for c in df.columns) + " |"
        for _, r in df.iterrows())
    total = sum(l.proposed for l in lines)
    latest = lines[-1].history[-1]["반기"] if lines else ""
    intro = (f"제안액 = 3개 반기 사용액(집행 + 승인 미지급) 가중 평균(20/30/50%) × {BUFFER} → 10만원 단위 올림. "
             "숫자는 코드가 원장에서 계산했습니다.")
    if summary or reasons:
        intro += " 요약과 사유는 AI가 기록을 근거로 작성했습니다."
    if as_of:
        intro += f" {latest} 실적은 {as_of} 기준입니다 (반기 마감 전)."
    out = [f"# {TARGET} 예산안 초안", "", intro, ""]
    if summary:
        out += ["## 요약", summary, ""]
    out += ["## 항목별 제안", "(단위: 원)", "", header, body, "", f"**제안 합계: {total:,.0f}원**", "", "## 항목별 근거"]
    for l in lines:
        out += [f"### {l.key} — {l.proposed:,.0f}원 ({_signed(l.change, plus=True)}원, {l.status})"]
        if l.key in reasons:
            out.append(f"- 사유: {reasons[l.key]}")
        out += [f"- 메모: {n}" for n in l.notes]
        out += [f"- 근거 ID: {', '.join(l.evidence_ids)}", ""]
    return "\n".join(out)
