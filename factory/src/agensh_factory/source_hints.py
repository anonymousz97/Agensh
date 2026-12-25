"""Small, optional navigation hints from explicit task paths at the assignment SHA."""

import re
import subprocess
from pathlib import PurePosixPath

from .gitops import git, git_environment

SOURCE = re.compile(
    r"(?<![\w./:@-])(?:\./)?(?P<path>(?:[A-Za-z0-9_][\w.-]*/)*[A-Za-z0-9_][\w.-]*"
    r"\.(?:py|[jt]sx?|rs|go))(?![\w/-]|\.[\w.-])",
    re.ASCII,
)
DECLARATION = re.compile(
    r"^\s*(?:(?:export|default|async|pub)\s+)*(?:def|class|function|const|func|fn|struct|interface|type)\s+"
    r"([A-Za-z_]\w*)\b",
    re.ASCII,
)


def locations(repo, oid, words):
    # Read bounded regular Git blobs, never dereference a checkout path or symlink.
    content = subprocess.check_output(
        ["git", "-C", str(repo), "cat-file", "blob", oid],
        env=git_environment(),
        stderr=subprocess.DEVNULL,
        timeout=5,
    )
    found = []
    for n, line in enumerate(content.decode().splitlines(), 1):
        match = DECLARATION.match(line)
        if match and match[1] in words and len(match[1]) <= 64:
            found.append(f"{match[1]}:{n}")
            if len(found) == 5:
                break
    return found


def hints(repo, base, task):
    text = "\n".join([task.title, task.description, task.criteria])
    paths = list(dict.fromkeys(m["path"] for m in SOURCE.finditer(text) if len(m["path"]) <= 160))[:6]
    if not paths or not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", base):
        return [], []
    # A bare filename in a task with explicit relative paths often describes an
    # exclusion or an import, not the same-named file at the repository root.
    explicit_paths = any("/" in name for name in paths)
    words = set(re.findall(r"[A-Za-z_]\w*", SOURCE.sub(" ", text), re.ASCII))
    docs = {str(parent / "AGENTS.md") for name in paths for parent in PurePosixPath(name).parents}
    files, rules = [], []
    try:
        tree = git(repo, "ls-tree", "-lz", base, "--", *paths, *sorted(docs), timeout=5)
        for item in tree.split("\0"):
            if not item:
                continue
            info, name = item.split("\t", 1)
            mode, kind, oid, size = info.split()
            if mode not in ("100644", "100755") or kind != "blob":
                continue
            if name in docs:
                rules.append(name)
            elif name in paths and int(size) <= 160 * 1024:
                anchors = locations(repo, oid, words)
                if anchors or "/" in name or not explicit_paths:
                    files.append(name + (" · " + ", ".join(anchors) if anchors else ""))
    except (OSError, ValueError, subprocess.SubprocessError):
        # Optional hints must never block a job or add a diagnostic from the host to the prompt.
        return [], []
    return files, rules
