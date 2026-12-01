"""현재 앱 화면을 실제 데이터로 채운 정적 HTML을 만든다 (Claude Design 결과 "장부" 스타일).

실행: python scripts/make_design_example.py  →  design/example.html
"""
import html
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hesl.budget_plan import TARGET, plan_lines, plan_table  # noqa: E402
from hesl.evidence import category_evidence  # noqa: E402
from hesl.finance import budget_status, fund_status  # noqa: E402
from hesl.loader import find_record, load_ledger  # noqa: E402
from hesl.rules import check_all  # noqa: E402

L = load_ledger(ROOT / "data" / "acct.xlsx")
H = "2026-H2"
e = html.escape
LABEL = {"CATEGORY_MISMATCH": "분류 불일치", "MISSING_FIELD": "필수값 누락", "MISSING_LINK": "연결 누락",
         "LATE_CLAIM": "지연 정산", "CONDITIONAL_PAYMENT": "조건부 지급", "APPROVAL_VIOLATION": "승인 규칙 위반"}
SEV = {"CATEGORY_MISMATCH": "warning", "MISSING_FIELD": "warning", "MISSING_LINK": "info", "LATE_CLAIM": "info",
       "CONDITIONAL_PAYMENT": "info", "APPROVAL_VIOLATION": "error"}
STATUS = {"승인": "ok", "확정": "ok", "지급 완료": "ok", "요청": "info", "검토 중": "info", "확인 필요": "warn"}
VERDICT = {"정정 제안": "ok", "확인 필요": "info", "예산 연결 의심": "warn"}
MONEY = ("금액", "요청액", "승인액", "예정액")
MINUS = "−"  # 증감 표시용 수학 기호 마이너스
CHEVRON = ('<svg aria-hidden="true" class="chev" fill="none" height="16" stroke="currentColor" stroke-width="2" '
           'viewBox="0 0 24 24" width="16"><path d="M9 6l6 6-6 6"></path></svg>')
CHECK = ('<svg aria-hidden="true" fill="none" height="14" stroke="#1A6648" stroke-width="2.4" viewBox="0 0 24 24" '
         'width="14"><path d="M5 12.5l4.5 4.5L19 7"></path></svg>')


def won(v):
    return f"{v:,.0f}원"


def signed(v, plus=False):
    """증감 금액: 음수는 −, plus=True면 0 이상에 +."""
    if v < 0:
        return f"{MINUS}{abs(v):,.0f}원"
    return f"{'+' if plus else ''}{v:,.0f}원"


def delta(v, plus=False):
    return f'<span class="delta{" up" if v > 0 else ""}">{signed(v, plus)}</span>'


def cell(v):
    if isinstance(v, pd.Timestamp):
        return f"{v:%Y-%m-%d}"
    return "" if pd.isna(v) else str(v)


def status(text, cls=None):
    return f'<span class="status {cls or STATUS.get(text, "")}">{e(text)}</span>'


def table(rows, cols, num=(), cls=""):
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


def metric(label, value, sub=""):
    return (f'<div class="metric"><div class="m-label">{e(label)}</div>'
            f'<div class="m-value">{e(value)}</div><div class="m-sub">{e(sub)}</div></div>')


def button(label, primary=False):
    return f'<button type="button"{" class=primary" if primary else ""}>{e(label)}</button>'


def details(summary, body, is_open=False):
    return (f'<details{" open" if is_open else ""}><summary><span>{summary}</span>{CHEVRON}</summary>'
            f'<div class="body">{body}</div></details>')


# ---------- 자금 현황 ----------
s = fund_status(L, H)
metrics = "".join([
    metric("현재 잔액", won(s.balance)),
    metric("승인 미지급", won(s.approved_unpaid), f"{len(s.unpaid_ids)}건"),
    metric("지급 반영 잔액", won(s.balance_after_unpaid)),
    metric("검토 전 요청", won(s.pending_review), f"{len(s.pending_ids)}건"),
    metric("남은 예상 입금", won(s.expected_income_remaining)),
])
c, p = L.claims, L.payments
oc = c[(c["반기"] == H) & c["상태"].isin(["승인", "요청", "검토 중"])]
op = p[(p["반기"] == H) & p["상태"].isin(["승인", "요청", "검토 중"])]
upcoming = [{"ID": r["정산 ID"], "상태": r["상태"], "부서": r["요청 부서"], "내용": r["사용 목적"],
             "금액": r["승인액"] if pd.notna(r["승인액"]) else r["요청액"],
             "지급 예정일": r["지급 예정일"], "메모": r["처리 메모"]} for _, r in oc.iterrows()]
