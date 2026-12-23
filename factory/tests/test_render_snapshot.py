import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / "core/tools/render_snapshot.py"
spec = importlib.util.spec_from_file_location("render_snapshot", SCRIPT)
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)

PLUGIN = ["docker", "compose"]
STANDALONE = ["docker-compose"]
VERSION = ["version", "--short"]


def result(stdout="", code=0, stderr=""):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class ComposeSelectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.docker = self.root / "docker"
        self.docker.mkdir()
        self.home = self.root / "team"
        self.home.mkdir()
        self.env_file = self.home / "profile.env"
        with patch.object(tempfile, "tempdir", str(self.root)):
            self.job = snapshot.Snapshot(self.root, self.root / "out", [], {}, [], 2)

    @patch("subprocess.run")
    def test_plugin_preferred_and_cached(self, run):
        run.return_value = result("v2.39.1-desktop.1\n")
        for _ in range(2):
            self.assertEqual(list(self.job.compose_command), PLUGIN)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], PLUGIN + VERSION)

    @patch("subprocess.run")
    def test_standalone_for_both_layouts_with_clean_environment(self, run):
        run.side_effect = [
            FileNotFoundError(),
            result("5.0.0\n"),
            result("base"),
            result("legacy"),
            result(),
            result("current"),
        ]
        values = dict(PBENCH_WORKERS_PER_TEAM="1", AGENT_HARNESS="pi", HARNESS_VERSION="1.4.0")
        stack = self.home / "stack.yml"
        stack.write_text("base")
        with patch.dict(os.environ, {"HOME": "/host", "DOCKER_CONFIG": "/host/config", "PATH": "/bin"}):
            self.assertEqual(list(self.job.compose_command), STANDALONE)
            for legacy, output in [(True, "legacy"), (False, "current")]:
                self.job.legacy = legacy
                self.assertEqual(
                    self.job.compose("pi", 1, self.home, self.env_file, values), ("base", output)
                )
        plugin, standalone, _, old, _, new = run.call_args_list
        self.assertEqual(plugin.args[0], PLUGIN + VERSION)
        self.assertEqual(standalone.args[0], STANDALONE + VERSION)
        for call, home in [
            (plugin, self.job.scratch),
            (standalone, self.job.scratch),
            (old, self.home),
            (new, self.home),
        ]:
            self.assertEqual(
                call.kwargs["env"],
                {
                    "HOME": str(home),
                    "PATH": "/bin",
                    "LANG": "C.UTF-8",
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )
        project = ["--project-name", f"agensh-{snapshot.PROFILE}", "--env-file", str(self.env_file)]
        staged = self.docker / f"_gen_prod.render-snapshot-{os.getpid()}-pi-1.yml"
        overlay = self.root / "tasks/programbench/docker/docker_compose.pbench.yml"
        self.assertEqual(
            old.args[0],
            [
                *STANDALONE,
                "-f",
                str(staged),
                "-f",
                str(overlay),
                *project,
                "--profile",
                snapshot.PROFILE,
                "config",
            ],
        )
        self.assertFalse(staged.exists())
        self.assertEqual(
            new.args[0],
            [*STANDALONE, "--project-directory", str(self.docker), "-f", str(stack), *project, "config"],
        )

    @patch("subprocess.run")
    def test_unusable_plugin(self, run):
        run.side_effect = [result("2.1.0", code=1), result("v2.31.0")]
        self.assertEqual(list(self.job.compose_command), STANDALONE)

    @patch("subprocess.run")
    def test_no_modern_compose(self, run):
        for fallback in [FileNotFoundError(), result("1.29.2"), result("unknown"), result("2.0.0", code=1)]:
            with self.subTest(fallback=fallback):
                run.side_effect = [result("1.0.0"), fallback]
                with self.assertRaisesRegex(SystemExit, "Compose v2.*docker-compose.*PATH"):
                    _ = self.job.compose_command

    @patch("subprocess.run")
    def test_config_failure_is_final(self, run):
        self.job.legacy = False
        (self.home / "stack.yml").write_text("base")
        run.side_effect = [result(), result("2.30.0"), result(code=1, stderr="invalid stack")]
        with self.assertRaisesRegex(SystemExit, "invalid stack"):
            self.job.compose("pi", 1, self.home, self.env_file, {})
        self.assertEqual(run.call_count, 3)
        self.assertEqual(run.call_args.args[0][:2], PLUGIN)
        self.assertEqual(run.call_args.args[0][-1], "config")
