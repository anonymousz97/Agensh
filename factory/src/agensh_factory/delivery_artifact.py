"""Build a bounded, deterministic patch archive from the pinned private mirror only."""

import hashlib
import io
import json
import re
import unicodedata
import zipfile
from collections import Counter

from .activity_changes import parse_listing, safe_path
from .domain import Rejected
from .evidence import filter_check_output
from .git_read import SHA, read
from .gitops import GitError

MAX_PATHS = 100
MAX_BLOB = 256 * 1024
MAX_TOTAL = 3 * 1024**2
MAX_PATCH = 5 * 1024**2
DIFF = ("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none")
STATUS = {"A": "added", "D": "deleted", "M": "modified"}
PRIVATE = re.compile(
    r"(?i)^(?:logs?|out|node_modules|[.]venv|[.]gitmodules|[.]gitconfig|git~[0-9]+|[.]factory"
    r"|(?:operator|auth|tokens?)[.]json(?:[.].*)?"
    r"|(?:.*[.])?(?:log|stdout|stderr|jsonl|ndjson)(?:[.].*)?"
    r"|.*[.](?:sqlite3?|db|har|keystore|der|ppk|kdbx|ovpn)"
    r"|(?:con|prn|aux|nul|com\d|lpt\d)(?:[.].*)?)$"
)
PRIVATE_VALUE = re.compile(
    r"""(?i)-----BEGIN PGP PRIVATE KEY BLOCK-----|(?:signing[-_ ]?key|password[-_ ]?hash)["']?\s*[:=]"""
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git_bytes(repo, *args, limit, stdin=b""):
    return read(
        repo,
        "--git-dir=.",
        "--literal-pathspecs",
        *args,
        limit=limit,
        timeout=2,
        stdin=stdin,
        env={"GIT_ALLOW_PROTOCOL": ""},
    )


def canonical(name, secrets=()):
    normalized = unicodedata.normalize("NFKC", name).casefold()
    if (
        not safe_path(name)
        or not safe_path(normalized)
        or len(name.encode()) > 512
        or filter_check_output(name) != name
        or PRIVATE_VALUE.search(name)
        or any(secret in name for secret in secrets)
        or any(c in normalized for c in '<>:"|?*')
        or any(part.endswith((".", " ")) or PRIVATE.fullmatch(part) for part in normalized.split("/"))
    ):
        return None
    return normalized


def unsafe_content(data, secrets=()):
    if data.startswith(
        (b"version https://git-lfs.github.com/spec/", b"version https://hawser.github.com/spec/")
    ):
        return "lfs"
    try:
        text = data.decode().replace("\r\n", "\n")
    except UnicodeError:
        return "binary"
    if not text.replace("\n", "").replace("\t", "").isprintable():
        return "binary"
    # Check both full blobs before allowing *any* hunk or file bytes into a response.
    if (
        PRIVATE_VALUE.search(text)
        or any(secret in text for secret in secrets)
        or filter_check_output(text) != text.removesuffix("\n")
    ):
        return "sensitive"
    return None


def batch(repo, ids, *, sizes=False):
    """Resolve exact blob IDs only. A bounded size pass precedes every content read."""
    if not ids:
        return {}
    names = sorted(ids)
    request = "".join(oid + "\n" for oid in names).encode()
    raw = git_bytes(
        repo,
        "cat-file",
        "--batch-check" if sizes else "--batch",
        limit=128 * len(names) + (0 if sizes else MAX_TOTAL),
        stdin=request,
    )
    stream = io.BytesIO(raw)
    result = {}
    for oid in names:
        actual, kind, length = stream.readline().split()
        if actual != oid.encode() or kind != b"blob" or not length.isdigit():
            raise GitError("Unverified Git blob")
        size = int(length)
        result[oid] = size if sizes else stream.read(size)
        if not sizes and (size > MAX_BLOB or stream.read(1) != b"\n"):
            raise GitError("Invalid Git blob size")
    if stream.read(1):
        raise GitError("Invalid Git batch")
    return result


def inspect(repo, row, *, secrets):
    raw = git_bytes(
        repo, *DIFF, "--raw", "--no-abbrev", "-z", row.base_sha, row.head_sha, "--", limit=128 * 1024
    )
    changes = parse_listing(raw)
    if len(changes) > MAX_PATHS:
        raise Rejected("Delivery exceeds the 100-path archive limit")
    excluded = Counter()
    entries = []
    names = set()
    for raw_name, (kind, old_mode, old, mode, new) in sorted(changes.items()):
        name = raw_name.decode(errors="surrogateescape")
        key = canonical(name, secrets)
        if not key or key in names:
            excluded["path"] += 1
            continue
        names.add(key)
        if kind not in STATUS or {old_mode, mode} - {"100644", "100755", "000000"}:
            excluded["special"] += 1
            continue
        ids = [oid for oid, side in ((old, old_mode), (new, mode)) if side != "000000"]
        if not ids or not all(SHA.fullmatch(oid) for oid in ids):
            raise GitError("Invalid delivery object ID")
        entries.append((name, kind, old_mode, mode, ids))
    sizes = batch(repo, {oid for *_, ids in entries for oid in ids}, sizes=True)
    included = [entry for entry in entries if all(sizes[oid] <= MAX_BLOB for oid in entry[-1])]
    if len(included) < len(entries):
        excluded["large"] = len(entries) - len(included)
    if sum(sizes[oid] for *_, ids in included for oid in ids) > MAX_TOTAL:
        raise Rejected("Delivery exceeds the 3 MiB archive input limit")
    blobs = batch(repo, {oid for *_, ids in included for oid in ids})
    blocked = {oid: unsafe_content(data, secrets) for oid, data in blobs.items()}
    files = {}
    for name, kind, old_mode, mode, ids in included:
        if reason := next((blocked[oid] for oid in ids if blocked[oid]), None):
            excluded[reason] += 1
            continue
        key = digest((row.id + "\0" + row.head_sha + "\0" + name).encode())[:32]
        # Deleted files display their former contents. All other previews show the delivered bytes.
        body = blobs[ids[-1]]
        item = dict(
            id=key,
            path=name,
            status=STATUS[kind],
            old_mode=old_mode,
            mode=mode,
            size=len(body),
            sha256=digest(body),
        )
        files[key] = (item, blobs[ids[0]] if kind != "A" else None, body if kind != "D" else None)
    return files, dict(excluded)


def patch(repo, row):
    return git_bytes(
        repo,
        *DIFF,
        "--full-index",
        "--text",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        row.base_sha,
        row.head_sha,
        "--",
        limit=MAX_PATCH,
    )


def archive(manifest, changes):
    """Use fixed names and timestamps. No user-chosen ZIP paths, permissions or executable entries."""
    stream = io.BytesIO()
    encoded = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    items = {"manifest.json": encoded, "changes.patch": changes}
    checksums = "".join(f"{digest(data)}  {name}\n" for name, data in items.items())
    with zipfile.ZipFile(stream, "w") as bundle:
        for name, data in (*items.items(), ("SHA256SUMS", checksums.encode())):
            bundle.writestr(zipfile.ZipInfo(name), data)
    return stream.getvalue()
