"""Run the public check command against a pack with grouped and standalone hooks."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACK = """
from skills import SkillConfig, SkillError

config = SkillConfig('example')
config.param('label', 'not in the report')
config.on('turn.begin', name='start', group='review')(lambda ctx: None)
config.on('turn.end', name='finish', group='review')(lambda ctx: None)
config.on('repo.push', name='notify')(lambda ctx: None)
config.on('turn.end', name='inactive', enabled=False)(lambda ctx: None)
"""


class CheckCLI(unittest.TestCase):
    def check(self, *args, pack=PACK):
        env = os.environ.copy()
        for key in ('SKILLS', 'SKILL_DISABLE', 'SKILL_PARAMS', 'SKILL_CONFIG'):
            env.pop(key, None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'pack.py'
            path.write_text(pack, encoding='utf-8')
            return subprocess.run(
                [sys.executable, '-m', 'skills', 'check', '--skill-config', str(path), *args],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=15, check=False,
            )

    def test_text_stays_the_default(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'review, notify\n')
        empty = self.check('--format', 'text', '--skills', 'none')
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertEqual(empty.stdout, '(none)\n')

    def test_json_preserves_order_and_groups_active_hooks(self):
        result = self.check('--format', 'json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            'name': 'example', 'skills': ['review', 'notify'], 'hooks': ['start', 'finish', 'notify'],
        })

    def test_json_reflects_selection(self):
        result = self.check('--format', 'json', '--skills', 'review', '--disable', 'start')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            'name': 'example', 'skills': ['review'], 'hooks': ['finish'],
        })
        empty = self.check('--format', 'json', '--skills', 'none')
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertEqual(json.loads(empty.stdout), {'name': 'example', 'skills': [], 'hooks': []})

    def test_pack_diagnostics_do_not_corrupt_json(self):
        result = self.check('--format', 'json', pack=PACK + """
print('loading pack')
config.worker_brief(lambda config: print('rendering brief'))
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['name'], 'example')
        self.assertEqual(result.stderr, 'loading pack\nrendering brief\n')

    def test_invalid_selection_does_not_emit_a_success_report(self):
        result = self.check('--format', 'json', '--disable', 'missing')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertIn('unknown disabled skill', result.stderr)

    def test_json_still_validates_worker_briefs(self):
        result = self.check('--format', 'json', pack=PACK + """
@config.worker_brief()
def broken(config):
    raise SkillError('invalid brief')
""")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertIn('invalid brief', result.stderr)
