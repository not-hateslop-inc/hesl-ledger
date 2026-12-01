"""헤슬 장부 (HeSL Ledger) — Streamlit 앱.

실행: streamlit run app.py
"""
from pathlib import Path

import pandas as pd
import streamlit as st

from hesl.agent import Agent
from hesl.ai_fix import draft_supplement_request, suggest_category
from hesl.budget_plan import (CONFIRMED_LINE, REVIEW_LINE, TARGET, explain_plan, plan_lines, plan_table,
                              to_markdown)
from hesl.evidence import CONFIRMED, NEEDS_REVIEW, SUSPECT_BUDGET, category_evidence
from hesl.finance import budget_status, fund_status, reconcile
from hesl.llm import LLM, LLMError
from hesl.loader import find_record, load_ledger
from hesl.permissions import ALL, USERS, filter_ledger, visible_departments
from hesl.rag import RecordIndex, build_documents
from hesl.rules import check_all

DATA = Path(__file__).parent / "data" / "acct.xlsx"
CURRENT_HALF = "2026-H2"
SEVERITY_ICON = {"error": "🔴", "warning": "🟠", "info": "🔵"}
CODE_LABEL = {
    "CATEGORY_MISMATCH": "분류 불일치",
    "MISSING_FIELD": "필수값 누락",
    "MISSING_LINK": "연결 누락",
    "LATE_CLAIM": "지연 정산",
    "CONDITIONAL_PAYMENT": "조건부 지급",
    "APPROVAL_VIOLATION": "승인 규칙 위반",
}

st.set_page_config(page_title="헤슬 장부", page_icon="📒", layout="wide")


@st.cache_data
def ledger():
    return load_ledger(DATA)


@st.cache_resource(show_spinner="기록 검색 색인을 만드는 중 (HuggingFace 임베딩)...")
def record_index():
    return RecordIndex(build_documents(ledger()))


@st.cache_resource
def llm():
    return LLM()


def won(v: float) -> str:
    return f"{v:,.0f}원"


def get_llm():
    try:
        return llm()
    except LLMError as e:
        st.error(str(e))
        return None


state = st.session_state
state.setdefault("corrections", {})   # record_id -> 수락한 분류
state.setdefault("suggestions", {})   # record_id -> Suggestion
state.setdefault("drafts", {})        # record_id -> 보완 요청 문구
state.setdefault("chats", {})         # user -> [(question, Answer)]


# ---------- 사이드바: 사용자 선택 ----------
full = ledger()
with st.sidebar:
    st.title("📒 헤슬 장부")
    user = st.selectbox("사용자", list(USERS), index=1, format_func=lambda u: f"{u} ({USERS[u]})")
    depts = visible_departments(full, user)
    scope = "전체 부서" if depts is ALL else ", ".join(sorted(depts))
    st.caption(f"조회 범위: **{scope}**")
    half = st.selectbox("반기", sorted(full.summary.index, reverse=True))

view = filter_ledger(full, user)
has_all = depts is ALL

tab_fund, tab_check, tab_ask, tab_plan = st.tabs(["💰 자금 현황", "🔍 정합성 점검", "💬 질문하기", f"📝 {TARGET} 예산안"])

