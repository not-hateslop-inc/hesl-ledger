# 헤슬 장부 (HeSL Ledger)

## 스택
- Python 3.14, pandas, openpyxl
- Streamlit (UI, `app.py`)
- OpenAI SDK: function calling, JSON 모드. 모델 `gpt-5.4-mini` (`OPENAI_MODEL`로 변경)
- sentence-transformers: `jhgan/ko-sroberta-multitask` (RAG 임베딩)
- pytest

## 실행
```
python -m pytest -q
streamlit run app.py
```
- `.env`에 `OPENAI_API_KEY`
- Windows에서 한글이 깨지면 `PYTHONUTF8=1`

## 규칙
- **TDD (훅이 강제, `.claude/hooks/tdd_gate.py`)**: 구현 `.py`보다 `tests/test_<이름>.py`를 먼저 작성.
  - 예외: `__init__.py`, `conftest.py`, `app.py`, `pages/`, `scripts/`
  - 구현 전에 그 테스트가 **실패(red)하는지 훅이 pytest로 확인**한다. 이미 통과하면 구현이 거부되니 실패하는 테스트부터 추가.
  - 테스트는 happy path 위주. 에러 테스트는 `test_error_*`, 파일당 4개 이하.
- 숫자는 pandas가 계산하고 LLM은 계산하지 않는다.
- 권한 필터는 LLM보다 앞(데이터 계층)에서 적용한다.
- 테스트는 오프라인으로 돌린다 (`tests/fakes.py`).
- 커밋과 푸시는 사용자가 요청할 때만 한다.
