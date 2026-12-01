import pytest

from hesl.llm import LLM, LLMError, api_key
from tests.fakes import FakeClient


def test_json_parses_model_reply():
    client = FakeClient(['{"category": "채용·홍보비", "confidence": 0.9}'])
    llm = LLM(client=client, model="test-model")
    assert llm.json("system", "user") == {"category": "채용·홍보비", "confidence": 0.9}
    sent = client.calls[0]
    assert sent["model"] == "test-model"
    assert sent["response_format"] == {"type": "json_object"}


def test_chat_passes_tools_and_returns_message():
    client = FakeClient(["안녕하세요"])
    llm = LLM(client=client, model="m")
    msg = llm.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function"}])
    assert msg.content == "안녕하세요"
    assert client.calls[0]["tools"] == [{"type": "function"}]


def test_api_key_accepts_both_env_names(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPEN_AI_KEY", "k-from-dotenv-style")
    assert api_key() == "k-from-dotenv-style"


def test_error_invalid_json_reply():
    llm = LLM(client=FakeClient(["이건 JSON이 아님"]), model="m")
    with pytest.raises(LLMError):
        llm.json("system", "user")


def test_error_missing_api_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPEN_AI_KEY", raising=False)
    monkeypatch.setattr("hesl.llm.load_dotenv", lambda *a, **k: None)
    with pytest.raises(LLMError):
        api_key()