# ---------- 자금 현황 ----------
with tab_fund:
    if has_all:
        s = fund_status(full, half)
        c = st.columns(5)
        c[0].metric("현재 잔액", won(s.balance))
        c[1].metric("승인 미지급", won(s.approved_unpaid), f"{len(s.unpaid_ids)}건", delta_color="off")
        c[2].metric("지급 반영 잔액", won(s.balance_after_unpaid))
        c[3].metric("검토 전 요청", won(s.pending_review), f"{len(s.pending_ids)}건", delta_color="off")
        c[4].metric("남은 예상 입금", won(s.expected_income_remaining))
        diffs = reconcile(full, half)
        if diffs:
            st.error(f"시트 요약값과 원장 재계산 값이 {len(diffs)}곳 다릅니다.")
            st.dataframe(pd.DataFrame(diffs), hide_index=True)
        else:
            st.success("원장(거래·정산·지급예정)에서 다시 계산한 값이 시트 요약값과 모두 일치합니다.")
    else:
        st.info("회사 전체 잔액은 회장·재무 담당자만 볼 수 있습니다 (권한기준 POL-001/002). 부서 예산만 표시합니다.")

    st.subheader("앞으로 나갈 돈")
    open_c = view.claims[(view.claims["반기"] == half) & view.claims["상태"].isin(["승인", "요청", "검토 중"])]
    open_p = view.payments[(view.payments["반기"] == half) & view.payments["상태"].isin(["승인", "요청", "검토 중"])]
    upcoming = pd.concat([
        pd.DataFrame({"ID": open_c["정산 ID"], "상태": open_c["상태"], "부서": open_c["요청 부서"],
                      "내용": open_c["사용 목적"], "금액": open_c["승인액"].fillna(open_c["요청액"]),
                      "지급 예정일": open_c["지급 예정일"], "메모": open_c["처리 메모"]}),
        pd.DataFrame({"ID": open_p["지급예정 ID"], "상태": open_p["상태"], "부서": open_p["요청 부서"],
                      "내용": open_p["지급 목적"], "금액": open_p["승인액"].fillna(open_p["예정액"]),
                      "지급 예정일": open_p["지급 예정일"], "메모": open_p["처리 메모"]}),
    ]).sort_values("지급 예정일")
    if upcoming.empty:
        st.caption("예정된 지급이 없습니다.")
    else:
        st.dataframe(upcoming, hide_index=True, width="stretch",
                     column_config={"금액": st.column_config.NumberColumn(format="%d원"),
                                    "지급 예정일": st.column_config.DateColumn(format="YYYY-MM-DD")})

    st.subheader("예산 집행 현황")
    bs = budget_status(view, half)
    if not bs.empty:
        bs["집행률"] = (bs["집행액"] + bs["승인된 미지급액"]) / bs["편성액"]
        st.dataframe(
            bs, hide_index=True, width="stretch",
            column_config={
                **{c: st.column_config.NumberColumn(format="%d원") for c in
                   ["편성액", "집행액", "승인된 미지급액", "잔여 예산", "미지급 반영 잔여 예산"]},
                "집행률": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
            },
        )

