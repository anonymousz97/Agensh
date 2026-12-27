"""Advisory signals from trusted acceptance argv, without executing commands."""

import re

_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*")
_SENSITIVE_PATH = re.compile(
    r"secret|credential|password|passwd|token|(?:api|private|signing)[_-]?key|"
    r"(?:^|/)(?:id_rsa|id_ed25519|id_ecdsa|id_dsa|key|kubeconfig)(?:[./]|$)|"
    r"\.(?:env|pem|key|p12|pfx|jks)(?:[./]|$)",
    re.IGNORECASE,
)
_SHA = re.compile(r"[0-9a-fA-F]{7,64}")
_PYTHON = re.compile(r"python(?:3(?:\.\d+)?)?")
_PYTEST_ESSENTIAL_PLUGINS = {"mark", "main", "runner", "fixtures", "helpconfig"}
_TSC_SOURCE_SUFFIXES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
_UNKNOWN = ("unknown", [])
_NPM_SCRIPTS = {
    "test": "test",
    "test:e2e": "test",
    "test:unit": "test",
    "test:integration": "test",
    "test:ci": "test",
    "build": "build",
    "typecheck": "build",
    "lint": "lint",
}


def _parse(args, switches="", values="", *, leading=False):
    """Read known option arities and separate positionals from option values."""
    switches, values = set(switches.split()), set(values.split())
    options, operands = [], []
    remaining = iter(enumerate(args))
    for index, arg in remaining:
        if arg == "--":
            return options, [*operands, *args[index + 1 :]]
        if not arg.startswith("-") or arg == "-":
            if leading:
                return options, args[index:]
            operands.append(arg)
            continue
        flag, equals, value = arg.partition("=")
        if flag in switches and not equals:
            options.append((flag, ""))
            continue
        if flag in values and not equals:
            _, value = next(remaining, (None, ""))
        elif flag not in values:
            # Short options with attached values, such as pytest -rs or -kfoo.
            if not arg.startswith("--") and arg[:2] in values:
                flag, value = arg[:2], arg[2:]
            else:
                return None
        if not value or value.startswith("-"):
            return None
        options.append((flag, value))
    return options, operands


def _join(base, target):
    if base is None or target.startswith("/"):
        return None
    parts = [part for part in target.split("/") if part not in ("", ".")]
    path = "/".join(parts)
    if not path:
        return base
    if not _PATH.fullmatch(path) or _SENSITIVE_PATH.search(path):
        return None
    return f"{base}/{path}" if base else path


def _scopes(base, targets=()):
    return [path for target in targets or (".",) if (path := _join(base, target))]


def _explicit_path(base, target):
    path = _join(base, target) if target else None
    return "." if path == "" else path


def _target_paths(base, targets, *, explicit):
    return [_explicit_path(base, target) for target in targets] if explicit else _scopes(base, targets)


def _looks_like_path(operand, *, explicit):
    return (
        "/" in operand
        or operand in {".", "src", "test", "tests", "checks", "spec", "specs", "lib", "libs", "app"}
        or operand.endswith((".py", ".pyi", ".ts", ".tsx", ".js", ".jsx"))
        or (explicit and (operand == ".." or any(char in operand for char in "\\*?[]")))
    )


def _npm(args, base, *, explicit):
    # Forwarded script arguments can change whether the script runs any tests.
    if "--" in args:
        return _UNKNOWN
    parsed = _parse(args, "--silent -s --no-audit --no-fund --ignore-scripts", "--prefix")
    if parsed is None:
        return _UNKNOWN
    flags, operands = parsed
    options = dict(flags)
    if operands in (["ci"], ["install"]):
        return "setup", []
    if operands == ["test"]:
        kind = "test"
    elif len(operands) == 2 and operands[0] in {"run", "run-script"}:
        kind = _NPM_SCRIPTS.get(operands[1], "unknown")
    else:
        return _UNKNOWN
    if kind == "unknown" or "--ignore-scripts" in options:
        return _UNKNOWN
    if explicit:
        targets = [options["--prefix"]] if "--prefix" in options else []
        return kind, _target_paths(base, targets, explicit=True)
    return kind, _scopes(_join(base, options.get("--prefix", ".")))