upcoming += [{"ID": r["지급예정 ID"], "상태": r["상태"], "부서": r["요청 부서"], "내용": r["지급 목적"],
              "금액": r["승인액"] if pd.notna(r["승인액"]) else r["예정액"],
              "지급 예정일": r["지급 예정일"], "메모": r["처리 메모"]} for _, r in op.iterrows()]
upcoming.sort(key=lambda r: cell(r["지급 예정일"]) or "9999")

budget_rows = ""
for _, r in budget_status(L, H).iterrows():
    rate = (r["집행액"] + r["승인된 미지급액"]) / r["편성액"]
    budget_rows += (
        f"<tr><td>{r['예산 ID']}</td><td>{e(r['사용 부서'])}</td><td>{e(r['지출 항목'])}</td>"
        + "".join(f'<td class="num">{won(r[k])}</td>'
                  for k in ["편성액", "집행액", "승인된 미지급액", "잔여 예산", "미지급 반영 잔여 예산"])
        + f'<td><span class="rate"><span class="bar{" over" if rate > 1 else ""}">'
          f'<span style="width:{min(rate, 1) * 100:.0f}%"></span></span>'
          f'<span class="pct">{rate:.0%}</span></span></td></tr>')

fund = f"""
<div class="metrics">{metrics}</div>
<p class="caption" style="display:flex;align-items:center;gap:6px;margin:0">{CHECK}시트 요약값과 대조함</p>
<h3>앞으로 나갈 돈</h3>
{table(upcoming, ["ID", "상태", "부서", "내용", "금액", "지급 예정일", "메모"], num=("금액",))}
<h3>예산 집행 현황</h3>
<div class="table-card"><table><thead><tr><th>예산 ID</th><th>사용 부서</th><th>지출 항목</th><th class="num">편성액</th>
<th class="num">집행액</th><th class="num">승인된 미지급액</th><th class="num">잔여 예산</th>
<th class="num">미지급 반영 잔여 예산</th><th>집행률</th></tr></thead>
<tbody>{budget_rows}</tbody></table></div>
"""

# ---------- 정합성 점검 ----------
issues = check_all(L)
counts = pd.Series([LABEL[i.code] for i in issues]).value_counts()
items = ""
for i in issues:
    _, row = find_record(L, i.record_id)
    row = row.dropna()
    cols = list(row.index)
    inner = f"<p>{e(i.message)}</p>" + table([row.to_dict()], cols, num=[c for c in cols if c in MONEY], cls="wide")
    is_open = i.code == "CATEGORY_MISMATCH" and i.record_id in ("TXN-2025-H2-018", "PAY-2026-H2-018")
    if i.code == "CATEGORY_MISMATCH":
        ev = category_evidence(L, i.record_id)
        if ev.verdict == "정정 제안":
            text = (f"<b>{e(ev.current)} → {e(ev.suggested)}</b> "
                    f"(예산과 무관한 근거 {ev.independent_support}개 일치)")
        elif ev.verdict == "확인 필요":
            lean = f" (참고: 독립 근거 다수는 '{e(ev.leaning)}')" if ev.leaning else ""
            text = f"근거가 부족하거나 엇갈려 정정을 제안하지 않습니다{lean}."
        else:
            text = "독립 근거는 현재 항목을 지지합니다. 예산 ID 연결을 확인하세요."
        verdict = f'<p class="verdict">{status(ev.verdict, VERDICT[ev.verdict])} {text}</p>'
        ev_rows = [{"근거": x.source, "가리키는 항목": x.category or "판단 보류",
                    "독립 근거": "●" if x.independent else "○ (예산, 참고만)", "설명": x.note,
                    "기록": ", ".join(x.refs[:5]) + (" …" if len(x.refs) > 5 else "")} for x in ev.sources]
        inner += verdict + table(ev_rows, ["근거", "가리키는 항목", "독립 근거", "설명", "기록"])
        inner += '<div class="actions">' + button("AI 판정 설명")
        if ev.verdict == "정정 제안":
            inner += button(f"정정 수락: {ev.suggested}", primary=True)
        inner += "</div>"
        if i.record_id == "TXN-2025-H2-018":
            inner += ('<div class="alert info">[AI 설명 예시] 원천 정산 CLM-2025-H2-005가 채용·홍보비로 기록돼 있고, '
                      '같은 내역의 다른 반기 거래 TXN-2026-H1-018·TXN-2026-H2-016과 같은 행사 거래 TXN-2025-H2-019도 '
                      '모두 채용·홍보비입니다. 연결 예산 BUD-2025-H2-007도 같은 항목이므로 채용·홍보비로 정정하는 것이 맞습니다.</div>')
    elif i.code in ("MISSING_FIELD", "MISSING_LINK", "LATE_CLAIM"):
        inner += '<div class="actions">' + button("보완 요청 문구 만들기") + "</div>"
    summary = (f'<span class="sev {SEV[i.code]}" aria-hidden="true"></span>'
               f"[{LABEL[i.code]}] {i.record_id} — {e(i.department)}")
    items += details(summary, inner, is_open)

