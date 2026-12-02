import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from save_preferences import fingerprint, read, update


class PreferenceSaveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = self.root / 'preferences.md'
        self.draft = self.root / 'draft.md'

    def test_replaces_and_reads_back_unicode_without_extra_state(self):
        self.target.write_text('旧选择\n', encoding='utf-8')
        expected = fingerprint(self.target)
        self.draft.write_text('新选择，保留来源\n', encoding='utf-8')
        receipt = update(self.target, self.draft, expected.upper(), self.root)
        self.assertEqual(self.target.read_bytes(), self.draft.read_bytes())
        self.assertEqual(receipt['sha256'], hashlib.sha256(self.draft.read_bytes()).hexdigest())
        self.assertEqual(receipt['readback'], 'matched')
        self.assertFalse(list(self.root.glob('tmp*')))

    def test_stale_draft_preserves_other_session_change(self):
        self.target.write_text('旧选择\n', encoding='utf-8')
        expected = fingerprint(self.target)
        self.target.write_text('另一会话的新选择\n', encoding='utf-8')
        self.draft.write_text('旧草稿\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            update(self.target, self.draft, expected, self.root)
        self.assertEqual(self.target.read_text(encoding='utf-8'), '另一会话的新选择\n')

    def test_missing_can_initialize_but_empty_draft_cannot_erase(self):
        self.draft.write_text('首次确认的选择\n', encoding='utf-8')
        update(self.target, self.draft, 'missing', self.root)
        self.draft.write_text(' \n', encoding='utf-8')
        with self.assertRaises(ValueError):
            update(self.target, self.draft, fingerprint(self.target), self.root)
        self.assertEqual(self.target.read_text(encoding='utf-8'), '首次确认的选择\n')

    def test_concurrent_writers_have_one_success_then_can_merge(self):
        self.target.write_text('已有选择\n', encoding='utf-8')
        expected = fingerprint(self.target)
        script = Path(__file__).with_name('save_preferences.py')
        commands = []
        for index in range(2):
            draft = self.root / f'draft-{index}.md'
            draft.write_text(f'已有选择\n新增选择{index}\n', encoding='utf-8')
            commands.append([sys.executable, str(script), str(self.target),
                             '--expected-sha256', expected, '--draft', str(draft), '--root', str(self.root)])
        running = [subprocess.Popen(c, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                   for c in commands]
        results = [p.communicate(timeout=15) for p in running]
        self.assertEqual(sorted(p.returncode for p in running), [0, 1])
        winner = next(i for i, p in enumerate(running) if p.returncode == 0)
        receipt = json.loads(results[winner][0])
        self.assertEqual(receipt['sha256'], fingerprint(self.target))
        self.assertIn(f'新增选择{winner}', self.target.read_text(encoding='utf-8'))
        self.draft.write_text('已有选择\n新增选择0\n新增选择1\n', encoding='utf-8')
        update(self.target, self.draft, fingerprint(self.target), self.root)
        self.assertEqual(self.target.read_bytes(), self.draft.read_bytes())

    def test_explicit_root_cannot_write_elsewhere(self):
        self.draft.write_text('已确认选择', encoding='utf-8')
        with self.assertRaises(ValueError):
            update(self.target, self.draft, 'missing', self.root / 'other')
        self.assertFalse(self.target.exists())

    def test_draft_bytes_preserve_crlf_and_bom(self):
        self.draft.write_bytes(b'\xef\xbb\xbf# Preferences\r\n- confirmed\r\n')
        update(self.target, self.draft, 'missing', self.root)
        self.assertEqual(self.target.read_bytes(), self.draft.read_bytes())

    def test_read_content_and_hash_describe_same_snapshot(self):
        content = b'\xef\xbb\xbf# Preferences\r\n- confirmed\r\n'
        self.target.write_bytes(content)
        snapshot = read(self.target, self.root)
        self.assertEqual(snapshot['content'], content.decode('utf-8-sig'))
        self.assertEqual(snapshot['sha256'], hashlib.sha256(content).hexdigest())

    def test_bom_only_draft_cannot_erase_existing_preferences(self):
        self.target.write_text('保留选择\n', encoding='utf-8')
        self.draft.write_bytes(b'\xef\xbb\xbf \r\n')
        with self.assertRaises(ValueError):
            update(self.target, self.draft, fingerprint(self.target), self.root)
        self.assertEqual(self.target.read_text(encoding='utf-8'), '保留选择\n')

    def test_cli_read_supports_unicode_with_legacy_console_encoding(self):
        self.target.write_text('偏好 🧪\n', encoding='utf-8')
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name('save_preferences.py')),
             str(self.target), '--read', '--root', str(self.root)],
            capture_output=True, env={**os.environ, 'PYTHONIOENCODING': 'gbk'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['content'], self.target.read_bytes().decode('utf-8'))


if __name__ == '__main__':
    unittest.main()
