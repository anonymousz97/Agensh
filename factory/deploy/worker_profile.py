"""Extend the pinned Moby filter only for the nested Linux workspace sandbox."""

import hashlib
import json
import sys

# Upstream Moby seccomp/default.json, Apache-2.0. Fetch at deployment instead
# of committing a fork of the default syscall list. Recheck during engine upgrades.
SOURCE = "https://raw.githubusercontent.com/moby/profiles/8c7b0d245fcc96dcb12ded02e1c2a976933cda90/seccomp/default.json"
SHA256 = "3320527d4568265ac97a077609b1bfd4cfd0d789eeb9239b7e094b1526675406"
NEW_USER = 0x10000000


def profile(data):
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("Unexpected Docker seccomp profile. Check the downloaded file")
    policy = json.loads(data)
    # Supported architectures are amd64 and arm64. Both pass flags first.
    policy["syscalls"].extend(
        [
            {
                "names": ["unshare", "clone"],
                "action": "SCMP_ACT_ALLOW",
                "args": [{"index": 0, "op": "SCMP_CMP_MASKED_EQ", "value": NEW_USER, "valueTwo": NEW_USER}],
            },
            # Needed by bwrap inside the user namespace. The outer worker runs
            # without capabilities, with no-new-privileges and a read-only root.
            {"names": ["mount", "umount2", "pivot_root"], "action": "SCMP_ACT_ALLOW"},
        ]
    )
    return policy


if __name__ == "__main__":
    if sys.argv[1:] == ["--source"]:
        print(SOURCE)
    else:
        try:
            print(json.dumps(profile(sys.stdin.buffer.read(256 * 1024))))
        except ValueError as error:
            sys.exit(str(error))
