import pytest

from agensh_factory.check_quality import _classify, analyze


@pytest.mark.parametrize(
    ("argv", "kind", "paths"),
    [
        (["npm", "ci", "--no-audit"], "setup", []),
        (["npm", "--prefix", "services/dashboard", "run", "test"], "test", ["services/dashboard"]),
        (["npm", "--prefix", "services/dashboard", "run", "lint"], "lint", ["services/dashboard"]),
        (["npm", "--prefix", "services/dashboard", "run", "build"], "build", ["services/dashboard"]),
        (["npm", "run", "test:e2e", "--prefix", "factory/web"], "test", ["factory/web"]),
        (["tsc"], "build", []),
        (["tsc", "--noEmit", "-p", "factory/web/tsconfig.json"], "build", ["factory/web/tsconfig.json"]),
        (["ruff", "check", "--config", "pyproject.toml", "factory/src"], "lint", ["factory/src"]),
        (["ruff", "check", "factory"], "lint", ["factory"]),
        (["ruff", "format", "--check", "src"], "lint", ["src"]),
        (["ruff", "format", "--diff", "factory"], "lint", ["factory"]),
        (
            ["uv", "run", "--directory", "services", "ruff", "format", "--check", "dashboard"],
            "lint",
            ["services/dashboard"],
        ),
        (["python3", "-m", "compileall", "-q", "libs/contracts/src"], "syntax", ["libs/contracts/src"]),
        (["python", "-m", "compileall", "schemas"], "syntax", ["schemas"]),
        (
            ["python", "-B", "-m", "unittest", "discover", "-s", "manuals_audit/checks"],
            "test",
            ["manuals_audit/checks"],
        ),
        (["/opt/venv/bin/python3.13", "-m", "pytest"], "test", []),
        (["pytest"], "test", []),
        (["pytest", "-p", "no:cacheprovider", "tests"], "test", ["tests"]),
        (["pytest", "tests/test_api.py::test_one[case]"], "test", ["tests/test_api.py"]),
        (
            ["uv", "run", "--project", "factory", "pytest", "-c", "factory/pyproject.toml", "factory/tests"],
            "test",
            ["factory/tests"],
        ),
        (
            [
                "uv",
                "run",
                "--directory",
                "libs/contracts",
                "--locked",
                "--extra",
                "dev",
                "python",
                "-m",
                "pytest",
                "-q",
                "tests",
            ],
            "test",
            ["libs/contracts/tests"],
        ),
        (
            ["uv", "run", "--directory=apps", "npm", "run", "test:e2e", "--prefix=dashboard"],
            "test",
            ["apps/dashboard"],
        ),
        (
            [
                "env",
                "-u",
                "VIRTUAL_ENV",
                "uv",
                "run",
                "--no-project",
                "--python",
                "3.13",
                "--with-editable",
                ".",
                "--with",
                "pytest>=8.2",
                "python",
                "-m",
                "pytest",
                "-q",
                "-o",
                "addopts=",
                "--tb=short",
                "-rs",
                "tests",
            ],
            "test",
            ["tests"],
        ),
    ],
)
def test_recognizes_check_and_its_scope(argv, kind, paths):
    assert _classify(argv) == (kind, paths)
    result = analyze([argv])
    assert result["kinds"] == [kind]
    assert result["paths"] == []


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["pytest --quiet"],
        ["echo", "pytest"],
        ["cat", "tests/test_example.py"],
        ["sh", "-c", "pytest"],
        ["python", "-c", "import pytest"],
        ["python", "-m"],
        ["python", "-m", "unittest", "--help"],
        ["pytest", "--version", "tests"],
        ["pytest", "--collect-only", "tests"],
        ["pytest", "--co", "tests"],
        ["pytest", "--fixtures", "tests"],
        ["pytest", "-p", "no:runner", "tests"],
        ["python", "-m", "pytest", "-pno:runner", "-p", "no:cacheprovider", "tests"],
        ["pytest", "-p=no:fixtures", "tests"],
        ["pytest", "-o", "addopts=--collect-only", "-o", "cache_dir=tmp", "tests"],
        ["pytest", "--override-ini=addopts=--version"],
        ["uv", "run", "--directory"],
        ["uv", "run", "--mystery", "pytest"],
        ["env", "-u"],
        ["npm", "run", "test:report"],
        ["npm", "run", "test", "--", "--collect-only"],
        ["npm", "--prefix", "apps", "run"],
        ["ruff", "format", "src"],
        ["ruff", "format", "--", "--check"],
        ["ruff", "format", "--", "--diff"],
        ["git", "diff", "--unknown-option"],
        ["git", "diff", "--quiet", "3da12fa", "HEAD", "--unknown-option"],
    ],
)
def test_unknown_argv_does_not_count_as_a_test(argv):
    assert analyze([argv]) == {
        "kinds": ["unknown"],
        "paths": [],
        "warnings": ["no_tests", "unknown_checks"],
    }


