"""Disposable GitHub protocol double. Git pushes and merges use a real, local bare repository."""

import json
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

import httpx

from agensh_factory import github_forge, isolated_ci, preflight
from agensh_factory.gitops import GitError, git, resolve


class Sandbox:
    def __init__(self, source):
        self.root = source.parent / "github-test.git"
        git(source.parent, "clone", "--bare", "--no-local", "--", str(source), str(self.root))
        git(self.root, "config", "user.name", "Review fixture")
        git(self.root, "config", "user.email", "review@localhost")
        git(source, "remote", "add", "origin", "git@github.com:demo/widgets.git")
        self.login = dict(id=42, login="test-publisher", type="User")
        self.repository = dict(
            id=333, full_name="demo/widgets", permissions={"push": True}, allow_merge_commit=True
        )
        self.pulls = {}
        self.requests = []
        self.pushes = []
        self.votes = []
        self.jobs = []
        self.statuses = []
        self.lose = None
        self.fail_checks = False
        self.checks_unavailable = False

    def transport(self, directory, url, auth, *args, **kwargs):
        assert url == "https://github.com/demo/widgets.git" and auth["password"] == "fake-credential"
        assert "fake-credential" not in str(args)
        assert args[0] in ("push", "fetch")
        if args[0] == "push":
            self.pushes.append(args[-1])
        result = git(directory, *(str(self.root) if a == url else a for a in args))
        if self.lose == args[0]:
            self.lose = None
            raise GitError("Simulated Git acknowledgement lost")
        return result

    def reply(self, request):
        assert request.url.host == "api.github.com"
        assert request.headers["authorization"] == "Bearer fake-credential"
        method = request.method
        path = request.url.path.removeprefix("/repos/demo/widgets")
        self.requests.append((method, path))
        data = json.loads(request.content) if request.content else None

        def respond(obj):
            if self.lose == method:
                self.lose = None
                raise httpx.ReadTimeout("fake-credential")
            return httpx.Response(201 if method == "POST" else 200, json=obj)

        if path == "/user":
            return respond(self.login)
        if path == "":
            return respond(self.repository)
        if path.startswith("/git/ref/heads/"):
            ref = path.removeprefix("/git/ref/")
            try:
                sha = resolve(self.root, "refs/" + ref)
            except GitError:
                return httpx.Response(404)
            return respond({"ref": "refs/" + ref, "object": dict(type="commit", sha=sha)})
        if path == "/pulls":
            if method == "GET":
                assert request.url.params["state"] == "all"
                branch = request.url.params["head"].split(":", 1)[1]
                return respond([p for p in self.pulls.values() if p["head"]["ref"] == branch])
            assert method == "POST"

            def side(ref):
                return dict(repo=self.repository.copy(), ref=ref, sha=resolve(self.root, ref))

            number = len(self.pulls) + 1
            item = dict(
                number=number,
                id=100 + number,
                user=self.login.copy(),
                state="open",
                draft=data["draft"],
                merged=False,
                merge_commit_sha=None,
                base=side(data["base"]),
                head=side(data["head"]),
                body=data["body"],
                title=data["title"],
            )
            self.pulls[number] = item
            return respond(item)
        if path.endswith("/reviews"):
            return respond(self.votes)
        if path.startswith("/pulls/"):
            pr = self.pulls[int(path.split("/")[-1])]
            if method == "PATCH":
                assert data == {"state": "closed"} and not pr["merged"]
                pr["state"] = "closed"
            return respond(pr)
        if path.endswith("/check-runs"):
            if self.checks_unavailable:
                return httpx.Response(403)
            return respond(dict(total_count=len(self.jobs), check_runs=self.jobs))
        if path.endswith("/status"):
            return respond(
                dict(total_count=len(self.statuses), statuses=self.statuses, sha=path.split("/")[2])
            )
        raise AssertionError((method, path))

    def green(self, number=1):
        sha = self.pulls[number]["head"]["sha"]
        self.votes = [
            dict(
                id=57,
                state="APPROVED",
                commit_id=sha,
                author_association="COLLABORATOR",
                user=dict(id=75, login="test-reviewer", type="User"),
            )
        ]
        self.jobs = [dict(id=1, head_sha=sha, status="completed", conclusion="success", name="unit")]

    def merge(self, number=1, *, squash=False):
        pr = self.pulls[number]
        head = pr["head"]["sha"]
        base = resolve(self.root, "main")
        args = [] if squash else ["-p", head]
        sha = git(self.root, "commit-tree", head + "^{tree}", "-p", base, *args, "-m", "Test merge")
        git(self.root, "update-ref", "refs/heads/main", sha, base)
        pr.update(
            merged=True,
            draft=False,
            state="closed",
            merge_commit_sha=sha,
            merged_at="2026-12-28T12:00:00Z",
            merged_by=dict(id=78, login="team", type="User"),
        )
        return sha

    @contextmanager
    def install(self, *, docker=False):
        with ExitStack() as stack:
            stack.enter_context(patch.object(github_forge, "token", lambda: "fake-credential"))
            stack.enter_context(patch.object(github_forge, "remote_git", self.transport))
            build_client = github_forge.client
            stack.enter_context(
                patch.object(
                    github_forge,
                    "client",
                    lambda secret: build_client(secret, transport=httpx.MockTransport(self.reply)),
                )
            )
            if not docker:
                # Isolate fake receipts to the new delivery mode in this disposable test deployment.
                real_host, real_suite = preflight.docker_host, isolated_ci.run_suite
                image = "sha256:" + "c" * 64

                def host(*, ci_only=False):
                    return (
                        dict(ci_image_id=image, cpus=2, memory_bytes=2**31, version="fixture")
                        if ci_only
                        else real_host()
                    )

                def suite(runner, run, row, path, sha, *, base=False):
                    if run.delivery != "github":
                        return real_suite(runner, run, row, path, sha, base=base)
                    return [
                        dict(
                            source="docker",
                            image_id=image,
                            command=cmd,
                            head_sha=sha,
                            output="private fixture",
                            exit_code=int(self.fail_checks and not base),
                        )
                        for cmd in run.checks
                    ]

                stack.enter_context(patch.object(preflight, "docker_host", host))
                stack.enter_context(patch.object(isolated_ci, "run_suite", suite))
            yield self