# ---------- 정합성 점검 ----------
with tab_check:
    can_manage = user == "이헤슬"  # POL-002/011: 회계 기록 관리·보완 요청은 재무 담당자
    issues = check_all(view)
    if not issues:
        st.success("발견된 이상 항목이 없습니다.")
    else:
        counts = pd.Series([CODE_LABEL[i.code] for i in issues]).value_counts()
        st.write(" · ".join(f"**{k}** {v}건" for k, v in counts.items()))
        if not can_manage:
            st.caption("정정·보완 요청은 재무 담당자(이헤슬)만 할 수 있습니다 (POL-002/011). 여기서는 조회만 됩니다.")
        if state.corrections:
            st.success("수락한 분류 정정: " + ", ".join(f"{k} → {v}" for k, v in state.corrections.items()))
        for n, i in enumerate(issues):
            fixed = i.record_id in state.corrections and i.code == "CATEGORY_MISMATCH"
            title = f"{'✅' if fixed else SEVERITY_ICON[i.severity]} [{CODE_LABEL[i.code]}] {i.record_id} — {i.department}"
            with st.expander(title):
                st.write(i.message)
                _, row = find_record(full, i.record_id)
                st.dataframe(row.dropna().astype(str).to_frame("값").T, hide_index=True)
                if i.code == "CATEGORY_MISMATCH":
                    ev = category_evidence(full, i.record_id)
                    verdict_text = {
                        CONFIRMED: f"✅ **{CONFIRMED}: {ev.current} → {ev.suggested}** "
                                   f"(예산과 무관한 근거 {ev.independent_support}개 일치)",
                        SUSPECT_BUDGET: f"⚠️ **{SUSPECT_BUDGET}**: 독립 근거는 현재 항목 '{ev.current}'를 지지합니다. "
                                        f"예산 ID 연결을 확인하세요.",
                        NEEDS_REVIEW: f"❓ **{NEEDS_REVIEW}**: 근거가 부족하거나 엇갈려 정정을 제안하지 않습니다"
                                      + (f" (참고: 독립 근거 다수는 '{ev.leaning}')" if ev.leaning else "") + ".",
                    }[ev.verdict]
                    st.markdown(verdict_text)
                    st.dataframe(pd.DataFrame([{
                        "근거": s.source, "가리키는 항목": s.category or "판단 보류",
                        "독립 근거": "●" if s.independent else "○ (예산, 참고만)",
                        "설명": s.note, "기록": ", ".join(s.refs[:5]) + (" …" if len(s.refs) > 5 else ""),
                    } for s in ev.sources]), hide_index=True, width="stretch")
                if not can_manage:
                    continue
                if i.code == "CATEGORY_MISMATCH" and not fixed:
                    if st.button("🤖 AI 판정 설명", key=f"sug{n}") and (m := get_llm()):
                        with st.spinner("근거를 설명하는 중..."):
                            try:
                                state.suggestions[i.record_id] = suggest_category(m, full, i)
                            except (LLMError, ValueError) as e:
                                st.error(f"설명 실패: {e}")
                    if s := state.suggestions.get(i.record_id):
                        st.info(s.reason)
                    if ev.verdict == CONFIRMED and st.button(f"정정 수락: {ev.suggested}", key=f"acc{n}", type="primary"):
                        state.corrections[i.record_id] = ev.suggested
                        st.rerun()
                elif i.code in ("MISSING_FIELD", "MISSING_LINK", "LATE_CLAIM"):
                    if st.button("✉️ 보완 요청 문구 만들기", key=f"drf{n}") and (m := get_llm()):
                        with st.spinner("작성 중..."):
                            try:
                                state.drafts[i.record_id] = draft_supplement_request(m, full, i)
                            except LLMError as e:
                                st.error(f"작성 실패: {e}")
                    if d := state.drafts.get(i.record_id):
                        st.text_area("보완 요청 (복사해서 보내기)", d, key=f"txt{n}")

with tab_ask:
    st.caption(f"**{user}** 권한으로 답합니다. 금액은 도구 결과에서만 가져오고, 근거 기록 ID와 검증 결과를 함께 보여줍니다.")
    samples = ["이번 반기 외부 전문가비 남은 예산이랑 앞으로 나갈 돈 알려줘",
               "교육·지식관리부 예산은?", "지금 회사 잔액 얼마야?", "작년 하반기 행사 운영비는 어디에 썼어?"]
    cols = st.columns(len(samples))
    picked = next((q for c, q in zip(cols, samples) if c.button(q, key=f"sample_{q}")), None)
    history = state.chats.setdefault(user, [])

    for q, ans in history:
        with st.chat_message("user"):
            st.write(q)
        with st.chat_message("assistant"):
            st.markdown(ans.text)
            badges = []
            if ans.denied:
                badges.append("🔒 권한 밖 요청 거절")
            if ans.revised:
                badges.append("♻️ 근거 없는 금액을 발견해 한 번 다시 작성함")
            if ans.warnings:
                badges.append("⚠️ " + " / ".join(ans.warnings))
            elif not ans.denied:
                badges.append("✅ 답변의 금액이 모두 도구 결과와 일치")
            st.caption(" · ".join(badges))
            if ans.evidence_ids:
                with st.expander(f"근거 기록 {len(ans.evidence_ids)}건"):
                    for rid in ans.evidence_ids:
                        kind, row = find_record(full, rid)
                        st.markdown(f"**{rid}** ({kind})")
                        st.dataframe(row.dropna().astype(str).to_frame("값").T, hide_index=True)
            with st.expander("에이전트가 호출한 도구"):
                for e in ans.tool_log:
                    st.markdown(f"`{e['tool']}({e['args']})`")

    question = st.chat_input("회계 기록에 대해 물어보세요") or picked
    if question and (m := get_llm()):
        with st.spinner("도구로 기록을 확인하는 중..."):
            past = [msg for q, a in history[-3:] for msg in
                    ({"role": "user", "content": q}, {"role": "assistant", "content": a.text})]
            ans = Agent(m, full, user, record_index()).ask(question, history=past)
        history.append((question, ans))
        st.rerun()

