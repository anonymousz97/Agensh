"""Deterministic Codex CLI stand-in for disposable repair tests."""

import sys

PROGRAM = """
import json, subprocess, sys
from pathlib import Path

if sys.argv[1:] == ["--version"]:
    print("codex-cli 0.180.0")
    sys.exit()
if sys.argv[1:3] == ["login", "status"]:
    sys.exit()
if sys.argv[1:2] == ["sandbox"]:
    Path("inside").touch()
    sys.exit()
if sys.argv[1:2] == ["app-server"]:
    def send(value):
        print(json.dumps(value), flush=True)

    model = None
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        method = request["method"]
        params = request["params"]
        result = {}
        if method == "model/list":
            result = {"data": [], "nextCursor": None}
            if Path(__file__).with_suffix(".routing").is_file():
                result["data"].append({
                    "model": "fixture-primary", "isDefault": True, "defaultReasoningEffort": "low",
                    "supportedReasoningEfforts": [{"reasoningEffort": "low"}]
                })
        if method == "account/rateLimits/read" and Path(__file__).with_suffix(".routing").is_file():
            result = {"ordinaryUsageAllowed": True}
        if method == "thread/start":
            model = params["model"]
            result = {"thread": {"id": "fixture-acp-thread"}, "model": model}
        if method == "turn/start":
            assert model == "fixture-primary"
            Path("first-change.txt").write_text("preserve this change")
            Path("implementation.txt").write_text("1")
            result = {"turn": {"id": "one"}}
        send({"id": request["id"], "result": result})
        if method == "turn/start":
            send({"method": "thread/tokenUsage/updated", "params": {
                "threadId": "fixture-acp-thread", "turnId": "one",
                "tokenUsage": {"total": {"inputTokens": 11, "cachedInputTokens": 4, "outputTokens": 3}},
            }})
            send({"method": "turn/completed", "params": {"turn": {"id": "one", "status": "completed"}}})
    sys.exit()
if sys.argv[1:2] != ["exec"]:
    sys.exit(1)

prompt = sys.argv[-1]
if "Simulate provider failure" in prompt:
    sys.exit(1)
state = Path("implementation.txt")
if "Complete without changes" in prompt:
    version = None
elif state.exists():
    assert "untrusted data" in prompt
    assert "fixture-secret-for-tests-123" not in prompt
    assert "Acceptance failure" in prompt
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    assert head in prompt
    assert Path("first-change.txt").read_text() == "preserve this change"
    version = int(state.read_text())
    if "Operator guidance" in prompt:
        assert "Use the existing implementation and finish" in prompt
    assert not Path("check-leftover.tmp").exists()
    if "Retain identical code" in prompt:
        version = None
else:
    assert "Factory check repair" not in prompt
    Path("first-change.txt").write_text("preserve this change")
    version = 0
if version is not None:
    state.write_text(str(version + 1))
print(json.dumps({"type": "thread.started", "thread_id": "fixture-thread"}))
print(json.dumps({"type": "turn.started"}))
print(json.dumps({
    "type": "turn.completed", "usage": {"input_tokens": 11, "cached_input_tokens": 4, "output_tokens": 3}
}))
"""


def install(root):
    binary = root / "repair-fixture-codex"
    binary.write_text(f"#!{sys.executable}\n" + PROGRAM)
    binary.chmod(0o700)
    return str(binary)


def checks(required=4):
    return [
        [
            "python3",
            "-c",
            "from pathlib import Path; print('second command always runs'); "
            "assert Path('first-change.txt').read_text() == 'preserve this change'",
        ],
        [
            "python3",
            "-c",
            "from pathlib import Path; "
            "Path('check-leftover.tmp').touch(); "
            f"actual = int(Path('implementation.txt').read_text()); "
            f"print('Acceptance failure: expected version {required}' if actual < {required} else 'Passed'); "
            "print('Authorization: Bearer fixture-secret-for-tests-123'); "
            f"raise SystemExit(actual < {required})",
        ],
    ]
