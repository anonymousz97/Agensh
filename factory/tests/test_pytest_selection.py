"""Keep the pytest target list separate from heuristic source module coverage."""

import json

import pytest

from agensh_factory.check_quality import Suite, assess, mentioned

COMMAND = [
    "uv",
    "run",
    "--no-sync",
    "--project",
    "factory",
    "pytest",
    "-c",
    "factory/pyproject.toml",
    "factory/tests/test_readiness.py",
    "factory/tests/test_check_quality.py",
    "-q",
    "--tb=short",
]
EXTRA = "factory/tests/test_check_path_tree.py"
WARNING = "pytest_selection_gap"


def test_explicit_test_list_can_miss_a_changed_test_in_the_same_module():
    checks = [COMMAND, ["ruff", "check", "factory/tests"], ["npm", "run", "typecheck"]]
    suite = Suite(checks)
    advice = suite.assess(["factory/src/tree.py", EXTRA, EXTRA])
    assert advice["outside"] == 0 and advice["warnings"] == [WARNING]
    assert "factory/" not in json.dumps(advice)
    assert WARNING in suite.assess(mentioned("Extend " + EXTRA))["warnings"]
    assert not suite.assess(["factory/tests/test_readiness.py", "factory/src/tree.py"])["warnings"]
    assert not suite.assess()["warnings"]


@pytest.mark.parametrize(
    ("argv", "gap"),
    [
        (["pytest", "factory/tests"], False),
        (["pytest", "factory/tests-other"], True),
        (["pytest", "factory/tests/test_check_path_tree.py"], False),
        (["uv", "run", "--directory", "factory", "python", "-m", "pytest", "tests"], False),
        (["env", "python3", "-I", "-m", "pytest", "-q", "factory/legacy"], True),
        (["uv", "run", "--directory", "factory", "pytest", "."], False),
        (["pytest"], False),
        (["pytest", "."], False),
        (["pytest", "tests/test_private_key.py"], False),
        (["pytest", "tests/*.py"], False),
        (["pytest", "../outside"], False),
    ],
)
def test_compare_normalized_concrete_pytest_targets_only(argv, gap):
    result = assess([COMMAND, argv], [EXTRA])
    assert (WARNING in result["warnings"]) is gap
    assert EXTRA not in json.dumps(result)


def test_pytest_gap_is_advisory_for_test_files_only():
    result = assess([COMMAND], ["factory/src/feature.py", "factory/tests/helper.py", "tests/test_ui.ts"])
    assert WARNING not in result["warnings"]
    assert WARNING in assess([COMMAND], ["factory/tests/api_test.py"])["warnings"]
    assert WARNING not in assess([["npm", "test"]], [EXTRA])["warnings"]