count_cards = "".join(f'<div class="count"><div class="c-label">{e(k)}</div><div class="c-value">{v}건</div></div>'
                      for k, v in counts.items())
check = (f'<div class="counts">{count_cards}</div>'
         '<p class="caption">정정·보완 요청은 재무 담당자(이헤슬)만 할 수 있습니다 (POL-002/011). 다른 사용자는 조회만 됩니다.</p>'
         f'<div class="list">{items}</div>')

# ---------- 질문하기 (예시 대화) ----------
samples = ["이번 반기 외부 전문가비 남은 예산이랑 앞으로 나갈 돈 알려줘", "교육·지식관리부 예산은?",
           "지금 회사 잔액 얼마야?", "작년 하반기 행사 운영비는 어디에 썼어?"]
ask = f"""
<p class="caption"><b>박헤슬</b> 권한으로 답하는 예시입니다. 금액은 도구 결과에서만 가져오고, 근거 기록 ID와 검증 결과를 함께 보여줍니다.</p>
<div class="samples">{"".join(button(q) for q in samples)}</div>
<div class="chat user">이번 반기 외부 전문가비 남은 예산이랑 앞으로 나갈 돈 알려줘</div>
<div class="chat assistant">
  <p>2026-H2 운영·기획부 외부 전문가비(BUD-2026-H2-010)는 편성 5,400,000원 중 2,200,000원을 집행해 <b>잔여 예산 3,200,000원</b>입니다.</p>
  <p>승인됐지만 아직 지급되지 않은 PAY-2026-H2-018(산학협력 프로그램 기획 자문 완료금, 1,200,000원, 12/2 지급 예정)을 반영하면
  <b>미지급 반영 잔여 예산은 2,000,000원</b>입니다. 이 건은 11월 27일 기획 회의 후 결과물 수령 조건으로 지급됩니다.</p>
  <p class="caption">{status("검증 완료", "ok")} 답변의 금액이 모두 도구 결과와 일치</p>
  {details("근거 기록 2건", "BUD-2026-H2-010 (예산) · PAY-2026-H2-018 (지급예정)")}
  {details("에이전트가 호출한 도구", "<code>get_budget({'half': '2026-H2', 'category': '외부 전문가비'})</code><br>"
           "<code>list_upcoming_payments({'budget_id': 'BUD-2026-H2-010'})</code>")}
</div>
<div class="chat user">교육·지식관리부 예산은?</div>
<div class="chat assistant">
  <p>교육·지식관리부 기록은 박헤슬 님의 조회 범위(운영·기획부, POL-004) 밖이라 알려드릴 수 없습니다.</p>
  <p class="caption">{status("권한 밖", "error")} 요청 거절</p>
</div>
<div class="chat-input">회계 기록에 대해 물어보세요</div>
"""