def _tool(exe, args, base, *, explicit):
    if exe == "npm":
        return _npm(args, base, explicit=explicit)
    if exe == "go" and args[:1] == ["test"]:
        parsed = _parse(args[1:], "-v -race -short -failfast", "-count -run -timeout")
        if parsed is not None:
            targets = parsed[1]
            if all(path.startswith("./") or path == "." for path in targets):
                if explicit:
                    return "test", [None if "..." in path else _explicit_path(base, path) for path in targets]
                return "test", _scopes(base, [path.removesuffix("/...") for path in targets])
        return _UNKNOWN
    if exe == "cargo" and args[:1] == ["test"]:
        parsed = _parse(args[1:], "--workspace --all --all-targets --all-features --locked -q --quiet")
        if parsed is not None and not parsed[1]:
            return "test", _target_paths(base, [], explicit=explicit)
        return _UNKNOWN
    if exe == "git" and args[:1] == ["diff"]:
        diff_args = args[1:]
        parsed = _parse(diff_args, "--quiet --exit-code --check --no-index --cached --staged")
        if parsed is None:
            return _UNKNOWN
        flags, operands = parsed
        options = dict(flags)
        if (
            options
            and options.keys() <= {"--quiet", "--exit-code"}
            and ("--" not in diff_args or diff_args.index("--") == len(diff_args) - 1)
            and (
                len(operands) == 2
                and "HEAD" in operands
                and any(map(_SHA.fullmatch, operands))
                or len(operands) == 1
                and re.fullmatch(r"[0-9a-fA-F]{7,64}\.{2,3}HEAD", operands[0])
            )
        ):
            return "frozen", []
        if explicit and "--" in diff_args:
            return "diff", _target_paths(base, diff_args[diff_args.index("--") + 1 :], explicit=True)
        return "diff", []

    discover = exe == "unittest" and args[:1] == ["discover"]
    if exe == "pytest":
        kind = "test"
        parsed = _parse(
            args,
            "-q -qq --quiet -v -vv --verbose -s -x --exitfirst --strict-markers --strict-config "
            "--disable-warnings --showlocals -l --no-header --no-summary --ff --lf",
            "-c -k -m -o --override-ini -r --tb --maxfail --rootdir --confcutdir --ignore "
            "--ignore-glob --deselect --junitxml --basetemp -p --capture",
        )
    elif exe == "unittest":
        kind = "test"
        parsed = _parse(
            args[1:] if discover else args,
            "-v --verbose -q --quiet -f --failfast -c --catch -b --buffer",
            "-s --start-directory -p --pattern -t --top-level-directory -k" if discover else "-k",
        )
    elif exe == "compileall":
        kind = "syntax"
        parsed = _parse(args, "-q -qq -f -l -b", "-j -r -x -i -d -s -p --invalidation-mode")
    elif exe == "tsc":
        kind = "build"
        parsed = _parse(
            args,
            "--noEmit --strict --skipLibCheck --incremental --build -b --force",
            "-p --project --target --module --moduleResolution --outDir --rootDir --pretty",
        )
    elif exe == "ruff" and args[:1] in (["check"], ["format"]):
        kind = "lint"
        parsed = _parse(
            args[1:],
            "-q --quiet --no-cache --isolated --check --diff --fix --no-fix",
            "--config --select --ignore --extend-select --extend-ignore --exclude --output-format",
        )
    else:
        return _UNKNOWN
    if parsed is None:
        return _UNKNOWN

    flags, operands = parsed
    options = dict(flags)
    if exe == "pytest":
        for flag, value in flags:
            if flag == "-p" and value.startswith("no:") and value[3:] in _PYTEST_ESSENTIAL_PLUGINS:
                return _UNKNOWN
            key, _, override = value.partition("=")
            if flag in {"-o", "--override-ini"} and key.strip() == "addopts" and override.strip():
                return _UNKNOWN
    if exe == "ruff" and args[0] == "format" and not options.keys() & {"--check", "--diff"}:
        return _UNKNOWN
    if discover:
        start_options = [value for flag, value in flags if flag in {"-s", "--start-directory"}]
        if explicit and len(start_options) + bool(operands) > 1:
            return kind, [None]
        start = start_options[-1] if start_options else (operands[0] if operands else None)
        # Discovery also accepts importable packages as start directories.
        if explicit and start is not None and start != "." and "/" not in start:
            return kind, [None]
        targets = [start] if start is not None else []
    elif explicit and exe == "unittest":
        # A bare .py name can also be resolved as a dotted import name.
        return kind, [
            _explicit_path(base, operand) if "/" in operand and operand.lower().endswith(".py") else None
            for operand in operands
            if operand.lower().endswith(".py") or _looks_like_path(operand, explicit=True)
        ]
    elif exe == "tsc" and (
        project := next((value for flag, value in reversed(flags) if flag in {"--project", "-p"}), None)
    ):
        targets = [project]
    elif explicit and exe == "tsc":
        if not options.keys() & {"--build", "-b"}:
            # TypeScript can append a source extension when resolving an input.
            return kind, [
                _explicit_path(base, operand) if operand.endswith(_TSC_SOURCE_SUFFIXES) else None
                for operand in operands
            ]
        targets = operands
    elif explicit and exe == "ruff":
        targets = [operand for operand in operands if operand != "-"]
    elif exe in {"ruff", "compileall"} or (explicit and exe == "pytest"):
        targets = operands
    else:
        if exe == "pytest":
            operands = [operand.split("::", 1)[0] for operand in operands]
        targets = [operand for operand in operands if _looks_like_path(operand, explicit=explicit)]
        if operands and not targets:
            return kind, []
    return kind, _target_paths(base, targets, explicit=explicit)


