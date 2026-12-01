"""TDD gate hook for Claude Code.

pre  (PreToolUse, Write|Edit): 구현 파일(.py)을 고치기 전에 tests/test_<name>.py 가 있어야 한다.
post (PostToolUse, Write|Edit): 테스트 파일을 쓴 뒤 happy path 위주인지, 에러 케이스가 4개 이하인지 확인한다.

규칙
- 구현 파일: tests/ 밖의 .py (단, __init__.py, conftest.py, app.py, pages/, .claude/ 제외)
- 에러 케이스 테스트: 함수 이름이 test_error_ 로 시작
"""
import json
import os
import re
import sys
from pathlib import Path

MAX_ERROR_TESTS = 4
EXEMPT_NAMES = {"__init__.py", "conftest.py", "app.py"}
EXEMPT_DIRS = {"tests", "pages", ".claude", ".venv", "venv", "scripts"}


def project_root() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()


def rel_path(file_path: str, root: Path):
    try:
        return Path(file_path).resolve().relative_to(root)
    except ValueError:
        return None  # 프로젝트 밖 파일은 관여하지 않음


def is_implementation(rel: Path) -> bool:
    if rel.suffix != ".py" or rel.name in EXEMPT_NAMES:
        return False
    return not any(part in EXEMPT_DIRS for part in rel.parts[:-1])


def is_test_file(rel: Path) -> bool:
    return rel.suffix == ".py" and rel.parts[0] == "tests" and rel.name.startswith("test_")


def pre(data: dict, root: Path) -> None:
    rel = rel_path(data.get("tool_input", {}).get("file_path", ""), root)
    if rel is None or not is_implementation(rel):
        return
    test_file = root / "tests" / f"test_{rel.stem}.py"
    if test_file.exists():
        return
    reason = (
        f"[TDD gate] 구현 파일 {rel.as_posix()} 를 수정하기 전에 테스트를 먼저 작성하세요: "
        f"tests/test_{rel.stem}.py\n"
        f"- happy path 위주로 작성\n"
        f"- 에러 케이스는 test_error_ 접두사, 파일당 최대 {MAX_ERROR_TESTS}개"
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=False))


def post(data: dict, root: Path) -> None:
    rel = rel_path(data.get("tool_input", {}).get("file_path", ""), root)
    if rel is None or not is_test_file(rel):
        return
    text = (root / rel).read_text(encoding="utf-8", errors="ignore")
    names = re.findall(r"^\s*(?:async\s+)?def\s+(test_\w+)", text, re.MULTILINE)
    errors = [n for n in names if n.startswith("test_error_")]
    happy = [n for n in names if not n.startswith("test_error_")]
    problems = []
    if len(errors) > MAX_ERROR_TESTS:
        problems.append(f"에러 케이스 테스트가 {len(errors)}개입니다 (최대 {MAX_ERROR_TESTS}개). 중요한 것만 남기세요.")
    if names and len(happy) < len(errors):
        problems.append(f"happy path({len(happy)}개)가 에러 케이스({len(errors)}개)보다 적습니다. happy path 위주로 작성하세요.")
    if names and not happy:
        problems.append("happy path 테스트가 없습니다.")
    if problems:
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": f"[TDD gate] {rel.as_posix()}: " + " ".join(problems),
            }
        }, ensure_ascii=False))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    mode = sys.argv[1] if len(sys.argv) > 1 else "pre"
    data = json.load(sys.stdin)
    root = project_root()
    (pre if mode == "pre" else post)(data, root)


if __name__ == "__main__":
    main()