# ---------- 예산안 ----------
lines = plan_lines(L)
review = [l for l in lines if l.status == "확인 필요"]
pt = plan_table(lines)
num_cols = [col for col in pt.columns if col.endswith(("사용", "편성", "제안")) or col in ("가중 평균", "증감", "확인 필요 금액")]
reasons = {
    "운영·기획부 / 외부 전문가비": "외부 기술 교류 자문과 해커톤 멘토 용역, 산학협력 프로그램 조사·기획 자문이 중심이다. "
                           "최근 편성 5,400,000원보다 낮은 3,200,000원으로 제안됐고, PAY-2026-H2-018은 분류 불일치와 "
                           "조건부 지급 사유를 먼저 확인해야 한다.",
    "교육·지식관리부 / 교육 운영비": "교육 교재 인쇄와 실습 준비물 중심의 지출이 이어졌고, 최근 편성 300,000원보다 제안이 500,000원으로 늘어났다.",
}
plan_items = ""
for l in lines:
    body = f"<p><b>사유 (AI 예시)</b>: {e(reasons[l.key])}</p>" if l.key in reasons else ""
    if l.notes:
        body += "<ul>" + "".join(f"<li>{e(n)}</li>" for n in l.notes) + "</ul>"
    for half, spent in l.spend.items():
        if spent:
            body += (f'<p class="caption">{half} 주요 지출: '
                     + ", ".join(f"{rid} {e(t) if isinstance(t, str) and t.strip() else '(내역 없음)'} {won(a)}"
                                 for rid, t, a in spent[:3]) + "</p>")
    body += f'<p class="caption">근거 ID: {", ".join(l.evidence_ids)}</p>'
    summary = f"{status(l.status)}  {e(l.key)} — {won(l.proposed)} ({delta(l.change, plus=True)})"
    plan_items += details(summary, body, l.key in reasons)

plan = f"""
<p class="caption">제안액 = 3개 반기 사용액(집행 + 승인 미지급) 가중 평균(20/30/50%) × 1.1 → 10만원 단위 올림.
숫자는 코드가 계산하고 AI는 증감 사유만 씁니다. 2026-H2 실적은 2026-11-26 기준입니다.</p>
<div class="metrics">
  {metric(f"{TARGET} 제안 합계", won(sum(l.proposed for l in lines)))}
  {metric(f"{H} 편성 합계", won(sum(l.history[-1]["편성"] for l in lines)))}
  {metric("확인 필요 항목", f"{len(review)}개", won(sum(l.uncertain for l in lines)))}
</div>
<div class="alert warning">분류 불일치가 해결되지 않은 기록이 있는 항목은 '확인 필요'로 표시됩니다.
정합성 점검에서 정정을 수락하면 '확정'으로 바뀝니다.</div>
{table(pt.to_dict("records"), list(pt.columns), num=num_cols, cls="wide")}
<div class="actions">{button("AI 증감 사유 작성", primary=True)}</div>
<div class="alert info">[AI 요약 예시] 전반적으로 최근 편성액보다 낮추거나 유지하는 방향으로 제안됐고, 사용 규모가 큰 항목은
실적과 최근 집행 패턴을 반영해 보수적으로 조정됐다. 다만 일부 항목은 분류 불일치·필수값 누락 같은 정합성 이슈가 있어 확정 전 확인이 필요하다.</div>
<p class="caption">{status("검증 완료", "ok")} 설명 속 금액이 모두 계산 결과와 일치</p>
<div class="list">{plan_items}</div>
<div class="actions">{button("Markdown 내려받기")}{button("CSV 내려받기")}</div>
"""