with tab_plan:
    lines = plan_lines(full, corrections=state.corrections, departments=depts)
    st.caption(
        f"제안액 = 3개 반기 사용액(집행 + 승인 미지급) 가중 평균(20/30/50%) × 1.1 → 10만원 단위 올림. "
        f"숫자는 코드가 계산하고 AI는 증감 사유만 씁니다. 2026-H2 실적은 {full.summary.loc[CURRENT_HALF, '기준일']:%Y-%m-%d} 기준입니다.")
    review = [l for l in lines if l.status == REVIEW_LINE]
    c = st.columns(3)
    c[0].metric(f"{TARGET} 제안 합계", won(sum(l.proposed for l in lines)))
    c[1].metric(f"{CURRENT_HALF} 편성 합계", won(sum(l.history[-1]["편성"] for l in lines)))
    c[2].metric("확인 필요 항목", f"{len(review)}개", won(sum(l.uncertain for l in lines)) if review else None,
                delta_color="off")
    if review:
        st.warning("분류 불일치가 해결되지 않은 기록이 있는 항목은 '확인 필요'로 표시됩니다. "
                   "🔍 정합성 점검에서 정정을 수락하면 '확정'으로 바뀝니다.")
    table = plan_table(lines)
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        col: st.column_config.NumberColumn(format="%d원") for col in table.columns
        if col.endswith(("사용", "편성", "제안")) or col in ("가중 평균", "증감", "확인 필요 금액")})

    plan_key = (user, tuple(sorted(state.corrections.items())))  # 사용자·정정 상태가 바뀌면 다시 작성
    narrative = state.setdefault("plan_narratives", {}).get(plan_key)
    if has_all and st.button("🤖 AI 증감 사유 작성", type="primary") and (m := get_llm()):
        with st.spinner("기록을 근거로 증감 사유를 쓰는 중..."):
            try:
                narrative = state.plan_narratives[plan_key] = explain_plan(m, lines)
            except LLMError as e:
                st.error(f"작성 실패: {e}")
    if narrative:
        st.info(narrative.summary)
        if narrative.warnings:
            st.warning("표에 없는 금액이 설명에 있습니다: " + ", ".join(narrative.warnings))
        else:
            st.caption("✅ 설명 속 금액이 모두 계산 결과와 일치")

    for l in lines:
        icon = "✅" if l.status == CONFIRMED_LINE else "❓"
        with st.expander(f"{icon} {l.key} — {won(l.proposed)} ({l.change:+,.0f}원)"):
            if narrative and l.key in narrative.reasons:
                st.markdown(f"**사유**: {narrative.reasons[l.key]}")
            for n in l.notes:
                st.markdown(f"- {n}")
            for half, items in l.spend.items():
                if items:
                    st.caption(f"{half} 주요 지출: " + ", ".join(f"{rid} {txt} {won(a)}" for rid, txt, a in items[:3]))
            st.caption("근거 ID: " + ", ".join(l.evidence_ids))

    md = to_markdown(lines, narrative.summary if narrative else "", narrative.reasons if narrative else None)
    d1, d2 = st.columns(2)
    d1.download_button("⬇️ Markdown", md, file_name=f"budget_{TARGET}.md", mime="text/markdown")
    d2.download_button("⬇️ CSV", table.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"budget_{TARGET}.csv", mime="text/csv")