@pytest.mark.parametrize(
    ("operands", "kind"),
    [
        (["--exit-code", "3da12fa", "HEAD"], "frozen"),
        (["--quiet", "3da12fa" * 5 + "12345", "HEAD", "--"], "frozen"),
        (["HEAD", "3da12fa", "--quiet"], "frozen"),
        (["--check", "--exit-code", "3da12fa", "HEAD"], "diff"),
        (["--exit-code", "HEAD"], "diff"),
        (["--quiet", "3da12fa"], "diff"),
        (["--quiet", "main", "HEAD"], "diff"),
        (["--quiet", "3da12fa", "HEAD", "--", "src"], "diff"),
        (["--quiet", "--no-index", "3da12fa", "HEAD"], "diff"),
        (["3da12fa", "HEAD"], "diff"),
    ],
)
def test_frozen_tree_requires_a_pinned_whole_tree_comparison(operands, kind):
    result = analyze([["git", "diff", *operands]])
    assert result["kinds"] == [kind]
    assert ("frozen_tree" in result["warnings"]) == (kind == "frozen")
    assert result["paths"] == []


def test_scopes_use_path_operands_and_analyze_does_not_expose_them(capsys):
    checks = [
        [
            "pytest",
            "-k",
            "private/filter",
            "-o",
            "cache_dir=private/cache",
            "opaquevalue",
            "tests/../private",
            "/private/tests",
            "tests/.env",
            "tests/api_keys.json",
            "tests/passwords.txt",
            "tests/id_rsa",
            "https://example.com/tests",
            "tests/test_api.py::test_one[private-value]",
            "./tests/",
        ],
        ["ruff", "check", "tests", "tests/test_api.py"],
        ["unknown", "private/path"],
        ["npm", "ci", "--prefix", "setup/workspace"],
        ["npm", "--prefix", "/outside", "run", "lint"],
        ["uv", "run", "--directory", "../outside", "pytest", "tests"],
    ]
    assert [_classify(argv)[1] for argv in checks] == [
        ["tests/test_api.py", "tests"],
        ["tests", "tests/test_api.py"],
        [],
        [],
        [],
        [],
    ]
    assert analyze(checks)["paths"] == []
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("path", ["ops/signing-key.json", "ops/SIGNING_KEY.json", "ops/signingkey.json"])
def test_ruff_scope_omits_signing_key_paths(path):
    argv = ["ruff", "check", path, "factory"]
    assert _classify(argv) == ("lint", ["factory"])
    assert analyze([argv]) == {
        "kinds": ["lint"],
        "paths": [],
        "warnings": ["no_tests"],
    }


def test_ruff_scope_omits_credential_file_names():
    argv = ["ruff", "check", "config/kubeconfig", "config/server.jks", "factory"]
    assert _classify(argv) == ("lint", ["factory"])
    assert analyze([argv]) == {"kinds": ["lint"], "paths": [], "warnings": ["no_tests"]}


def test_warnings_are_aggregated_without_duplicates():
    assert analyze([]) == {"kinds": [], "paths": [], "warnings": ["missing_checks", "no_tests"]}
    checks = [["python", "-m", "compileall"], ["git", "diff", "--check"], ["npm", "ci"]]
    assert analyze(checks)["warnings"] == ["syntax_only", "no_tests"]
    assert analyze([["git", "diff", "--check"], ["npm", "ci"]])["warnings"] == ["no_tests"]
    assert analyze([*checks, ["pytest"]])["warnings"] == []
    assert analyze([*checks, ["cat"], ["echo"]])["warnings"] == ["no_tests", "unknown_checks"]
    frozen = ["git", "diff", "--quiet", "3da12fa", "HEAD"]
    assert analyze([frozen, frozen, ["pytest"]])["warnings"] == ["frozen_tree"]
