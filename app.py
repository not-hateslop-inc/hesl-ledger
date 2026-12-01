"""헤슬 장부 (HeSL Ledger) — Streamlit 앱.

실행: streamlit run app.py
디자인: design/example.html ("장부" 스타일)과 같은 모양. 표·지표·알림은 HTML, 조작 요소는 Streamlit 위젯 + CSS.
"""
import html
from pathlib import Path

import pandas as pd
import streamlit as st

from hesl.agent import Agent
from hesl.ai_fix import draft_supplement_request, suggest_category
from hesl.budget_plan import CONFIRMED_LINE, REVIEW_LINE, TARGET, explain_plan, plan_lines, plan_table, to_markdown
from hesl.evidence import CONFIRMED, NEEDS_REVIEW, SUSPECT_BUDGET, category_evidence
from hesl.finance import budget_status, fund_status, reconcile
from hesl.llm import LLM, LLMError
from hesl.loader import find_record, load_ledger
from hesl.permissions import ALL, USERS, filter_ledger, visible_departments
from hesl.rag import RecordIndex, build_documents
from hesl.rules import check_all

DATA = Path(__file__).parent / "data" / "acct.xlsx"
CURRENT_HALF = "2026-H2"
PAGES = ["자금 현황", "정합성 점검", "질문하기", f"{TARGET} 예산안"]
CODE_LABEL = {
    "CATEGORY_MISMATCH": "분류 불일치",
    "MISSING_FIELD": "필수값 누락",
    "MISSING_LINK": "연결 누락",
    "LATE_CLAIM": "지연 정산",
    "CONDITIONAL_PAYMENT": "조건부 지급",
    "APPROVAL_VIOLATION": "승인 규칙 위반",
}
SEV_COLOR = {"error": "red", "warning": "orange", "info": "blue"}   # 펼침 제목(마크다운 색 글자)
STATUS = {"승인": "ok", "확정": "ok", "지급 완료": "ok", "요청": "info", "검토 중": "info", "확인 필요": "warn"}
VERDICT = {CONFIRMED: "ok", NEEDS_REVIEW: "info", SUSPECT_BUDGET: "warn"}
MONEY = ("금액", "요청액", "승인액", "예정액", "편성액", "집행액", "승인된 미지급액", "잔여 예산", "미지급 반영 잔여 예산")
MINUS = "−"
e = html.escape

st.set_page_config(page_title="헤슬 장부", page_icon=":material/menu_book:", layout="wide")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@400;500;600;700&display=swap');
:root{
  --bg:#F5F5F4; --card:#FFFFFF; --line:#EDEDEB; --hover:#F2F2F0; --field:#DCDCD8;
  --text:#1A1A1A; --muted:#5F5F5B; --brand:#1E7A55;
  --ok:#1A6648; --ok-bg:#E3F2EA; --warn:#8A5A00; --warn-bg:#FFF4E0;
  --info:#3346A8; --info-bg:#EEF1FE; --error:#B3261E; --error-bg:#FDECEA;
}
/* 글꼴: Inter(테마) + 한글 Noto Sans KR. 아이콘 글꼴은 제외 */
.stApp :is(p,div,span,button,input,textarea,label,td,th,h1,li,b,code):not([data-testid="stIconMaterial"]){
  font-family:'Inter','Noto Sans KR',sans-serif}
