"""Run-private Git and API adapter. Origins are discovered from an owned local container."""

import re
import time
from urllib.parse import quote

import httpx

from .domain import Rejected
from .sources import remote_git


class Refused(Rejected):
    """Gitea returned a definitive HTTP refusal."""


class Forge:
    def __init__(self, origin, owner, client, *, after_push=None):
        self.after_push = after_push
        self.origin = origin
        self.owner = owner
        self.repo = owner["username"] + "/delivery"
        self.url = origin + "/" + self.repo + ".git"
        self.client = client

    def request(self, method, path, *, data=None, missing=False, root=False, params=None):
        endpoint = path if root else "/repos/" + self.repo + path
        try:
            response = self.client.request(method, endpoint, json=data, params=params)
            if response.status_code == 404 and missing:
                return None
            if not response.is_success:
                error = (
                    Refused if response.status_code in (400, 401, 403, 404, 405, 409, 422, 423) else Rejected
                )
                raise error(
                    f"Run Gitea {method} returned HTTP {response.status_code}. Check access and revision"
                )
            return response.json() if response.content.strip() else {}
        except (httpx.HTTPError, ValueError) as error:
            if isinstance(error, Rejected):
                raise
            raise Rejected("Cannot confirm Gitea response. Inspect the run service before retry") from None

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def head(self, branch):
        result = self.get("/branches/" + quote(branch, safe=""), missing=True)
        return result["commit"]["id"] if result else None

    def push(self, repository, sha, branch):
        if self.after_push is None:
            raise Rejected("Run forge cannot confirm push processing")
        remote_git(
            repository,
            self.url,
            self.owner,
            "push",
            "--",
            self.url,
            f"{sha}:refs/heads/{branch}",
            timeout=120,
        )

        self.after_push()
        # Gitea indexes pushes asynchronously. Never accept a missing or older indexed SHA.
        deadline = time.monotonic() + 20
        while self.head(branch) != sha:
            if time.monotonic() > deadline:
                raise Rejected("Run branch not yet indexed at the submitted SHA. Reconcile before retry")
            time.sleep(0.3)

    def seed(self, repository, branch, sha):
        existing = self.get("", missing=True)
        if not existing:
            existing = self.request(
                "POST",
                "/user/repos",
                root=True,
                data={
                    "name": "delivery",
                    "default_branch": branch,
                    "auto_init": False,
                    "private": True,
                    "trust_model": "committer",
                },
            )
        if not existing.get("private") or existing.get("full_name") != self.repo:
            raise Rejected("Run repository identity or visibility changed")
        if existing.get("empty"):
            self.push(repository, sha, branch)
        if self.head(branch) != sha:
            raise Rejected("Run base differs from the private mirror. Reconcile before dispatch")
        result = self.get("")
        if result["default_branch"] != branch:
            raise Rejected("Run default branch differs from the project configuration")
        return result["id"]


def api(origin, account):
    if not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", origin):
        raise Rejected("Expected a local Gitea binding")
    return httpx.Client(
        base_url=origin + "/api/v1",
        timeout=15,
        trust_env=False,
        auth=(account["username"], account["password"]),
        follow_redirects=False,
    )