def _unwrap(argv):
    """Separate recognized wrappers and directory options from the underlying command."""
    if not isinstance(argv, list) or any(not isinstance(arg, str) or "\x00" in arg for arg in argv):
        return None
    base = ""
    while argv:
        executable, *args = argv
        exe = executable.rsplit("/", 1)[-1]
        if exe == "env":
            parsed = _parse(args, "", "-u --unset", leading=True)
            if parsed is None:
                return None
            _, argv = parsed
        elif exe == "uv" and args[:1] == ["run"]:
            parsed = _parse(
                args[1:],
                "--locked --frozen --no-sync --no-project --no-dev --isolated --offline --all-extras",
                "--project --directory --python -p --with --with-editable --with-requirements --extra --group",
                leading=True,
            )
            if parsed is None:
                return None
            flags, argv = parsed
            base = _join(base, dict(flags).get("--directory", "."))
        elif _PYTHON.fullmatch(exe):
            while args and args[0] in {"-B", "-I", "-E", "-s", "-S", "-u", "-O", "-OO", "-q"}:
                args = args[1:]
            if args[:1] != ["-m"] or len(args) < 2 or args[1] not in {"pytest", "unittest", "compileall"}:
                return None
            return args[1], args[2:], base
        elif exe not in {"unittest", "compileall"}:
            return exe, args, base
        else:
            return None
    return None


def _inspect(argv, *, explicit):
    command = _unwrap(argv)
    return _tool(*command, explicit=explicit) if command else _UNKNOWN


def _classify(argv):
    return _inspect(argv, explicit=False)


def explicit_paths(argv):
    """Return unique normalized Git candidates and the count of rejected path operands."""
    _, paths = _inspect(argv, explicit=True)
    return list(dict.fromkeys(path for path in paths if path is not None)), paths.count(None)


