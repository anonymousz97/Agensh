"""Exercise the local planner without running project code or external services."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from affected_checks import plan, select


class AffectedChecks(unittest.TestCase):
    def test_cli_only(self):
        self.assertEqual(
            select(["skills/infra/cli.py", "skills/README.md"]), ["diff", "skills"]
        )

    def test_union(self):
        paths = [
            "docs/guide.md",
            "factory/web/src/ui.tsx",
            "core/mini-router/src/index.ts",
        ]
        self.assertEqual(select(paths), ["diff", "router", "web"])

    def test_backend_includes_web_once(self):
        paths = [
            "factory/web/src/app.tsx",
            "factory/src/agensh_factory/migrations/revision.py",
        ]
        self.assertEqual(select(paths), ["diff", "factory"])

    def test_unknown_shared_and_workflow(self):
        for path in (
            "skills/infra/acp.py",
            ".github/workflows/ci.yml",
            "docs/a.py",
            "unknown",
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    select([path]), ["diff", "planner", "skills", "router", "factory"]
                )

    def test_docs(self):
        self.assertEqual(select(["docs/file.md"]), ["diff"])

    def test_deleted_side_of_rename_and_exact_revisions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                return (
                    subprocess.check_output(
                        [
                            "git",
                            "-c",
                            "user.name=test",
                            "-c",
                            "user.email=test@example.org",
                            *args,
                        ],
                        cwd=root,
                    )
                    .decode()
                    .strip()
                )

            git("init", "-q")
            (root / "shared").write_text("original")
            git("add", "shared")
            git("commit", "-qm", "base")
            git("mv", "shared", "README.md")
            git("commit", "-qm", "rename")
            result = plan(root, "HEAD~1")
            self.assertIn("factory", result["groups"])
            self.assertEqual(result["base"], git("rev-parse", "HEAD~1"))
            self.assertEqual(result["head"], git("rev-parse", "HEAD"))
            self.assertEqual(
                result["commands"][0][-3:], [result["base"], result["head"], "--"]
            )

            script = root / "core/scripts/affected_checks.py"
            script.parent.mkdir(parents=True)
            script.write_bytes(
                Path(__file__).with_name("affected_checks.py").read_bytes()
            )
            git("add", ".")
            git("commit", "-qm", "install planner")
            (root / "README.md").write_text("updated\n")
            git("commit", "-qam", "docs")
            cmd = [sys.executable, str(script), "HEAD~1", "--run"]

            def run(*extra):
                return subprocess.run(
                    [*cmd, *extra],
                    check=False,
                    cwd=root,
                    capture_output=True,
                    text=True,
                )

            self.assertEqual(run().returncode, 0)
            self.assertIn("Expected a clean checkout", run("--head", "HEAD~1").stderr)
            (root / "extra").touch()
            self.assertIn("Expected a clean checkout", run().stderr)
