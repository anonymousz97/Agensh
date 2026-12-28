"""Exercise the local planner without running project code or external services."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from affected_checks import plan, select, summarize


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

    def test_raw_git_boundaries(self):
        change = b":100644 100644 aaa bbb M\0docs/guide.md\0"
        with self.assertRaises(ValueError):
            summarize(change[:-1], descendant=True)
        result = summarize(change * 1001, descendant=True)
        self.assertEqual(result["mode"], "full")
        self.assertIn("large_diff", result["reasons"])
        for value in (b"\xff", b"\n"):
            result = summarize(change.replace(b"guide", value), descendant=True)
            self.assertEqual(result["mode"], "full")
            self.assertIn("special", result["reasons"])

    def test_protected_or_ambiguous_paths_never_narrow_the_plan(self):
        full = select(["unknown"])
        for path in (
            "docs/AGENTS.md",
            "factory/web/src/AGENTS.md",
            "factory/web/src/CODEOWNERS",
            ".gitea/ci",
            "docs/../readme.md",
            "docs/tab\there.md",
            "docs/back\\slash.md",
        ):
            with self.subTest(path=path):
                self.assertEqual(select([path]), full)

    def test_plan_explains_pinned_changes_without_exposing_filenames(self):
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
            (root / "docs").mkdir()
            (root / "docs/private.md").write_text("start\n")
            git("add", ".")
            git("commit", "-qm", "start")
            base = git("rev-parse", "HEAD")
            self.assertEqual(plan(root, base)["mode"], "unchanged")
            (root / "docs/private.md").write_text("change\n")
            git("commit", "-qam", "docs")
            head = git("rev-parse", "HEAD")
            (root / "docs/alias.md").symlink_to("private.md")
            git("add", ".")
            git("commit", "-qm", "symlink")
            result = plan(root, base, head)
            self.assertEqual(result["groups"], ["diff"])
            self.assertEqual(result["mode"], "targeted")
            self.assertEqual(result["reasons"], ["docs"])
            self.assertEqual(result["changed_paths"], 1)
            self.assertNotIn("private", str(result))
            self.assertIn("--no-textconv", result["commands"][0])
            self.assertEqual(plan(root, head)["mode"], "full")
            self.assertIn("special", plan(root, head)["reasons"])
            git("rm", "-q", "docs/private.md")
            git("commit", "-qm", "delete")
            result = plan(root, "HEAD~1")
            self.assertEqual(result["deleted_paths"], 1)
            self.assertEqual(result["mode"], "full")
            self.assertIn("deleted", result["reasons"])
            self.assertIn("non_descendant", plan(root, head, base)["reasons"])
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                plan(root, "--all")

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
            self.assertEqual(result["deleted_paths"], 1)
            self.assertEqual(result["changed_paths"], 2)
            self.assertEqual(
                result["reasons"], ["deleted", "docs", "shared_or_unknown"]
            )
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
            git("add", "extra")
            self.assertIn("Expected a clean checkout", run().stderr)
            git("commit", "-qm", "stage")
            script.with_name("test_affected_checks.py").write_text(
                "import unittest\nfrom pathlib import Path\n"
                "class Writes(unittest.TestCase):\n"
                "    def test_write(self): Path('unexpected').touch()\n"
            )
            git("add", ".")
            git("commit", "-qm", "test drift after last command")
            self.assertIn("Expected a clean checkout", run().stderr)
            self.assertTrue((root / "unexpected").exists())
