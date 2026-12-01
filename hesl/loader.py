"""회계 시트(xlsx)를 읽어 표 단위 DataFrame으로 만든다.

시트마다 위쪽에 제목·관리 정보가 있고, 실제 표는 헤더 행부터 시작한다.
헤더 행은 첫 칸 이름으로 찾고, 데이터 행은 첫 칸이 ID 패턴과 맞는 동안만 읽는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import openpyxl
import pandas as pd

# 시트 이름 -> (헤더 첫 칸, 데이터 행 첫 칸 패턴)
TABLES = {
    "summary": ("예산", "반기", r"^\d{4}-H[12]$"),
    "budget": ("예산", "예산 ID", r"^BUD-"),
    "txns": ("거래내역", "거래 ID", r"^TXN-"),
    "claims": ("정산요청", "정산 ID", r"^CLM-"),
    "payments": ("지급예정", "지급예정 ID", r"^PAY-"),
    "policies": ("권한기준", "규칙 ID", r"^POL-"),
}

MONEY_COLUMNS = {
    "기초 잔액", "예상 수입", "실제 수입", "실제 지출", "잔액", "승인된 미지급액",
    "지급 반영 잔액", "검토 전 요청액", "편성액", "집행액", "잔여 예산",
    "미지급 반영 잔여 예산", "금액", "요청액", "승인액", "예정액", "우선순위",
}
DATE_COLUMNS = {
    "기준일", "승인일", "거래일", "사용일", "요청일", "지급 예정일", "지급일",
    "등록일", "적용 시작일", "적용 종료일",
}


@dataclass(frozen=True)
class Ledger:
    summary: pd.DataFrame   # index: 반기
    budget: pd.DataFrame
    txns: pd.DataFrame
    claims: pd.DataFrame
    payments: pd.DataFrame
    policies: pd.DataFrame


def _read_table(rows: list[tuple], header_first: str, id_pattern: str) -> pd.DataFrame:
    pattern = re.compile(id_pattern)
    start = next((i for i, r in enumerate(rows) if r and r[0] == header_first), None)
    if start is None:
        raise ValueError(f"헤더 '{header_first}' 행을 찾을 수 없습니다")
    header = [h for h in rows[start] if h is not None]
    records = []
    for r in rows[start + 1:]:
        first = r[0] if r else None
        if not isinstance(first, str) or not pattern.match(first):
            if records:
                break
            continue
        records.append(list(r[: len(header)]))
    df = pd.DataFrame(records, columns=header)
    return _clean(df)


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.replace({"": pd.NA})
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)
            df[col] = df[col].replace({"": pd.NA})
        if col in MONEY_COLUMNS:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        elif col in DATE_COLUMNS:
            df[col] = pd.to_datetime(df[col], errors="coerce")
    return df


def _half_from_budget_id(budget_id) -> str | None:
    if isinstance(budget_id, str):
        m = re.match(r"^BUD-(\d{4}-H[12])-", budget_id)
        if m:
            return m.group(1)
    return None


RECORD_TABLES = {
    "BUD": ("예산", "budget", "예산 ID"),
    "TXN": ("거래", "txns", "거래 ID"),
    "CLM": ("정산", "claims", "정산 ID"),
    "PAY": ("지급예정", "payments", "지급예정 ID"),
}


def find_record(ledger: Ledger, record_id: str) -> tuple[str, pd.Series]:
    """ID 접두사로 표를 골라 한 행을 찾는다. (종류, 행)"""
    prefix = record_id.split("-")[0]
    if prefix not in RECORD_TABLES:
        raise KeyError(record_id)
    kind, attr, id_col = RECORD_TABLES[prefix]
    df = getattr(ledger, attr)
    match = df[df[id_col] == record_id]
    if match.empty:
        raise KeyError(record_id)
    return kind, match.iloc[0]


def load_ledger(path: str | Path) -> Ledger:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    sheets: dict[str, list[tuple]] = {}
    for sheet_name, _, _ in TABLES.values():
        if sheet_name not in wb.sheetnames:
            raise ValueError(f"필수 시트 '{sheet_name}'가 없습니다")
        if sheet_name not in sheets:
            sheets[sheet_name] = list(wb[sheet_name].iter_rows(values_only=True))
    wb.close()

    tables = {key: _read_table(sheets[s], h, p) for key, (s, h, p) in TABLES.items()}
    tables["summary"] = tables["summary"].set_index("반기")
    for key in ("claims", "payments"):
        tables[key]["반기"] = tables[key]["예산 ID"].map(_half_from_budget_id)
    return Ledger(**tables)