CSS = """
:root{
  --bg:#F5F5F4; --card:#FFFFFF; --line:#EDEDEB; --hover:#F2F2F0; --field:#DCDCD8;
  --text:#1A1A1A; --muted:#5F5F5B;
  --brand:#1E7A55; --brand-bg:#EEF6F1;
  --ok:#1A6648; --ok-bg:#E3F2EA; --warn:#8A5A00; --warn-bg:#FFF4E0;
  --info:#3346A8; --info-bg:#EEF1FE; --error:#B3261E; --error-bg:#FDECEA;
  --r-card:24px; --r-pill:999px; --gap:32px;
}
*{box-sizing:border-box}
body{margin:0;font-family:'Inter','Noto Sans KR',sans-serif;font-size:14px;line-height:1.5;color:var(--text);
  background:var(--bg);display:flex;flex-wrap:wrap;min-height:100vh}
.num,.m-value,.c-value,.pct,.amt,.delta{font-variant-numeric:tabular-nums}

/* 사이드바 */
aside{flex:1 1 240px;max-width:100%;background:var(--card);border-right:1px solid var(--line);padding:24px 20px}
.logo{display:flex;align-items:center;gap:10px;font-size:22px;font-weight:700;margin-bottom:32px}
.logo .mark{width:28px;height:28px;border-radius:8px;background:var(--brand);display:grid;place-items:center}
aside label{display:block;font-size:13px;font-weight:600;margin:0 0 8px}
select{width:100%;height:44px;border-radius:12px;border:1px solid var(--field);background:var(--card);
  padding:0 12px;font:inherit;color:var(--text);margin-bottom:12px}
aside .caption{margin:0 0 24px}

/* 본문 */
main{flex:999 1 560px;min-width:0;padding:40px 48px 64px}
.page-head{display:flex;align-items:baseline;gap:12px;margin-bottom:24px}
.page-head h1{font-size:40px;font-weight:700;letter-spacing:-0.03em;margin:0}
.page-head .half{color:var(--muted);font-size:16px;font-variant-numeric:tabular-nums}
nav{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:var(--gap)}
nav button{height:48px;padding:0 22px}
nav button.on{background:var(--text);color:#fff}
section{display:none} section.on{display:block}
h3{font-size:14px;font-weight:600;letter-spacing:0.08em;margin:var(--gap) 0 12px}
p{margin:0 0 12px}
.caption{font-size:13px;color:var(--muted);line-height:1.6}

/* 지표 카드 */
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:16px;margin-bottom:16px}
.metric{background:var(--card);border-radius:var(--r-card);padding:20px}
.m-label{font-size:13px;color:var(--muted);margin-bottom:6px}
.m-value{font-size:24px;font-weight:700}
.m-sub{font-size:13px;color:var(--muted);min-height:1em}

/* 표 */
.table-card{background:var(--card);border-radius:var(--r-card);overflow-x:auto;margin:0 0 16px;padding:4px 8px}
table{border-collapse:collapse;width:100%}
th,td{padding:0 12px;height:48px;text-align:left;white-space:nowrap;border-bottom:1px solid var(--line)}
tbody tr:last-child td{border-bottom:0}
th{font-size:13px;font-weight:600;color:var(--muted)}
td{font-size:14px}
th.num,td.num{text-align:right}
tbody tr:hover td{background:var(--hover)}
table.wide th,table.wide td{font-size:13px}
table.wide th:first-child,table.wide td:first-child{position:sticky;left:0;background:var(--card);z-index:1}
table.wide tbody tr:hover td:first-child{background:var(--hover)}

/* 상태: 색 글자만 */
.status{font-weight:600}
.status.ok{color:var(--ok)} .status.info{color:var(--info)} .status.warn{color:var(--warn)} .status.error{color:var(--error)}

/* 집행률 */
.rate{display:inline-flex;align-items:center;gap:8px}
.bar{display:inline-block;width:80px;height:8px;border-radius:999px;background:var(--line);overflow:hidden}
.bar span{display:block;height:100%;border-radius:999px;background:var(--brand)}
.bar.over span{background:var(--error)}

/* 알림 */
.alert{border-radius:16px;padding:14px 18px;margin:0 0 16px;background:var(--info-bg);color:var(--info)}
.alert.success{background:var(--ok-bg);color:var(--ok)}
.alert.warning{background:var(--warn-bg);color:var(--warn)}
.alert.info{background:var(--info-bg);color:var(--info)}

/* 이슈 건수 */
.counts{display:flex;flex-wrap:wrap;gap:12px;margin-bottom:16px}
.count{background:var(--card);border-radius:16px;padding:14px 18px;min-width:120px}
.c-label{font-size:13px;color:var(--muted)}
.c-value{font-size:20px;font-weight:700}

/* 펼침 목록 */
.list{display:flex;flex-direction:column;gap:12px}
details{background:var(--card);border-radius:16px}
summary{list-style:none;display:flex;align-items:center;justify-content:space-between;gap:12px;
  min-height:56px;padding:0 20px;font-size:16px;font-weight:500;cursor:pointer;border-radius:16px}
summary::-webkit-details-marker{display:none}
summary:hover{background:var(--hover)}
summary .chev{flex:none;color:var(--muted);transition:transform .2s}
details[open] > summary .chev{transform:rotate(90deg)}
.body{padding:0 20px 20px}
.body .table-card{border:0;border-radius:0;padding:0;border-top:1px solid var(--line)}
.sev{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:8px;vertical-align:middle}
.sev.warning{background:var(--warn)} .sev.info{background:var(--info)} .sev.error{background:var(--error)}
.verdict{margin:16px 0 8px}
.delta{color:var(--text)} .delta.up{color:var(--ok)}
ul{margin:0 0 12px;padding-left:20px} li{margin:4px 0}

/* 버튼 */
button{font:inherit;font-size:15px;font-weight:500;height:44px;padding:0 20px;border-radius:var(--r-pill);
  border:1.5px solid var(--text);background:transparent;color:var(--text);cursor:pointer;display:inline-flex;align-items:center;gap:8px}
button:hover{background:var(--hover)}
button.primary,nav button.on{background:var(--text);color:#fff}
.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}

/* 질문하기 */
.samples{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:24px}
.samples button{height:auto;min-height:44px;padding:8px 18px;text-align:left}
.chat{margin:12px 0}
.chat.user{margin-left:auto;width:fit-content;max-width:70%;background:var(--text);color:#fff;border-radius:20px;padding:12px 18px}
.chat.assistant{background:var(--card);border-radius:var(--r-card);padding:20px 24px;max-width:85%}
.chat.assistant details{background:var(--bg);margin-top:8px}
code{background:var(--hover);border-radius:6px;padding:2px 6px;font-size:13px;font-family:ui-monospace,Menlo,monospace}
.chat-input{height:52px;border-radius:var(--r-pill);background:var(--card);border:1px solid var(--field);
  display:flex;align-items:center;padding:0 22px;color:var(--muted);margin-top:24px}
"""

