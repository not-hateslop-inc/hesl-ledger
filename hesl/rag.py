"""회계 기록 검색 (RAG).

모든 기록(예산·거래·정산·지급예정)을 한 줄 문서로 만들어 HuggingFace 한국어 임베딩으로 색인한다.
검색은 사용자가 볼 수 있는 부서의 문서 안에서만 한다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from hesl.loader import Ledger
from hesl.permissions import ALL

DEFAULT_EMBED_MODEL = "jhgan/ko-sroberta-multitask"

Encoder = Callable[[list[str]], np.ndarray]


@dataclass(frozen=True)
class Doc:
    id: str
    department: str
    half: str | None
    text: str


@dataclass(frozen=True)
class Hit:
    id: str
    department: str
    text: str
    score: float


def _v(x) -> str:
    if pd.isna(x):
        return "-"
    if isinstance(x, pd.Timestamp):
        return f"{x:%Y-%m-%d}"
    if isinstance(x, float):
        return f"{x:,.0f}원"
    return str(x)


def build_documents(ledger: Ledger) -> list[Doc]:
    docs = []
    for _, r in ledger.budget.iterrows():
        docs.append(Doc(r["예산 ID"], r["사용 부서"], r["반기"],
            f"[{r['예산 ID']}] {r['반기']} 예산 | {r['사용 부서']} | {r['지출 항목']} | "
            f"편성 {_v(r['편성액'])} | 산출 근거: {_v(r['산출 근거'])}"))
    for _, r in ledger.txns.iterrows():
        docs.append(Doc(r["거래 ID"], r["업무 부서"], r["반기"],
            f"[{r['거래 ID']}] {_v(r['거래일'])} {r['입출금 구분']} {_v(r['금액'])} | {r['업무 부서']} | "
            f"{_v(r['분류'])} | {_v(r['거래 내역'])} | 예산 {_v(r['예산 ID'])} | 일정 {_v(r['관련 일정 ID'])}"))
    for _, r in ledger.claims.iterrows():
        docs.append(Doc(r["정산 ID"], r["요청 부서"], r["반기"],
            f"[{r['정산 ID']}] 정산요청 {_v(r['사용일'])} {_v(r['요청액'])} | {r['요청 부서']} {r['요청자']} | "
            f"{_v(r['지출 항목'])} | {_v(r['사용 목적'])} | 상태 {_v(r['상태'])} | 메모 {_v(r['처리 메모'])}"))
    for _, r in ledger.payments.iterrows():
        docs.append(Doc(r["지급예정 ID"], r["요청 부서"], r["반기"],
            f"[{r['지급예정 ID']}] 지급예정 {_v(r['지급 예정일'])} {_v(r['예정액'])} | {r['요청 부서']} | "
            f"{_v(r['지출 항목'])} | {_v(r['지급 목적'])} | 상태 {_v(r['상태'])} | 메모 {_v(r['처리 메모'])}"))
    return docs


def hf_encoder(model_name: str | None = None) -> Encoder:
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(model_name or os.environ.get("HESL_EMBED_MODEL", DEFAULT_EMBED_MODEL))
    return lambda texts: model.encode(texts, normalize_embeddings=True, convert_to_numpy=True)


class RecordIndex:
    def __init__(self, docs: list[Doc], encoder: Encoder | None = None):
        self.docs = docs
        self.encoder = encoder or hf_encoder()
        self.matrix = np.asarray(self.encoder([d.text for d in docs]), dtype=np.float32)

    def search(self, query: str, k: int = 5, departments=ALL) -> list[Hit]:
        if not query.strip():
            return []
        q = np.asarray(self.encoder([query]), dtype=np.float32)[0]
        scores = self.matrix @ q
        order = np.argsort(-scores)
        hits = []
        for i in order:
            d = self.docs[i]
            if departments is not ALL and d.department not in departments:
                continue
            hits.append(Hit(d.id, d.department, d.text, float(scores[i])))
            if len(hits) == k:
                break
        return hits