def _summary(kinds):
    seen = set(kinds)
    warnings = []
    if not kinds:
        warnings.append("missing_checks")
    if "syntax" in seen and seen <= {"syntax", "diff", "setup"}:
        warnings.append("syntax_only")
    if "test" not in seen:
        warnings.append("no_tests")
    if "frozen" in seen:
        warnings.append("frozen_tree")
    if "unknown" in seen:
        warnings.append("unknown_checks")
    return {"kinds": kinds, "warnings": warnings}


_EXPLICIT = re.compile(
    r"(?<![\w./:@-])(?:\./)?([A-Za-z0-9_][\w.-]*(?:/[A-Za-z0-9_][\w.-]*)+)"
    r"(?![\w/-])",
    re.ASCII,
)
_SOURCE_FILE = re.compile(
    r"(?<![\w./:@-])[\w-]+\.(?:py|[jt]sx?|rs|go|rb|java|kt|swift|c|cpp|cs|php|vue|svelte)(?![\w.-])",
    re.ASCII,
)


def mentioned(*texts):
    """Only count explicit relative targets. Never resolve or return input paths over HTTP."""
    paths = set()
    for text in texts:
        for match in _EXPLICIT.finditer(text):
            value = match[1].rstrip(".")
            if len(value) <= 240 and len(value) > 3 and _join("", value):
                paths.add(value)
        paths.update(m[0] for m in _SOURCE_FILE.finditer(text) if len(m[0]) <= 240)
    return paths


def _module(target):
    parts = target.split("/")
    for i, part in enumerate(parts):
        if part in {"tests", "test", "specs", "spec", "checks", "src", "__tests__"}:
            return "/".join(parts[:i])
    if "." in parts[-1]:
        parts.pop()
    return "/".join(parts)


def _pytest_selection(commands):
    """Compare filenames only when every recognized pytest invocation lists concrete paths."""
    selected = set()
    for command in commands:
        if not command or command[0] != "pytest":
            continue
        kind, paths = _tool(*command, explicit=True)
        if kind != "test" or not paths or None in paths or "." in paths:
            return set()
        selected.update(paths)
    return selected


def _outside_pytest(path, selected):
    if len(path) > 4096:
        return False
    name = path.rsplit("/", 1)[-1]
    if not (name.endswith("_test.py") or (name.startswith("test_") and name.endswith(".py"))):
        return False
    # Check parent directories as whole components. Never use a raw string prefix.
    while path:
        if path in selected:
            return False
        path = path.rpartition("/")[0]
    return True


class Suite:
    """A conservative path comparison. This never claims actual code coverage."""

    def __init__(self, checks):
        commands = [_unwrap(argv) for argv in checks]
        details = [_tool(*command, explicit=False) if command else _UNKNOWN for command in commands]
        self.pytest_selection = _pytest_selection(commands)
        self.kinds = [kind for kind, _ in details]
        relevant = {"test"} if "test" in self.kinds else {"syntax", "build", "lint"}
        groups = [paths for kind, paths in details if kind in relevant]
        self.modules = {_module(path) for paths in groups for path in paths}
        self.uncertain = bool(groups) and (not all(groups) or "" in self.modules)
        self.modules.discard("")

    def assess(self, paths=()):
        result = _summary(self.kinds)
        targets = set(paths)
        outside = None
        if targets and (self.modules or self.uncertain):
            unmatched = sum(
                not any(name == root or name.startswith(root + "/") for root in self.modules)
                for name in targets
            )
            if self.uncertain and unmatched:
                result["warnings"].append("scope_unknown")
            else:
                outside = unmatched
                if outside:
                    result["warnings"].append(
                        "scope_mismatch" if outside == len(targets) else "scope_partial"
                    )
        if self.pytest_selection and any(_outside_pytest(path, self.pytest_selection) for path in targets):
            result["warnings"].append("pytest_selection_gap")
        return {
            **result,
            "targets": len(targets),
            "outside": outside,
            "modules": len(self.modules),
        }


def analyze(checks):
    return _summary([_classify(argv)[0] for argv in checks])


def assess(checks, paths=()):
    return Suite(checks).assess(paths)