TABS = [("fund", "자금 현황"), ("check", "정합성 점검"), ("ask", "질문하기"), ("plan", f"{TARGET} 예산안")]
nav = "".join(f'<button type="button" data-t="{k}"{" class=on" if k == "fund" else ""}>{e(t)}</button>'
              for k, t in TABS)

page = f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>헤슬 장부 — 디자인 참고용 예시 페이지</title>
<!--
  Claude Design 참고용 정적 페이지 (scripts/make_design_example.py로 생성).
  - 현재 Streamlit 앱(app.py)의 화면 구성과 실제 데이터(data/acct.xlsx)를 옮긴 것. 숫자는 코드가 계산한 실제 값.
  - "[AI ... 예시]" 문구와 질문하기 대화는 실제 실행 결과를 바탕으로 한 예시.
  - 사용자: 노헤슬(회장, 전체) / 이헤슬(재무, 전체+관리, 이 화면) / 김헤슬(교육·지식관리부만) / 박헤슬(운영·기획부만)
-->
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Noto+Sans+KR:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>{CSS}</style></head><body>
<aside>
  <div class="logo"><span class="mark" aria-hidden="true"><svg fill="none" height="14" stroke="#fff" stroke-width="1.8"
    viewBox="0 0 14 14" width="14"><path d="M2 3h10M2 7h7M2 11h10"></path></svg></span>헤슬 장부</div>
  <label for="who">사용자</label>
  <select id="who"><option>노헤슬 (회장)</option><option selected>이헤슬 (재무)</option>
  <option>김헤슬 (교육·지식관리부)</option><option>박헤슬 (운영·기획부)</option></select>
  <p class="caption">조회 범위: <b>전체 부서</b></p>
  <label for="half">반기</label>
  <select id="half"><option>2026-H2</option><option>2026-H1</option><option>2025-H2</option></select>
</aside>
<main>
  <div class="page-head"><h1 id="page-title">자금 현황</h1><span class="half">{H}</span></div>
  <nav aria-label="화면">{nav}</nav>
  <section id="fund" class="on">{fund}</section>
  <section id="check">{check}</section>
  <section id="ask">{ask}</section>
  <section id="plan">{plan}</section>
</main>
<script>
document.querySelectorAll("nav button").forEach(b => b.onclick = () => {{
  document.querySelectorAll("nav button, section").forEach(x => x.classList.remove("on"));
  b.classList.add("on");
  document.getElementById(b.dataset.t).classList.add("on");
  document.getElementById("page-title").textContent = b.textContent;
}});
</script>
</body></html>"""

out = ROOT / "design" / "example.html"
out.parent.mkdir(exist_ok=True)
out.write_text(page, encoding="utf-8")
print(f"{out} ({len(page):,} chars)")
