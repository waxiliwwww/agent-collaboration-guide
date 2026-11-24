"""Behavioral tests: real isolated Git repositories, no shared repository mutation."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("check_git_cleanup.py")
spec = importlib.util.spec_from_file_location("git_cleanup", SCRIPT)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cleanup-hook-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo with spaces"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Cleanup test")
        self.git("config", "user.email", "cleanup@example.test")
        (self.repo / "tracked.txt").write_text("original\n")
        self.git("add", "tracked.txt")
        self.git("commit", "-m", "baseline")
        self.git("branch", "harness")
        self.policy = {"gitCommonDir": str(self.repo / ".git"), "keepBranches": ["main", "harness"]}
        self.policy_path = self.root / "private policy.json"

    def git(self, *args, cwd=None):
        return subprocess.check_output(["git", *args], cwd=cwd or self.repo, stderr=subprocess.DEVNULL).decode().strip()

    def call(self, *args):
        self.policy_path.write_text(json.dumps(self.policy))
        return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(self.repo), "--policy", str(self.policy_path), *args],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_clean_two_branches(self):
        self.assertTrue(checker.inspect(self.repo, self.policy)["clean"])
        self.assertEqual(self.call().returncode, 0)

    def test_unmerged_branch_fails_without_mutation(self):
        tree = self.root / "scratch tree"
        self.git("worktree", "add", "-b", "old-task", str(tree))
        (tree / "tracked.txt").write_text("staged\n")
        self.git("add", "tracked.txt", cwd=tree)
        (tree / "tracked.txt").write_text("unstaged\n")
        (tree / "untracked.txt").write_text("preserve me\n")
        (tree / ".gitignore").write_text("private.data\n")
        (tree / "private.data").write_bytes(b"private bytes\x00")
        before = [(tree / name).read_bytes() for name in ["tracked.txt", "untracked.txt", "private.data"]]
        staged = self.git("diff", "--cached", "--binary", cwd=tree)
        report = self.root / "report.json"
        self.assertEqual(self.call("--report", str(report)).returncode, 1)
        result = json.loads(report.read_text())
        self.assertFalse(result["clean"])
        self.assertIn("unexpected_branch", {row["kind"] for row in result["findings"]})
        self.assertIn("old-task", self.git("branch", "--format=%(refname:short)").splitlines())
        self.assertEqual(before, [(tree / name).read_bytes() for name in ["tracked.txt", "untracked.txt", "private.data"]])
        self.assertEqual(staged, self.git("diff", "--cached", "--binary", cwd=tree))

    def detached_tree(self):
        path = self.root / "retained files"
        self.git("worktree", "add", "--detach", str(path), "main")
        (path / "draft.txt").write_text("unfinished material\n")
        return path

    def test_unaccounted_detached_tree_fails(self):
        self.detached_tree()
        result = checker.inspect(self.repo, self.policy)
        self.assertIn("unaccounted_worktree", {row["kind"] for row in result["findings"]})

    def test_explicit_retention_does_not_hide_advanced_work(self):
        path = self.detached_tree()
        self.policy["preservedWorktrees"] = {str(path): {"head": self.git("rev-parse", "HEAD", cwd=path),
                                                        "reason": "Keep the unfinished draft without deleting its bytes"}}
        self.assertTrue(checker.inspect(self.repo, self.policy)["clean"])
        self.git("add", "draft.txt", cwd=path)
        self.git("commit", "-m", "new work", cwd=path)
        result = checker.inspect(self.repo, self.policy)
        self.assertFalse(result["clean"])
        self.assertIn("preserved_worktree_advanced", {row["kind"] for row in result["findings"]})
        self.assertEqual((path / "draft.txt").read_text(), "unfinished material\n")

    def test_missing_or_unregistered_preserved_directory_is_not_a_clean_result(self):
        for exists in (False, True):
            with self.subTest(directory_exists=exists):
                path = self.root / ("unregistered" if exists else "missing")
                if exists:
                    path.mkdir()
                    (path / "draft.txt").write_text("keep original draft")
                self.policy["preservedWorktrees"] = {str(path): {"head": self.git("rev-parse", "main"),
                                                                "reason": "Retain the original draft"}}
                result = checker.inspect(self.repo, self.policy)
                self.assertFalse(result["clean"])
                finding = next(item for item in result["findings"] if item["kind"] == "preserved_worktree_missing_registration")
                self.assertEqual(finding["directoryExists"], exists)
                if exists:
                    self.assertEqual((path / "draft.txt").read_text(), "keep original draft")

    def test_advisory_does_not_turn_review_into_pass(self):
        self.git("branch", "forgotten")
        report = self.root / "report.json"
        self.assertEqual(self.call("--advisory", "--report", str(report)).returncode, 0)
        self.assertFalse(json.loads(report.read_text())["clean"])
        self.assertEqual(self.call().returncode, 1)

    def test_wrong_repository_is_rejected(self):
        self.policy["gitCommonDir"] = str(self.root / "other.git")
        self.assertEqual(self.call().returncode, 2)

    def test_empty_retention_reason_is_rejected(self):
        self.policy["preservedWorktrees"] = {str(self.root / "old"): {"head": "a" * 40, "reason": " "}}
        self.assertEqual(self.call().returncode, 2)

    @unittest.skipUnless(os.name != "nt" and shutil.which("sh"), "POSIX Git hook smoke")
    def test_real_post_merge_hook_warns_and_keeps_existing_hook(self):
        self.git("switch", "-c", "topic")
        (self.repo / "new.txt").write_text("new\n")
        self.git("add", "new.txt")
        self.git("commit", "-m", "topic")
        self.git("switch", "main")
        self.policy_path.write_text(json.dumps(self.policy))
        import shlex
        hook = self.repo / ".git/hooks/post-merge"
        marker = self.root / "existing-hook-ran"
        report = self.root / "hook-report.json"
        command = " ".join(shlex.quote(str(x)) for x in [sys.executable, SCRIPT, "--repo", self.repo,
                           "--policy", self.policy_path, "--advisory", "--report", report])
        hook.write_text("#!/bin/sh\nprintf preserved > " + shlex.quote(str(marker)) + "\n" + command + "\n")
        hook.chmod(0o755)
        merged = subprocess.run(["git", "merge", "--ff-only", "topic"], cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        output = merged.stdout + merged.stderr
        self.assertIn("[git-cleanup] REVIEW", output)
        self.assertEqual(marker.read_text(), "preserved")
        self.assertFalse(json.loads(report.read_text())["clean"])
        self.assertEqual((self.repo / "new.txt").read_text(), "new\n")
        self.git("branch", "-d", "topic")
        self.assertEqual(self.call().returncode, 0)


if __name__ == "__main__":
    unittest.main()
