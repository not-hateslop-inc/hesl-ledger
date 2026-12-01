"""TDD gate hook for Claude Code.

pre  (PreToolUse, Write|Edit): 구현 파일(.py)을 고치기 전에
     1) tests/test_<name>.py 가 있어야 하고
     2) 그 테스트가 구현 전에 실패(red)하는 것을 확인해야 한다.
        테스트 파일 내용(해시)별로 red를 한 번 확인하면 기록해 두고, 같은 테스트 버전에서는 구현을 계속 고칠 수 있다.
        테스트가 이미 통과하면 거부한다 → 실패하는 테스트를 먼저 추가해야 한다.
post (PostToolUse, Write|Edit): 테스트 파일을 쓴 뒤 happy path 위주인지, 에러 케이스가 4개 이하인지 확인한다.

규칙
- 구현 파일: tests/ 밖의 .py (단, __init__.py, conftest.py, app.py, pages/, .claude/ 제외)
- 에러 케이스 테스트: 함수 이름이 test_error_ 로 시작
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

MAX_ERROR_TESTS = 4
EXEMPT_NAMES = {"__init__.py", "conftest.py", "app.py"}
EXEMPT_DIRS = {"tests", "pages", ".claude", ".venv", "venv", "scripts"}
STATE_FILE = Path(__file__).with_name(".tdd_state.json")  # {stem: red를 확인한 테스트 파일 해시}
PYTEST_TIMEOUT = 50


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


def deny(reason: str) -> None:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=False))


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run_tests(test_file: Path, root: Path) -> tuple[int, str]:
    env = {**os.environ, "PYTHONUTF8": "1"}
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "--no-header", str(test_file)],
                           cwd=root, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=PYTEST_TIMEOUT)
    except subprocess.TimeoutExpired:
        return -1, f"pytest가 {PYTEST_TIMEOUT}초 안에 끝나지 않았습니다."
    return r.returncode, (r.stdout + r.stderr).strip()


def pre(data: dict, root: Path) -> None:
    rel = rel_path(data.get("tool_input", {}).get("file_path", ""), root)
    if rel is None or not is_implementation(rel):
        return
    test_file = root / "tests" / f"test_{rel.stem}.py"
    if not test_file.exists():
        deny(
            f"[TDD gate] 구현 파일 {rel.as_posix()} 를 수정하기 전에 테스트를 먼저 작성하세요: "
            f"tests/test_{rel.stem}.py\n"
            f"- happy path 위주로 작성\n"
            f"- 에러 케이스는 test_error_ 접두사, 파일당 최대 {MAX_ERROR_TESTS}개"
        )
        return

    digest = hashlib.sha256(test_file.read_bytes()).hexdigest()
    state = load_state()
    if state.get(rel.stem) == digest:
        return  # 이 테스트 버전은 이미 red를 확인함 → 구현 진행

    code, out = run_tests(test_file, root)
    tail = "\n".join(out.splitlines()[-15:])
    if code in (1, 2):  # 1: 테스트 실패, 2: 수집 오류(아직 없는 모듈 import 등) → red 확인
        state[rel.stem] = digest
        STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
        return
    if code == 0:
        deny(
            f"[TDD gate] tests/test_{rel.stem}.py 가 구현 전에 이미 모두 통과합니다 (red 아님).\n"
            f"이번 변경을 요구하는, 지금은 실패하는 테스트를 먼저 추가한 뒤 구현하세요.\n{tail}"
        )
    elif code == 5:
        deny(f"[TDD gate] tests/test_{rel.stem}.py 에 실행되는 테스트가 없습니다. 테스트를 먼저 작성하세요.")
    else:
        deny(f"[TDD gate] 테스트 실행에 실패했습니다 (exit {code}). 테스트 환경을 확인하세요.\n{tail}")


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
