import pytest

from agensh_factory.check_quality import _classify, analyze, explicit_paths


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
        (["python", "-m", "pytest", "factory"], "test", []),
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
    assert "paths" not in result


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
        "warnings": ["no_tests", "unknown_checks"],
    }
    assert explicit_paths(argv) == ([], 0)


@pytest.mark.parametrize(
    ("argv", "paths"),
    [
        (["pytest", "./tests//removed.py", "tests/removed.py"], ["tests/removed.py"]),
        (["python", "-m", "pytest", "tests/"], ["tests"]),
        (["python", "-m", "pytest", "factory"], ["factory"]),
        (["pytest", "-k", "suite", "-m", "slow", "--", "smoke"], ["smoke"]),
        (
            ["uv", "run", "--directory", "libs/core", "python", "-m", "pytest", "-q", "tests"],
            ["libs/core/tests"],
        ),
        (["npm", "--prefix", "dashboard", "run", "test"], ["dashboard"]),
        (
            ["uv", "run", "--directory=apps", "uv", "run", "--directory=web", "npm", "test", "--prefix=ui"],
            ["apps/web/ui"],
        ),
        (["pytest", "-ktest/filter.py", "-m", "tags/slow", "--rootdir=work/tests", "--", "tests"], ["tests"]),
        (["python", "-m", "unittest", "discover", "-s", "./suite", "-p", "test_*.py"], ["suite"]),
        (["python", "-m", "unittest", "discover", "./suite", "test_*.py", "."], ["suite"]),
        (["python", "-m", "unittest", "tests/test_example.py"], ["tests/test_example.py"]),
        (["tsc", "--project=web/tsconfig.json"], ["web/tsconfig.json"]),
        (["tsc", "--noEmit", "component.mts"], ["component.mts"]),
        (["tsc", "--noEmit", "component.cts"], ["component.cts"]),
        (["tsc", "--build", "frontend", "./backend"], ["frontend", "backend"]),
        (["uv", "run", "--directory=apps", "tsc", "-b", "frontend", "frontend/"], ["apps/frontend"]),
        (["ruff", "check", "--config", "pyproject.toml", "factory"], ["factory"]),
        (["git", "diff", "HEAD", "--", "src"], ["src"]),
        (["pytest", "."], ["."]),
    ],
)
def test_explicit_paths_use_only_recognized_arguments(argv, paths):
    assert explicit_paths(argv) == (paths, 0)


@pytest.mark.parametrize(
    "argv",
    [
        ["pytest", "-k", "tests/selection.py"],
        ["uv", "run", "--directory", "libs/core", "pytest"],
        ["uv", "run", "--directory", "libs/core", "npm", "test"],
        ["uv", "run", "--project", "libs/core", "pytest"],
        ["npm", "ci", "--prefix", "dashboard"],
        ["python", "-m", "unittest", "discover"],
        ["python", "-m", "unittest", "-k", "tests/selection.py", "package.test_module.TestCase"],
        ["git", "diff", "refs/heads/main"],
        ["ruff", "check", "-"],
        ["ruff", "format", "--check", "-"],
    ],
)
def test_explicit_paths_exclude_defaults_and_non_targets(argv):
    assert explicit_paths(argv) == ([], 0)


@pytest.mark.parametrize(
    "args",
    [
        ["discover", "-s", "collections"],
        ["discover", "example.tests"],
        ["discover", "-s", "./first", "./second"],
        ["discover", "-s", "./first", "--start-directory=./second"],
        ["factory_verification_pkg.py"],
        ["tests"],
    ],
)
def test_explicit_paths_leave_ambiguous_unittest_names_unverified(args):
    assert explicit_paths(["python", "-m", "unittest", *args]) == ([], 1)


def test_explicit_paths_preserve_other_unittest_file_operands():
    argv = ["python", "-m", "unittest", "factory_verification_pkg.py", "./test_example.py"]
    assert explicit_paths(argv) == (["test_example.py"], 1)


def test_explicit_paths_reject_unsafe_tsc_build_targets():
    assert explicit_paths(["tsc", "-b", "../frontend", "frontend*", "./backend"]) == (["backend"], 2)


@pytest.mark.parametrize("target", ["./factory/web/src/main", "main"])
def test_explicit_paths_leave_extensionless_tsc_sources_unverified(target):
    assert explicit_paths(["tsc", "--noEmit", target]) == ([], 1)


def test_explicit_paths_count_unverified_operands():
    argv = [
        "pytest",
        "test_api.py::test_one[case]",
        "tests/*.py",
        "test*",
        "https://example.com/tests",
        "/outside/tests",
        r"C:\outside\tests",
        "..",
        "tests/../other",
        "tests/../other",
        "config/signing-key.json",
        "tests/.env",
        "tests/ok.py",
    ]
    assert explicit_paths(argv) == (["tests/ok.py"], 11)


@pytest.mark.parametrize("target", [".env", "factory::TestSuite", "token"])
def test_explicit_paths_count_rejected_bare_pytest_targets(target):
    assert explicit_paths(["pytest", target, "tests"]) == (["tests"], 1)


def test_explicit_paths_do_not_replace_go_package_patterns_with_directories():
    assert _classify(["go", "test", "./pkg/...", "./other"]) == ("test", ["pkg", "other"])
    assert explicit_paths(["go", "test", "./pkg/...", "./pkg...", "./other"]) == (["other"], 2)


@pytest.mark.parametrize("directory", ["../outside", "/outside", "safe/../outside", "private-key", "apps/*"])
def test_explicit_paths_reject_unsafe_working_directories(directory):
    assert explicit_paths(["uv", "run", f"--directory={directory}", "pytest", "tests"]) == ([], 1)
    assert explicit_paths(["npm", f"--prefix={directory}", "test"]) == ([], 1)
    assert explicit_paths(["uv", "run", f"--directory={directory}", "npm", "--prefix=web", "test"]) == ([], 1)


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
    assert "paths" not in result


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
    assert "paths" not in analyze(checks)
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("path", ["ops/signing-key.json", "ops/SIGNING_KEY.json", "ops/signingkey.json"])
def test_ruff_scope_omits_signing_key_paths(path):
    argv = ["ruff", "check", path, "factory"]
    assert _classify(argv) == ("lint", ["factory"])
    assert analyze([argv]) == {
        "kinds": ["lint"],
        "warnings": ["no_tests"],
    }


def test_ruff_scope_omits_credential_file_names():
    argv = ["ruff", "check", "config/kubeconfig", "config/server.jks", "factory"]
    assert _classify(argv) == ("lint", ["factory"])
    assert analyze([argv]) == {"kinds": ["lint"], "warnings": ["no_tests"]}


def test_warnings_are_aggregated_without_duplicates():
    assert analyze([]) == {"kinds": [], "warnings": ["missing_checks", "no_tests"]}
    checks = [["python", "-m", "compileall"], ["git", "diff", "--check"], ["npm", "ci"]]
    assert analyze(checks)["warnings"] == ["syntax_only", "no_tests"]
    assert analyze([["git", "diff", "--check"], ["npm", "ci"]])["warnings"] == ["no_tests"]
    assert analyze([*checks, ["pytest"]])["warnings"] == []
    assert analyze([*checks, ["cat"], ["echo"]])["warnings"] == ["no_tests", "unknown_checks"]
    frozen = ["git", "diff", "--quiet", "3da12fa", "HEAD"]
    assert analyze([frozen, frozen, ["pytest"]])["warnings"] == ["frozen_tree"]
