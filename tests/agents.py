"""Exercise the installed-style CLI with disposable agent homes and assets."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1] / 'dist/aictl'
RULE = '## GPU\nUse aictl.'


class AgentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.repo = self.home / 'repo'
        self.rule = self.put('repo/config/instruction.md', RULE + '\n')
        self.skill = self.put('repo/skills/aictl/SKILL.md', '---\nname: aictl\ndescription: example\n---\n')
        self.shared = self.home / '.agents/skills/aictl'
        self.personal = self.home / '.claude/skills/aictl'
        self.codex = self.home / '.codex/AGENTS.md'

    def put(self, name, text):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def cli(self, *args, code=0):
        result = subprocess.run([BIN, 'agent', *args, '--json'], cwd=self.home,
                                env=dict(HOME=self.home, PATH=self.home / 'bin', AICTL_ROOT=self.repo),
                                capture_output=True, timeout=5)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def test_detection_and_dry_run(self):
        for name in ('bin/codex', '.local/share/pnpm/gemini'):
            self.put(name, '#!/bin/sh\nexit 1\n').chmod(0o700)
        files = self.cli('install', '--dry-run')['files']
        self.assertEqual([Path(f['path']) for f in files],
                         [self.codex, self.home / '.gemini/GEMINI.md', self.shared])
        for folder in ('.agents', '.codex', '.gemini'):
            self.assertFalse((self.home / folder).exists())
        self.assertEqual(self.cli('install')['files'], files)
        self.assertEqual(self.cli('install')['files'], [])
        self.assertEqual([r['state'] for r in self.cli('status')],
                         ['ready', 'not installed', 'ready', 'not installed'])

    def test_update_and_restore_override(self):
        original = '# Keep\r\n\r\nNo trailing newline'
        override = self.put('.codex/AGENTS.override.md', original)
        override.chmod(0o640)
        self.put('.codex/AGENTS.md', 'fallback')
        only = ('--only', 'codex')
        self.cli('install', *only)
        self.assertIn(b'<!-- aictl:start -->\r\n## GPU\r\n', override.read_bytes())
        self.rule.write_text('## GPU\nNew policy\n')
        self.assertEqual(self.cli('status', *only, code=1)[0]['rules'], 'outdated')
        self.assertEqual(len(self.cli('install', *only)['files']), 1)
        self.assertIn('New policy', override.read_text())
        self.assertEqual(len(self.cli('uninstall', *only, '--dry-run')['files']), 2)
        self.assertTrue(self.shared.exists())
        self.cli('uninstall', *only)
        self.assertEqual(override.read_bytes(), original.encode())
        self.assertEqual(override.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.codex.read_text(), 'fallback')
        self.assertEqual(self.cli('uninstall', *only)['files'], [])

    def test_unmanaged_rule_is_never_adopted(self):
        path = self.put('.codex/AGENTS.override.md', RULE + '\n')
        self.cli('install', '--only', 'codex', code=1)
        self.assertEqual(path.read_text(), RULE + '\n')

    def test_shared_skill_and_selective_uninstall(self):
        original = '# Before\n\n# After\n'
        override = self.put('.codex/AGENTS.override.md', original)
        claude = self.home / '.claude/rules/aictl.md'
        self.cli('install', '--only', 'codex,claude,gemini')
        self.assertEqual(self.personal.resolve(), self.skill.parent)
        self.assertEqual(claude.resolve(), self.rule)
        self.assertEqual(override.read_text().count(RULE), 1)
        self.assertEqual(len(self.cli('uninstall', '--only', 'claude')['files']), 2)
        self.assertFalse(self.personal.is_symlink())
        self.cli('status', '--only', 'codex,gemini')
        self.cli('uninstall')
        self.assertEqual(override.read_text(), '# Before\n\n# After\n')
        self.assertFalse(self.shared.is_symlink())
        self.assertTrue(self.skill.exists())

    def test_conflicts_never_partially_write(self):
        block = '<!-- aictl:start -->\ntext\n<!-- aictl:end -->\n'
        for text in ('<!-- aictl:start -->\nuser data', block * 2):
            path = self.put('.gemini/GEMINI.md', text)
            self.cli('install', '--only', 'codex,gemini', code=1)
            self.cli('uninstall', '--only', 'gemini', code=1)
            self.assertEqual(path.read_text(), text)
            self.assertFalse(self.codex.exists())
        self.shared.parent.mkdir(parents=True)
        self.shared.symlink_to(self.home / 'foreign')
        self.cli('install', '--only', 'codex', code=1)
        self.assertTrue(self.shared.is_symlink())
        self.cli('install', '--only', 'codex,unknown', code=1)
        self.cli('status', '--dry-run', code=1)
        self.assertFalse(self.codex.exists())

    def test_uninstall_preserves_appended_text(self):
        path = self.put('.config/opencode/AGENTS.md', 'First')
        self.cli('install', '--only', 'opencode')
        path.write_text(path.read_text() + 'Last\n')
        self.cli('uninstall', '--only', 'opencode')
        self.assertEqual(path.read_text(), 'First\nLast\n')
        self.assertFalse(self.codex.parent.exists())


if __name__ == '__main__':
    unittest.main()
