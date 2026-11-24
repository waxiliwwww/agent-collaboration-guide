"""Reject stale Git registrations without changing either directory."""
import importlib.util
import os
from pathlib import Path
import subprocess
import unittest

import test_git_cleanup as fixtures

if os.environ.get('BASELINE_CHECKER'):
    path = Path(os.environ['BASELINE_CHECKER'])
    spec = importlib.util.spec_from_file_location('baseline_checker', path)
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
else:
    import check_git_cleanup as checker


class WorktreeIdentityTests(unittest.TestCase):
    setUp = fixtures.CleanupTests.setUp
    git = fixtures.CleanupTests.git
    detached_tree = fixtures.CleanupTests.detached_tree
    def test_preserved_path_replaced_by_other_repository(self):
        tree = self.detached_tree()
        head = self.git('rev-parse', 'HEAD', cwd=tree)
        self.policy['preservedWorktrees'] = {str(tree): {'head': head, 'reason': 'Keep the unfinished draft'}}
        backup = self.root / 'original files retained'
        tree.rename(backup)
        tree.mkdir()
        self.git('init', '-b', 'other', cwd=tree)
        (tree / 'other.txt').write_text('unrelated data\n')
        result = checker.inspect(self.repo, self.policy)
        self.assertFalse(result['clean'])
        self.assertIn('worktree_identity_mismatch', {f['kind'] for f in result['findings']})
        self.assertEqual((tree / 'other.txt').read_text(), 'unrelated data\n')
        self.assertEqual((backup / 'draft.txt').read_text(), 'unfinished material\n')

    def test_existing_preserved_directory_without_git_is_reported(self):
        tree = self.detached_tree()
        self.policy['preservedWorktrees'] = {str(tree): {'head': self.git('rev-parse', 'HEAD', cwd=tree), 'reason': 'Keep draft'}}
        (tree / '.git').unlink()
        result = checker.inspect(self.repo, self.policy)
        self.assertFalse(result['clean'])
        self.assertIn('unreadable_worktree', {f['kind'] for f in result['findings']})
        self.assertEqual((tree / 'draft.txt').read_text(), 'unfinished material\n')

    def test_preserved_path_falling_back_to_parent_repository_is_rejected(self):
        tree = self.repo / 'retained child'
        self.git('worktree', 'add', '--detach', str(tree), 'main')
        self.policy['preservedWorktrees'] = {str(tree): {'head': self.git('rev-parse', 'HEAD', cwd=tree), 'reason': 'Keep child'}}
        (tree / '.git').unlink()
        result = checker.inspect(self.repo, self.policy)
        self.assertFalse(result['clean'])
        self.assertIn('worktree_identity_mismatch', {f['kind'] for f in result['findings']})


if __name__ == '__main__':
    unittest.main()
