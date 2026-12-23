"""One-shot read-only Git credential helper. Invoked with Python -I -S."""

import json
import os
import sys
from urllib.parse import urlsplit


def main():
    if sys.argv[1:] != ["get"]:
        return
    request = {}
    for line in sys.stdin:
        if not line.strip():
            break
        key, _, value = line.rstrip("\r\n").partition("=")
        request[key] = value
    url = urlsplit(os.environ["FACTORY_GIT_TARGET"])
    if (
        request.get("protocol") != url.scheme
        or request.get("host") != url.netloc
        or request.get("path") != url.path.lstrip("/")
    ):
        return
    credentials = json.loads(os.environ["FACTORY_GIT_CREDENTIAL"])
    print("username=" + credentials["username"])
    print("password=" + credentials["password"])


if __name__ == "__main__":
    main()
