"""OpenAI 클라이언트 래퍼. 테스트에서는 client를 가짜로 바꿔 끼운다."""
from __future__ import annotations

import json
import os

from dotenv import load_dotenv

DEFAULT_MODEL = "gpt-5.4-mini"  # .env의 OPENAI_MODEL로 바꿀 수 있음


class LLMError(RuntimeError):
    pass


def api_key() -> str:
    load_dotenv()
    key = os.environ.get("OPENAI_API_KEY") or os.environ.get("OPEN_AI_KEY")
    if not key:
        raise LLMError("OpenAI API 키가 없습니다. .env에 OPENAI_API_KEY(또는 OPEN_AI_KEY)를 넣어 주세요.")
    return key


class LLM:
    def __init__(self, client=None, model: str | None = None):
        if client is None:
            from openai import OpenAI
            client = OpenAI(api_key=api_key())
        self.client = client
        self.model = model or os.environ.get("OPENAI_MODEL", DEFAULT_MODEL)

    def chat(self, messages: list[dict], tools: list[dict] | None = None, **kwargs):
        params = {"model": self.model, "messages": messages, **kwargs}
        if tools:
            params["tools"] = tools
        resp = self.client.chat.completions.create(**params)
        return resp.choices[0].message

    def json(self, system: str, user: str) -> dict:
        msg = self.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={"type": "json_object"},
        )
        try:
            data = json.loads(msg.content or "")
        except json.JSONDecodeError as e:
            raise LLMError(f"모델 응답이 JSON이 아닙니다: {msg.content!r}") from e
        if not isinstance(data, dict):
            raise LLMError(f"모델 응답이 JSON 객체가 아닙니다: {data!r}")
        return data
