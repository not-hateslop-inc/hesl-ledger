"""테스트용 가짜 OpenAI 클라이언트와 가짜 임베딩 인코더."""
import json
from types import SimpleNamespace

import numpy as np


def message(content=None, tool_calls=None):
    return SimpleNamespace(content=content, tool_calls=tool_calls or None, role="assistant")


def tool_call(name, args, call_id="call_1"):
    return SimpleNamespace(
        id=call_id, type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)),
    )


class FakeClient:
    """chat.completions.create(...)가 미리 정한 메시지를 순서대로 돌려준다."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs.get("messages", []))})  # 호출 시점 스냅샷
        reply = self.replies.pop(0)
        if isinstance(reply, str):
            reply = message(reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=reply)])


def fake_encoder(texts):
    """글자 2-gram 해시 벡터 (모델 다운로드 없이 검색 테스트용)."""
    out = np.zeros((len(texts), 512), dtype=np.float32)
    for i, t in enumerate(texts):
        for a, b in zip(t, t[1:]):
            out[i, hash(a + b) % 512] += 1.0
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    return out / np.where(norms == 0, 1, norms)
