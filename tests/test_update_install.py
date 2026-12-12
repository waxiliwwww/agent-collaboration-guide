import importlib.util
from pathlib import Path
import tempfile
import subprocess
import sys
import time
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "skills/agent-collaboration-guide/scripts/update_install.py"
spec = importlib.util.spec_from_file_location("skill_update", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class InstallProtection(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.target = self.root / "target"
        self.source.mkdir()
        (self.source / "SKILL.md").write_text("public version 1")

    def test_update_changes_public_files_and_preserves_private_and_custom_files(self):
        (self.target / "local/history").mkdir(parents=True)
        private = self.target / "local/history/person.md"
        private.write_bytes(b"private\x00bytes")
        (self.target / "custom.md").write_text("local customization")
        module.update(self.source, self.target, True)
        (self.source / "SKILL.md").write_text("public version 2")
        module.update(self.source, self.target, True)
        self.assertEqual((self.target / "SKILL.md").read_text(), "public version 2")
        self.assertEqual(private.read_bytes(), b"private\x00bytes")
        self.assertEqual((self.target / "custom.md").read_text(), "local customization")

    def test_retirement_uses_previous_release_and_preserves_local_edits(self):
        previous = self.root / "previous"
        previous.mkdir()
        (previous / "SKILL.md").write_bytes(b"old")
        (previous / "old.md").write_bytes(b"old instructions")
        module.update(previous, self.target)
        local_edit = self.target / "old.md"
        local_edit.write_bytes(b"user edit")
        with self.assertRaisesRegex(ValueError, "local changes"):
            module.update(self.source, self.target, previous_source=previous)
        self.assertEqual((self.target / "SKILL.md").read_bytes(), b"old")
        self.assertEqual(local_edit.read_bytes(), b"user edit")
        local_edit.write_bytes((previous / "old.md").read_bytes())
        (self.target / "user.md").write_bytes(b"keep")
        preview = module.update(self.source, self.target, dry_run=True, previous_source=previous)
        self.assertEqual(preview["retired"], ["old.md"])
        self.assertTrue(local_edit.exists())
        receipt = module.update(self.source, self.target, previous_source=previous)
        self.assertFalse(local_edit.exists())
        self.assertEqual((self.target / "user.md").read_bytes(), b"keep")
        self.assertEqual(receipt["sha256"]["SKILL.md"], module.digest(self.source / "SKILL.md"))

    def test_export_excludes_private_source_without_reading_linked_private_directory(self):
        outside = self.root / "private"
        outside.mkdir()
        (outside / "secret.md").write_text("must not export")
        (self.source / "local").symlink_to(outside, target_is_directory=True)
        module.update(self.source, self.target)
        self.assertFalse((self.target / "local").exists())
        self.assertEqual(sorted(p.name for p in self.target.iterdir()), ["SKILL.md"])

    def test_invalid_source_and_dry_run_do_not_modify_destination(self):
        with self.assertRaises(ValueError):
            module.update(self.root / "absent", self.target)
        module.update(self.source, self.target, True, True)
        self.assertFalse(self.target.exists())

    def test_public_destination_symlink_is_rejected_before_other_files_are_written(self):
        self.target.mkdir()
        outside = self.root / "protected"
        outside.write_text("keep")
        (self.target / "SKILL.md").symlink_to(outside)
        (self.source / "extra.md").write_text("new")
        with self.assertRaises(ValueError):
            module.update(self.source, self.target)
        self.assertEqual(outside.read_text(), "keep")
        self.assertFalse((self.target / "extra.md").exists())

    def test_existing_preference_entry_is_not_initialized_again(self):
        (self.target / "local").mkdir(parents=True)
        entry = self.target / "local/preferences.md"
        entry.write_text("confirmed preference")
        module.update(self.source, self.target, True)
        self.assertEqual(entry.read_text(), "confirmed preference")


    def test_symlinked_target_parent_is_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()
        parent = self.root / "linked"
        parent.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            module.update(self.source, parent / "install")
        self.assertFalse((outside / "install").exists())

    def test_missing_preference_is_not_initialized_through_private_directory_symlink(self):
        outside = self.root / "outside"
        outside.mkdir()
        self.target.mkdir()
        (self.target / "local").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            module.update(self.source, self.target, True)
        self.assertFalse((outside / "preferences.md").exists())
        self.assertFalse((self.target / "SKILL.md").exists())

    def test_dangling_private_entry_symlink_is_not_followed(self):
        (self.target / "local").mkdir(parents=True)
        outside = self.root / "must-not-create.md"
        (self.target / "local/preferences.md").symlink_to(outside)
        with self.assertRaises(ValueError):
            module.update(self.source, self.target, True)
        self.assertFalse(outside.exists())
        self.assertFalse((self.target / "SKILL.md").exists())


    def test_unreadable_public_directory_fails_before_writing_target(self):
        reference = self.source / "references"
        reference.mkdir()
        (reference / "required.md").write_text("required")
        actual_scandir = module.os.scandir
        def denied(path):
            if Path(path) == reference:
                raise PermissionError("public reference unavailable")
            return actual_scandir(path)
        with mock.patch.object(module.os, "scandir", side_effect=denied):
            with self.assertRaises(PermissionError):
                module.update(self.source, self.target)
        self.assertFalse(self.target.exists())


    def test_blocked_parent_rejected_before_any_public_replacement(self):
        self.target.mkdir()
        (self.target / "SKILL.md").write_text("installed old version")
        (self.target / "references").write_text("user file")
        (self.source / "references").mkdir()
        (self.source / "references/guide.md").write_text("new guide")
        with self.assertRaises((ValueError, OSError)):
            module.update(self.source, self.target)
        self.assertEqual((self.target / "SKILL.md").read_text(), "installed old version")
        self.assertEqual((self.target / "references").read_text(), "user file")

    def test_source_change_during_staging_leaves_installation_unchanged(self):
        self.target.mkdir()
        (self.target / "SKILL.md").write_text("installed old version")
        (self.source / "z.md").write_text("initial reference")
        copy = module.shutil.copy2
        def changed(source, destination, *args, **kwargs):
            result = copy(source, destination, *args, **kwargs)
            if Path(source) == self.source / "SKILL.md":
                (self.source / "z.md").write_text("changed during staging")
            return result
        with mock.patch.object(module.shutil, "copy2", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "source changed"):
                module.update(self.source, self.target)
        self.assertEqual((self.target / "SKILL.md").read_text(), "installed old version")
        self.assertFalse((self.target / "z.md").exists())

    def test_public_source_root_symlink_is_rejected(self):
        linked = self.root / "linked-source"
        linked.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(ValueError):
            module.update(linked, self.target)
        self.assertFalse(self.target.exists())


    def test_concurrent_updater_is_rejected_then_can_retry(self):
        ready, release = self.root / "ready", self.root / "release"
        script = """
import importlib.util, pathlib, sys, time
spec = importlib.util.spec_from_file_location('updater', sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
copy = m.shutil.copy2
paused = False
def pause_copy(*args, **kwargs):
    global paused
    if not paused:
        paused = True
        pathlib.Path(sys.argv[4]).touch()
        deadline = time.monotonic() + 15
        while not pathlib.Path(sys.argv[5]).exists():
            if time.monotonic() > deadline:
                raise TimeoutError('test release missing')
            time.sleep(.02)
    return copy(*args, **kwargs)
m.shutil.copy2 = pause_copy
m.update(sys.argv[2], sys.argv[3])
"""
        process = subprocess.Popen([sys.executable, "-c", script, str(SCRIPT),
                                    str(self.source), str(self.target), str(ready), str(release)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(ready.exists(), "first updater did not reach staging")
            with self.assertRaisesRegex(ValueError, "update may be active"):
                module.update(self.source, self.target)
            self.assertFalse((self.target / "SKILL.md").exists())
        finally:
            release.touch()
            try:
                stdout, stderr = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
        self.assertEqual(process.returncode, 0, stderr.decode())
        (self.source / "SKILL.md").write_text("next release")
        module.update(self.source, self.target)
        self.assertEqual((self.target / "SKILL.md").read_text(), "next release")


if __name__ == "__main__":
    unittest.main()