.stApp code{font-family:ui-monospace,Menlo,Consolas,monospace}
/* 레이아웃 */
header[data-testid="stHeader"]{background:transparent}
[data-testid="stMainBlockContainer"]{padding:40px 48px 64px;max-width:none}
[data-testid="stSidebar"]{background:var(--card)}
[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p{font-size:13px;font-weight:600}
[data-testid="stSidebar"] [data-baseweb="select"] > div{min-height:44px;border-radius:12px;border-color:var(--field)}
.logo{display:flex;align-items:center;gap:10px;font-size:22px;font-weight:700;margin:0 0 16px}
.logo .mark{width:28px;height:28px;border-radius:8px;background:var(--brand);display:flex;flex-direction:column;
  justify-content:center;gap:2.5px;padding:0 7px}
.logo .mark i{display:block;height:1.8px;border-radius:2px;background:#fff;width:100%}
.logo .mark i.short{width:70%}
.check{display:inline-block;width:10px;height:5px;border-left:2.4px solid var(--ok);border-bottom:2.4px solid var(--ok);
  transform:rotate(-45deg) translateY(-2px);margin:0 4px 0 2px}
.page-head{display:flex;align-items:baseline;gap:12px;margin:0 0 8px}
.page-head h1{font-size:40px;font-weight:700;letter-spacing:-0.03em;margin:0;padding:0;line-height:1.2}
.page-head .half{color:var(--muted);font-size:16px;font-variant-numeric:tabular-nums}
.sub-h{font-size:14px;font-weight:600;letter-spacing:0.08em;margin:32px 0 12px}
.caption{font-size:13px;color:var(--muted);line-height:1.6;margin:0 0 12px}
.num,.m-value,.c-value,.pct,.delta{font-variant-numeric:tabular-nums}

/* 화면 전환 알약 */
[data-testid="stButtonGroup"] button{height:48px;padding:0 22px;border-radius:999px;border:1.5px solid var(--text);
  background:transparent;color:var(--text);font-size:15px;font-weight:500}
[data-testid="stButtonGroup"] button p{font-size:15px}
[data-testid="stButtonGroup"] div:has(> button){gap:8px}
[data-testid="stButtonGroup"] button:hover{background:var(--hover);color:var(--text);border-color:var(--text)}
[data-testid="stButtonGroup"] button[kind$="Active"],[data-testid="stButtonGroup"] button[kind$="Active"]:hover{
  background:var(--text);color:#fff;border-color:var(--text)}

/* 버튼 */
.stButton button,.stDownloadButton button{min-height:44px;padding:0 20px;border-radius:999px;border:1.5px solid var(--text);
  background:transparent;color:var(--text);font-size:15px;font-weight:500}
.stButton button:hover,.stDownloadButton button:hover{background:var(--hover);color:var(--text);border-color:var(--text)}
.stButton button[kind="primary"],.stButton button[kind="primary"]:hover{background:var(--text);color:#fff}
.stButton button p,.stDownloadButton button p{font-size:15px}

/* 지표 카드 */
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:16px;margin:0 0 16px}
.metric{background:var(--card);border-radius:24px;padding:20px}
.m-label{font-size:13px;color:var(--muted);margin-bottom:6px}
.m-value{font-size:clamp(18px,1.6vw,24px);font-weight:700;white-space:nowrap}
.m-sub{font-size:13px;color:var(--muted);min-height:1em}

/* 표 */
.table-card{background:var(--card);border-radius:24px;overflow-x:auto;margin:0 0 16px;padding:4px 8px}
.table-card table{border-collapse:collapse;width:100%;margin:0;border:0}
.table-card th,.table-card td{padding:0 12px;height:48px;text-align:left;white-space:nowrap;
  border:0;border-bottom:1px solid var(--line);background:transparent}
.table-card tbody tr:last-child td{border-bottom:0}
.table-card th{font-size:13px;font-weight:600;color:var(--muted)}
.table-card td{font-size:14px;color:var(--text)}
.table-card th.num,.table-card td.num{text-align:right}
.table-card tbody tr:hover td{background:var(--hover)}
.table-card table.wide th,.table-card table.wide td{font-size:13px}
.table-card table.wide th:first-child,.table-card table.wide td:first-child{position:sticky;left:0;background:var(--card);z-index:1}
.table-card table.wide tbody tr:hover td:first-child{background:var(--hover)}
[data-testid="stExpanderDetails"] .table-card{border-radius:0;padding:0;border-top:1px solid var(--line)}

/* 상태: 색 글자만 */
.status{font-weight:600}
.status.ok{color:var(--ok)} .status.info{color:var(--info)} .status.warn{color:var(--warn)} .status.error{color:var(--error)}
.delta{color:var(--text)} .delta.up{color:var(--ok)}

/* 집행률 */
.rate{display:inline-flex;align-items:center;gap:8px}
.bar{display:inline-block;width:80px;height:8px;border-radius:999px;background:var(--line);overflow:hidden}
.bar span{display:block;height:100%;border-radius:999px;background:var(--brand)}
.bar.over span{background:var(--error)}

/* 알림 */
.alert{border-radius:16px;padding:14px 18px;margin:0 0 16px;background:var(--info-bg);color:var(--info)}
.alert.success{background:var(--ok-bg);color:var(--ok)}
.alert.warning{background:var(--warn-bg);color:var(--warn)}
.alert.error{background:var(--error-bg);color:var(--error)}

/* 이슈 건수 */
.counts{display:flex;flex-wrap:wrap;gap:12px;margin-bottom:16px}
.count{background:var(--card);border-radius:16px;padding:14px 18px;min-width:120px}
.c-label{font-size:13px;color:var(--muted)}
.c-value{font-size:20px;font-weight:700}

/* 펼침 목록 */
[data-testid="stExpander"]{margin-bottom:4px}
[data-testid="stExpander"] details{background:var(--card);border:0;border-radius:16px}
[data-testid="stExpander"] summary{min-height:56px;padding:0 20px;border-radius:16px}
[data-testid="stExpander"] summary:hover{background:var(--hover)}
[data-testid="stExpander"] summary p{font-size:16px;font-weight:500}
[data-testid="stExpanderDetails"]{padding:0 20px 20px}
.verdict{margin:16px 0 8px}
.body-text{margin:0 0 12px}
.body-text ul{margin:0 0 12px;padding-left:20px}

/* 질문하기 */
.chat-user{margin:12px 0 12px auto;width:fit-content;max-width:70%;background:var(--text);color:#fff;
  border-radius:20px;padding:12px 18px}
[class*="st-key-asst_"]{background:var(--card);border-radius:24px;padding:20px 24px;max-width:85%}
[class*="st-key-asst_"] [data-testid="stExpander"] details{background:var(--bg)}
[data-testid="stChatInput"]{border-radius:999px}
[data-testid="stChatInput"] > div{border-radius:999px;border:1px solid var(--field);background:var(--card);min-height:52px}
code{background:var(--hover);border-radius:6px;padding:2px 6px;font-size:13px}
</style>
"""
CHECK = '<span class="check" aria-hidden="true"></span>'  # st.html이 SVG를 지우므로 CSS로 그림
LOGO = ('<div class="logo"><span class="mark" aria-hidden="true"><i></i><i class="short"></i><i></i></span>'
        '헤슬 장부</div>')


# ---------- HTML 조각 ----------
def won(v: float) -> str:
    return f"{v:,.0f}원"


def signed(v: float, plus: bool = False) -> str:
    if v < 0:
        return f"{MINUS}{abs(v):,.0f}원"
    return f"{'+' if plus else ''}{v:,.0f}원"


def delta(v: float, plus: bool = False) -> str:
    return f'<span class="delta{" up" if v > 0 else ""}">{signed(v, plus)}</span>'


def status(text: str, cls: str | None = None) -> str:
    return f'<span class="status {cls or STATUS.get(text, "")}">{e(text)}</span>'


def cell(v) -> str:
    if isinstance(v, pd.Timestamp):
        return f"{v:%Y-%m-%d}"
    if isinstance(v, (list, tuple)):
        return ", ".join(map(str, v))
    return "" if v is None or (not isinstance(v, str) and pd.isna(v)) else str(v)


def table(rows, cols, num=(), cls="") -> str:
    head = "".join(f'<th{" class=num" if c in num else ""}>{e(c)}</th>' for c in cols)

    def td(r, c):
        v = r[c]
        if c == "증감" and pd.notna(v):
            return f'<td class="num">{delta(v)}</td>'
        if c in num and pd.notna(v):
            return f'<td class="num">{won(v)}</td>'
        if c == "상태" and v in STATUS:
            return f"<td>{status(v)}</td>"
        return f"<td>{e(cell(v))}</td>"

    body = "".join("<tr>" + "".join(td(r, c) for c in cols) + "</tr>" for r in rows)
    cls_attr = f' class="{cls}"' if cls else ""
    return (f'<div class="table-card"><table{cls_attr}><thead><tr>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>")


def record_table(record_id: str) -> str:
    _, row = find_record(full, record_id)
    row = row.dropna()
    cols = list(row.index)
    return table([row.to_dict()], cols, num=[c for c in cols if c in MONEY], cls="wide")


def metric(label, value, sub="") -> str:
    return (f'<div class="metric"><div class="m-label">{e(label)}</div>'
            f'<div class="m-value">{e(value)}</div><div class="m-sub">{e(sub)}</div></div>')


def caption(text: str) -> str:
    return f'<p class="caption">{text}</p>'


def alert(text: str, kind: str = "info") -> str:
    return f'<div class="alert {kind}">{text}</div>'


def show(*parts: str) -> None:
    st.html("".join(parts))


# ---------- 데이터·AI ----------
@st.cache_data
def ledger():
    return load_ledger(DATA)


@st.cache_resource(show_spinner="기록 검색 색인을 만드는 중 (HuggingFace 임베딩)...")
def record_index():
    return RecordIndex(build_documents(ledger()))


@st.cache_resource
def llm():
    return LLM()


def get_llm():
    try:
        return llm()
    except LLMError as err:
        st.error(str(err))
        return None


state = st.session_state
state.setdefault("corrections", {})   # record_id -> 수락한 분류
state.setdefault("suggestions", {})   # record_id -> Suggestion
state.setdefault("drafts", {})        # record_id -> 보완 요청 문구
state.setdefault("chats", {})         # user -> [(question, Answer)]
state.setdefault("page", PAGES[0])
state.setdefault("nav", PAGES[0])

st.html(CSS)

# ---------- 사이드바 ----------
full = ledger()
with st.sidebar:
    st.html(LOGO)
    user = st.selectbox("사용자", list(USERS), index=1, format_func=lambda u: f"{u} ({USERS[u]})")
    depts = visible_departments(full, user)
    scope = "전체 부서" if depts is ALL else ", ".join(sorted(depts))
    show(caption(f"조회 범위: <b>{e(scope)}</b>"))
    half = st.selectbox("반기", sorted(full.summary.index, reverse=True))

view = filter_ledger(full, user)
has_all = depts is ALL


def _keep_page():
    if state.nav is None:          # 선택된 알약을 다시 눌러 선택이 풀리면 이전 화면 유지
        state.nav = state.page
    state.page = state.nav


head = st.empty()
page = st.pills("화면", PAGES, key="nav", on_change=_keep_page,
                label_visibility="collapsed") or state.page
head.html(f'<div class="page-head"><h1>{e(page)}</h1><span class="half">{e(half)}</span></div>')

# ---------- 자금 현황 ----------
if page == "자금 현황":
    parts = []
    if has_all:
        s = fund_status(full, half)
        parts.append('<div class="metrics">' + "".join([
            metric("현재 잔액", won(s.balance)),
            metric("승인 미지급", won(s.approved_unpaid), f"{len(s.unpaid_ids)}건"),
            metric("지급 반영 잔액", won(s.balance_after_unpaid)),
            metric("검토 전 요청", won(s.pending_review), f"{len(s.pending_ids)}건"),
            metric("남은 예상 입금", won(s.expected_income_remaining)),
        ]) + "</div>")
        diffs = reconcile(full, half)
        if diffs:
            parts.append(alert(f"시트 요약값과 원장 재계산 값이 {len(diffs)}곳 다릅니다.", "error")
                         + table(diffs, list(diffs[0]), num=("시트 값", "계산 값")))
        else:
            parts.append(f'<p class="caption" style="display:flex;align-items:center;gap:6px">{CHECK}'
                         "시트 요약값과 대조함 · 원장(거래·정산·지급예정)에서 다시 계산한 값이 모두 일치</p>")
    else:
        parts.append(alert("회사 전체 잔액은 회장·재무 담당자만 볼 수 있습니다 (권한기준 POL-001/002). 부서 예산만 표시합니다."))

    open_statuses = ["승인", "요청", "검토 중"]
    oc = view.claims[(view.claims["반기"] == half) & view.claims["상태"].isin(open_statuses)]
    op = view.payments[(view.payments["반기"] == half) & view.payments["상태"].isin(open_statuses)]
    upcoming = [{"ID": r["정산 ID"], "상태": r["상태"], "부서": r["요청 부서"], "내용": r["사용 목적"],
                 "금액": r["승인액"] if pd.notna(r["승인액"]) else r["요청액"],
                 "지급 예정일": r["지급 예정일"], "메모": r["처리 메모"]} for _, r in oc.iterrows()]
    upcoming += [{"ID": r["지급예정 ID"], "상태": r["상태"], "부서": r["요청 부서"], "내용": r["지급 목적"],
                  "금액": r["승인액"] if pd.notna(r["승인액"]) else r["예정액"],
                  "지급 예정일": r["지급 예정일"], "메모": r["처리 메모"]} for _, r in op.iterrows()]
    upcoming.sort(key=lambda r: cell(r["지급 예정일"]) or "9999")
    parts.append('<div class="sub-h">앞으로 나갈 돈</div>')
    parts.append(table(upcoming, ["ID", "상태", "부서", "내용", "금액", "지급 예정일", "메모"], num=("금액",))
                 if upcoming else caption("예정된 지급이 없습니다."))

    parts.append('<div class="sub-h">예산 집행 현황</div>')
    rows = ""
    for _, r in budget_status(view, half).iterrows():
        rate = (r["집행액"] + r["승인된 미지급액"]) / r["편성액"]
        rows += (f"<tr><td>{r['예산 ID']}</td><td>{e(r['사용 부서'])}</td><td>{e(r['지출 항목'])}</td>"
                 + "".join(f'<td class="num">{won(r[k])}</td>'
                           for k in ["편성액", "집행액", "승인된 미지급액", "잔여 예산", "미지급 반영 잔여 예산"])
                 + f'<td><span class="rate"><span class="bar{" over" if rate > 1 else ""}">'
                   f'<span style="width:{min(rate, 1) * 100:.0f}%"></span></span>'
                   f'<span class="pct">{rate:.0%}</span></span></td></tr>')
    if rows:
        parts.append('<div class="table-card"><table><thead><tr><th>예산 ID</th><th>사용 부서</th><th>지출 항목</th>'
                     '<th class="num">편성액</th><th class="num">집행액</th><th class="num">승인된 미지급액</th>'
                     '<th class="num">잔여 예산</th><th class="num">미지급 반영 잔여 예산</th><th>집행률</th></tr></thead>'
                     f"<tbody>{rows}</tbody></table></div>")
    show(*parts)

# ---------- 정합성 점검 ----------
elif page == "정합성 점검":
    can_manage = user == "이헤슬"  # POL-002/011: 회계 기록 관리·보완 요청은 재무 담당자
    issues = check_all(view)
    if not issues:
        show(alert("발견된 이상 항목이 없습니다.", "success"))
    else:
        counts = pd.Series([CODE_LABEL[i.code] for i in issues]).value_counts()
        parts = ['<div class="counts">' + "".join(
            f'<div class="count"><div class="c-label">{e(k)}</div><div class="c-value">{v}건</div></div>'
            for k, v in counts.items()) + "</div>"]
        if not can_manage:
            parts.append(caption("정정·보완 요청은 재무 담당자(이헤슬)만 할 수 있습니다 (POL-002/011). 여기서는 조회만 됩니다."))
        if state.corrections:
            parts.append(alert("수락한 분류 정정: " + ", ".join(f"{e(k)} → {e(v)}" for k, v in state.corrections.items()),
                               "success"))
        show(*parts)

        for n, i in enumerate(issues):
            fixed = i.record_id in state.corrections and i.code == "CATEGORY_MISMATCH"
            mark = ":green[정정 반영]" if fixed else f":{SEV_COLOR[i.severity]}[●]"
            with st.expander(f"{mark} [{CODE_LABEL[i.code]}] {i.record_id} — {i.department}"):
                body = [f'<p class="body-text">{e(i.message)}</p>', record_table(i.record_id)]
                ev = None
                if i.code == "CATEGORY_MISMATCH":
                    ev = category_evidence(full, i.record_id)
                    text = {
                        CONFIRMED: f"<b>{e(ev.current)} → {e(str(ev.suggested))}</b> "
                                   f"(예산과 무관한 근거 {ev.independent_support}개 일치)",
                        SUSPECT_BUDGET: f"독립 근거는 현재 항목 '{e(ev.current)}'를 지지합니다. 예산 ID 연결을 확인하세요.",
                        NEEDS_REVIEW: "근거가 부족하거나 엇갈려 정정을 제안하지 않습니다"
                                      + (f" (참고: 독립 근거 다수는 '{e(ev.leaning)}')" if ev.leaning else "") + ".",
                    }[ev.verdict]
                    body.append(f'<p class="verdict">{status(ev.verdict, VERDICT[ev.verdict])} {text}</p>')
                    body.append(table([{
                        "근거": x.source, "가리키는 항목": x.category or "판단 보류",
                        "독립 근거": "●" if x.independent else "○ (예산, 참고만)", "설명": x.note,
                        "기록": ", ".join(x.refs[:5]) + (" …" if len(x.refs) > 5 else ""),
                    } for x in ev.sources], ["근거", "가리키는 항목", "독립 근거", "설명", "기록"]))
                show(*body)
                if not can_manage:
                    continue
                if ev is not None and not fixed:
                    with st.container(horizontal=True):
                        ask_ai = st.button("AI 판정 설명", key=f"sug{n}")
                        accept = ev.verdict == CONFIRMED and st.button(
                            f"정정 수락: {ev.suggested}", key=f"acc{n}", type="primary")
                    if ask_ai and (m := get_llm()):
                        with st.spinner("근거를 설명하는 중..."):
                            try:
                                state.suggestions[i.record_id] = suggest_category(m, full, i)
                            except (LLMError, ValueError) as err:
                                st.error(f"설명 실패: {err}")
                    if accept:
                        state.corrections[i.record_id] = ev.suggested
                        st.rerun()
                    if sug := state.suggestions.get(i.record_id):
                        show(alert(e(sug.reason)))
                elif i.code in ("MISSING_FIELD", "MISSING_LINK", "LATE_CLAIM"):
                    if st.button("보완 요청 문구 만들기", key=f"drf{n}") and (m := get_llm()):
                        with st.spinner("작성 중..."):
                            try:
                                state.drafts[i.record_id] = draft_supplement_request(m, full, i)
                            except LLMError as err:
                                st.error(f"작성 실패: {err}")
                    if d := state.drafts.get(i.record_id):
                        st.text_area("보완 요청 (복사해서 보내기)", d, key=f"txt{n}")

# ---------- 질문하기 ----------
elif page == "질문하기":
    show(caption(f"<b>{e(user)}</b> 권한으로 답합니다. 금액은 도구 결과에서만 가져오고, 근거 기록 ID와 검증 결과를 함께 보여줍니다."))
    samples = ["이번 반기 외부 전문가비 남은 예산이랑 앞으로 나갈 돈 알려줘",
               "교육·지식관리부 예산은?", "지금 회사 잔액 얼마야?", "작년 하반기 행사 운영비는 어디에 썼어?"]
    picked = None
    with st.container(horizontal=True):
        for q in samples:
            if st.button(q, key=f"sample_{q}"):
                picked = q
    history = state.chats.setdefault(user, [])

    for n, (q, ans) in enumerate(history):
        show(f'<div class="chat-user">{e(q)}</div>')
        with st.container(key=f"asst_{n}"):
            st.markdown(ans.text)
            badges = []
            if ans.denied:
                badges.append(status("권한 밖", "error") + " 요청 거절")
            if ans.revised:
                badges.append(status("다시 작성", "info") + " 근거 없는 금액을 발견해 한 번 다시 작성함")
            if ans.warnings:
                badges.append(status("확인 필요", "warn") + " " + e(" / ".join(ans.warnings)))
            elif not ans.denied:
                badges.append(status("검증 완료", "ok") + " 답변의 금액이 모두 도구 결과와 일치")
            show(caption(" · ".join(badges)))
            if ans.evidence_ids:
                with st.expander(f"근거 기록 {len(ans.evidence_ids)}건"):
                    parts = []
                    for rid in ans.evidence_ids:
                        kind, _ = find_record(full, rid)
                        parts += [f'<p class="body-text"><b>{e(rid)}</b> ({e(kind)})</p>', record_table(rid)]
                    show(*parts)
            with st.expander("에이전트가 호출한 도구"):
                show("<br>".join(f"<code>{e(t['tool'])}({e(str(t['args']))})</code>" for t in ans.tool_log)
                     or caption("호출한 도구가 없습니다."))

    question = st.chat_input("회계 기록에 대해 물어보세요") or picked
    if question and (m := get_llm()):
        with st.spinner("도구로 기록을 확인하는 중..."):
            past = [msg for q, a in history[-3:] for msg in
                    ({"role": "user", "content": q}, {"role": "assistant", "content": a.text})]
            ans = Agent(m, full, user, record_index()).ask(question, history=past)
        history.append((question, ans))
        st.rerun()

# ---------- 예산안 ----------
else:
    lines = plan_lines(full, corrections=state.corrections, departments=depts)
    review = [l for l in lines if l.status == REVIEW_LINE]
    as_of = full.summary.loc[CURRENT_HALF, "기준일"]
    plan_df = plan_table(lines)
    num_cols = [c for c in plan_df.columns
                if c.endswith(("사용", "편성", "제안")) or c in ("가중 평균", "증감", "확인 필요 금액")]
    parts = [
        caption("제안액 = 3개 반기 사용액(집행 + 승인 미지급) 가중 평균(20/30/50%) × 1.1 → 10만원 단위 올림. "
                f"숫자는 코드가 계산하고 AI는 증감 사유만 씁니다. {CURRENT_HALF} 실적은 {as_of:%Y-%m-%d} 기준입니다."),
        '<div class="metrics">'
        + metric(f"{TARGET} 제안 합계", won(sum(l.proposed for l in lines)))
        + metric(f"{CURRENT_HALF} 편성 합계", won(sum(l.history[-1]["편성"] for l in lines)))
        + metric("확인 필요 항목", f"{len(review)}개", won(sum(l.uncertain for l in lines)) if review else "")
        + "</div>",
    ]
    if review:
        parts.append(alert("분류 불일치가 해결되지 않은 기록이 있는 항목은 '확인 필요'로 표시됩니다. "
                           "정합성 점검에서 정정을 수락하면 '확정'으로 바뀝니다.", "warning"))
    parts.append(table(plan_df.to_dict("records"), list(plan_df.columns), num=num_cols, cls="wide"))
    show(*parts)

    plan_key = (user, tuple(sorted(state.corrections.items())))  # 사용자·정정 상태가 바뀌면 다시 작성
    narrative = state.setdefault("plan_narratives", {}).get(plan_key)
    if has_all and st.button("AI 증감 사유 작성", type="primary") and (m := get_llm()):
        with st.spinner("기록을 근거로 증감 사유를 쓰는 중..."):
            try:
                narrative = state.plan_narratives[plan_key] = explain_plan(m, lines)
            except LLMError as err:
                st.error(f"작성 실패: {err}")
    if narrative:
        out = [alert(e(narrative.summary))]
        if narrative.warnings:
            out.append(caption(status("확인 필요", "warn") + " 표에 없는 금액이 설명에 있습니다: "
                               + e(", ".join(narrative.warnings))))
        else:
            out.append(caption(status("검증 완료", "ok") + " 설명 속 금액이 모두 계산 결과와 일치"))
        show(*out)

    for l in lines:
        mark = ":green[확정]" if l.status == CONFIRMED_LINE else ":orange[확인 필요]"
        change = signed(l.change, plus=True)
        change = f":green[{change}]" if l.change > 0 else change
        with st.expander(f"{mark} {l.key} — {won(l.proposed)} ({change})"):
            body = []
            if narrative and l.key in narrative.reasons:
                body.append(f'<p class="body-text"><b>사유</b>: {e(narrative.reasons[l.key])}</p>')
            if l.notes:
                body.append('<div class="body-text"><ul>' + "".join(f"<li>{e(x)}</li>" for x in l.notes) + "</ul></div>")
            for h, items in l.spend.items():
                if items:
                    body.append(caption(f"{h} 주요 지출: " + ", ".join(
                        f"{rid} {e(t) if isinstance(t, str) and t.strip() else '(내역 없음)'} {won(a)}"
                        for rid, t, a in items[:3])))
            body.append(caption("근거 ID: " + ", ".join(l.evidence_ids)))
            show(*body)

    md = to_markdown(lines, narrative.summary if narrative else "", narrative.reasons if narrative else None,
                     as_of=f"{as_of:%Y-%m-%d}")
    with st.container(horizontal=True):
        st.download_button("Markdown 내려받기", md, file_name=f"budget_{TARGET}.md", mime="text/markdown")
        st.download_button("CSV 내려받기", plan_df.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"budget_{TARGET}.csv", mime="text/csv")
