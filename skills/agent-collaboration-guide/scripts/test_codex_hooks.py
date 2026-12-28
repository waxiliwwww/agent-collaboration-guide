"""Lifecycle behavior against actual isolated files and Git repositories."""
import importlib.util
import json
import os
from unittest import mock
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name('codex_hooks.py')
spec = importlib.util.spec_from_file_location('lifecycle', SCRIPT)
hooks = importlib.util.module_from_spec(spec); spec.loader.exec_module(hooks)


class HookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='collaboration-hooks-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.cwd = self.root / 'task with spaces'; self.cwd.mkdir()
        (self.cwd / 'outputs').mkdir()
        self.preferences = self.root / 'preferences.md'; self.preferences.write_text('白话，先给结论', encoding='utf8')
        self.policy = {'contextFiles': [str(self.preferences)], 'stateDir': str(self.root / 'state'), 'wslDistribution': 'Test'}
        self.policy_path = self.root / 'policy.json'; self.policy_path.write_text(json.dumps(self.policy))
        self.state = {}

    def event(self, name, **values):
        return {'session_id': 'session-one', 'turn_id': 'turn-one', 'cwd': str(self.cwd), 'hook_event_name': name, **values}

    def call(self, name, **values):
        return hooks.dispatch(self.event(name, **values), self.policy, self.state, self.policy_path)

    def git(self, repo, *args):
        return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.DEVNULL).decode().strip()

    def repository(self, name):
        repo = self.root / name; repo.mkdir()
        self.git(repo, 'init', '-b', 'main'); self.git(repo, 'config', 'user.email', 'hooks@example.test')
        self.git(repo, 'config', 'user.name', 'Hook tests')
        (repo / 'file.txt').write_text('original\n'); self.git(repo, 'add', 'file.txt'); self.git(repo, 'commit', '-m', 'baseline')
        return repo

    def test_early_external_bind_preserves_default_cwd(self):
        external = self.root / 'external'; external.mkdir()
        subprocess.run([sys.executable, str(SCRIPT), '--policy', str(self.policy_path),
                        'bind', '--session', 'session-one', '--root', str(external)],
                       check=True, stdout=subprocess.PIPE)
        state_file = next(Path(self.policy['stateDir']).glob('*.json'))
        self.state = json.loads(state_file.read_text(encoding='utf8'))
        self.call('UserPromptSubmit')
        for folder in [self.cwd, external]:
            response = self.call('PreToolUse', tool_name='apply_patch',
                                 tool_input={'command': '*** Add File: ' + str(folder / 'result.txt')})
            self.assertEqual(response, {})
        outside = self.root / 'unregistered.txt'
        response = self.call('PreToolUse', tool_name='apply_patch',
                             tool_input={'command': '*** Add File: ' + str(outside)})
        self.assertEqual(response['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_early_bind_does_not_replace_existing_repo_identity(self):
        repo = self.repository('early-repo'); self.cwd = repo
        original = hooks.identity(repo, self.policy)
        self.state = {'bindings': [{'path': str(repo), 'identity': original, 'owned': True}]}
        self.git(repo, 'switch', '-c', 'changed-before-first-event')
        self.call('UserPromptSubmit')
        response = self.call('PreToolUse', tool_name='apply_patch',
                             tool_input={'command': '*** Update File: ' + str(repo / 'file.txt')})
        self.assertEqual(response['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertEqual(len(self.state['bindings']), 1)
        self.assertTrue(self.state['bindings'][0]['owned'])

    def test_later_cwd_change_is_not_implicitly_registered(self):
        self.call('SessionStart')
        external = self.root / 'later'; external.mkdir(); self.cwd = external
        self.call('UserPromptSubmit')
        response = self.call('PreToolUse', tool_name='apply_patch',
                             tool_input={'command': '*** Add File: ' + str(external / 'result.txt')})
        self.assertEqual(response['hookSpecificOutput']['permissionDecision'], 'deny')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows drive paths require a Windows host')
    def test_existing_windows_image_spellings_do_not_trigger_false_missing(self):
        image = self.cwd / '原图 with spaces.png'; image.write_bytes(b'preserve original image')
        spellings = [image.as_posix(), '/' + image.as_posix(), image.as_uri(),
                     ('/' + image.as_posix()).replace(' ', '%20')]
        for spelling in spellings:
            with self.subTest(spelling=spelling):
                self.assertEqual(hooks.native(spelling, self.policy), image.resolve())
                self.assertEqual(self.call('Stop', last_assistant_message='![image](<' + spelling + '>)'), {})
        artifact = self.cwd / 'outputs/report.html'
        artifact.write_text('<img src="/' + image.as_posix() + '">', encoding='utf8')
        self.assertEqual(hooks.check_artifact(artifact, self.policy), ([], []))
        self.assertEqual(image.read_bytes(), b'preserve original image')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows drive paths require a Windows host')
    def test_missing_slash_prefixed_drive_image_is_still_reported_at_real_path(self):
        missing = self.cwd / 'really missing.png'
        response = self.call('Stop', last_assistant_message='![image](</' + missing.as_posix() + '>)')
        self.assertEqual(response['decision'], 'block')
        self.assertIn(str(missing), response['reason'])
        self.assertNotIn('wsl.localhost', response['reason'])
        self.assertFalse(missing.exists())

    def test_start_loads_real_preferences_and_task_updates(self):
        (self.cwd / 'work').mkdir(); task = self.cwd / 'work/task.md'; task.write_text('当前任务：保存交付文件', encoding='utf8')
        response = self.call('SessionStart')
        text = response['hookSpecificOutput']['additionalContext']
        self.assertIn('白话', text); self.assertIn('保存交付文件', text)
        self.assertEqual(self.call('UserPromptSubmit'), {})
        task.write_text('当前任务：检查下载', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('检查下载', text)
        self.assertNotIn('白话', text)
        self.assertNotIn('--session', text)
        self.assertEqual(self.call('UserPromptSubmit'), {})

    def test_preference_update_sends_only_that_source(self):
        (self.cwd / 'work').mkdir()
        (self.cwd / 'work/task.md').write_text('UNCHANGED_TASK', encoding='utf8')
        other = self.root / 'other-preferences.md'
        other.write_text('UNCHANGED_PREFERENCE', encoding='utf8')
        self.policy['contextFiles'].append(str(other))
        self.call('SessionStart')
        self.preferences.write_text('UPDATED_PREFERENCE', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('UPDATED_PREFERENCE', text)
        self.assertIn(str(self.preferences), text)
        self.assertNotIn('UNCHANGED_PREFERENCE', text)
        self.assertNotIn('UNCHANGED_TASK', text)
        self.assertNotIn(str(other), text)
        self.assertEqual(self.call('UserPromptSubmit'), {})

    def test_preference_source_move_and_removal_are_visible_even_with_identical_text(self):
        self.call('SessionStart')
        moved = self.root / 'moved-preferences.md'
        self.preferences.rename(moved)
        self.policy['contextFiles'] = [str(moved)]
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn(str(self.preferences), text)
        self.assertIn(str(moved), text)
        self.assertIn('已从 contextFiles 移除', text)
        self.assertIn('白话', text)
        self.policy['contextFiles'] = []
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn(str(moved), text)
        self.assertIn('不再沿用', text)
        self.assertNotIn('白话', text)
        self.assertEqual(self.call('UserPromptSubmit'), {})

    def test_empty_or_missing_preference_does_not_retain_old_body_or_hide_task_updates(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task.md'
        task.write_text('TASK_ONE', encoding='utf8')
        other = self.root / 'other.md'
        other.write_text('OTHER_ONE', encoding='utf8')
        self.policy['contextFiles'].append(str(other))
        self.call('SessionStart')
        self.preferences.write_text('', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('该来源现为空', text)
        self.assertNotIn('白话', text)
        self.assertNotIn('TASK_ONE', text)
        self.preferences.unlink()
        task.write_text('TASK_TWO', encoding='utf8')
        other.write_text('OTHER_TWO', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('该来源不可读取', text)
        self.assertIn('TASK_TWO', text)
        self.assertIn('OTHER_TWO', text)
        self.assertNotIn('TASK_ONE', text)
        self.assertIn('不等于取消任务或撤销用户明确授权', text)
        self.assertEqual(self.call('UserPromptSubmit'), {})
        self.preferences.write_text('RESTORED_PREFERENCE', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('RESTORED_PREFERENCE', text)
        self.assertNotIn('TASK_TWO', text)

    def test_invalid_preference_encoding_and_path_do_not_hide_other_sources(self):
        (self.cwd / 'work').mkdir()
        (self.cwd / 'work/task.md').write_text('READABLE_TASK', encoding='utf8')
        self.preferences.write_bytes(b'\xff')
        self.policy['contextFiles'].append('C:invalid-relative-preference')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('READABLE_TASK', text)
        self.assertIn('该来源不可读取', text)
        self.assertIn('C:invalid-relative-preference', text)
        self.assertEqual(self.call('UserPromptSubmit'), {})

    def test_task_empty_removed_or_replaced_invalidates_previously_injected_record(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task.md'
        task.write_text('OLD_TASK_DECISION', encoding='utf8')
        self.call('SessionStart')
        task.write_text('\ufeff\n  ', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('任务记录现为空', text)
        self.assertIn('替换此前由钩子带入的任务资料', text)
        self.assertNotIn('OLD_TASK_DECISION', text)
        self.assertNotIn('白话', text)
        task.unlink()
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('当前未取得任务记录', text)
        self.assertIn('不再提供此前记录中的资料', text)
        self.assertEqual(self.call('UserPromptSubmit'), {})
        replacement = self.cwd / 'work/task-state.md'
        replacement.write_text('NEW_TASK_DECISION', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('NEW_TASK_DECISION', text)
        self.assertIn('替换此前由钩子带入的任务资料', text)
        self.assertNotIn('OLD_TASK_DECISION', text)

    def test_task_path_change_with_identical_text_and_ambiguity_are_visible(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task.md'
        task.write_text('TASK_DECISION', encoding='utf8')
        self.call('SessionStart')
        moved = self.cwd / 'work/task-state.md'
        task.rename(moved)
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn(str(moved), text)
        self.assertIn('TASK_DECISION', text)
        task.write_text('OTHER_TASK_DECISION', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('发现多份任务记录', text)
        self.assertIn('替换此前由钩子带入的任务资料', text)
        self.assertNotIn('TASK_DECISION', text)
        self.assertNotIn('白话', text)

    def test_unreadable_task_does_not_hide_preference_changes(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task.md'
        task.write_text('TASK_DECISION', encoding='utf8')
        self.state['bindings'] = [{'path': str(self.cwd), 'identity': None, 'taskRecord': str(task)}]
        self.call('SessionStart')
        task.write_bytes(b'\xff')
        self.preferences.write_text('PREFERENCE_UPDATE', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('任务记录不可读取', text)
        self.assertIn('PREFERENCE_UPDATE', text)
        self.assertNotIn('TASK_DECISION', text)
        self.assertEqual(self.call('UserPromptSubmit'), {})

    def test_task_discovery_path_errors_do_not_hide_preference_changes(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task.md'
        task.write_text('OLD_TASK_DECISION', encoding='utf8')
        self.call('SessionStart')
        for method in ('resolve', 'is_file'):
            with self.subTest(method=method):
                self.preferences.write_text('UPDATED_' + method, encoding='utf8')
                original = getattr(Path, method)
                def with_failure(path, *args, **kwargs):
                    if path == task:
                        raise OSError('inaccessible task path')
                    return original(path, *args, **kwargs)
                with mock.patch.object(Path, method, with_failure):
                    text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
                    self.assertIn('UPDATED_' + method, text)
                    self.assertIn('任务资料位置无法读取', text)
                    self.assertIn('替换此前由钩子带入的任务资料', text)
                    self.assertNotIn('OLD_TASK_DECISION', text)
                    self.assertEqual(self.call('UserPromptSubmit'), {})
                self.call('UserPromptSubmit')

    def test_registered_task_path_resolution_errors_do_not_hide_preferences(self):
        external = self.root / 'registered-task'
        external.mkdir()
        task = external / 'task.md'
        task.write_text('REGISTERED_TASK_DECISION', encoding='utf8')
        self.state['bindings'] = [{'path': str(external), 'identity': None, 'taskRecord': str(task)}]
        self.call('SessionStart')
        native = hooks.native
        for value in (external, task):
            with self.subTest(value=str(value)):
                self.preferences.write_text('PREFERENCE_' + value.name, encoding='utf8')
                def with_failure(path, policy):
                    if str(path) == str(value):
                        raise ValueError('cannot resolve registered task location')
                    return native(path, policy)
                with mock.patch.object(hooks, 'native', with_failure):
                    text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
                    self.assertIn('PREFERENCE_' + value.name, text)
                    self.assertIn('任务资料位置无法读取', text)
                    self.assertNotIn('REGISTERED_TASK_DECISION', text)
                    self.assertEqual(self.call('UserPromptSubmit'), {})
                self.call('UserPromptSubmit')

    def test_reordering_unchanged_preference_sources_does_not_invent_precedence(self):
        other = self.root / 'other-preferences.md'
        other.write_text('OTHER_PREFERENCE', encoding='utf8')
        self.policy['contextFiles'].append(str(other))
        self.call('SessionStart')
        self.policy['contextFiles'].reverse()
        self.assertEqual(self.call('UserPromptSubmit'), {})

    def test_resume_and_compaction_refresh_unchanged_context(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task.md'
        task.write_text('RECOVER_TASK', encoding='utf8')
        self.call('UserPromptSubmit')
        self.assertEqual(self.call('UserPromptSubmit'), {})
        for source in ('resume', 'compact'):
            with self.subTest(source=source):
                self.state = json.loads(json.dumps(self.state))
                text = self.call('SessionStart', source=source)['hookSpecificOutput']['additionalContext']
                self.assertIn('白话', text)
                self.assertIn('RECOVER_TASK', text)
                self.assertIn('--session', text)
                self.assertEqual(self.call('UserPromptSubmit'), {})

    def test_legacy_state_refreshes_once_without_resetting_bindings(self):
        self.call('SessionStart')
        self.state.pop('contextSources')
        self.state['contextHash'] = 'legacy-combined-fingerprint'
        bindings = json.loads(json.dumps(self.state['bindings']))
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('完整刷新', text)
        self.assertIn('白话', text)
        self.assertIn('--session', text)
        self.assertEqual(self.state['bindings'], bindings)
        self.assertNotIn('contextHash', self.state)
        self.assertEqual(self.call('UserPromptSubmit'), {})

    def test_incremental_context_and_read_failures_work_across_hook_processes(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task.md'
        task.write_text('PERSISTED_TASK_ONE', encoding='utf8')
        command = [sys.executable, str(SCRIPT), '--policy', str(self.policy_path)]
        def invoke(name):
            result = subprocess.run(command, input=json.dumps(self.event(name)),
                                    capture_output=True, text=True, encoding='utf8', check=True)
            return json.loads(result.stdout)
        self.assertIn('白话', invoke('SessionStart')['hookSpecificOutput']['additionalContext'])
        self.assertEqual(invoke('UserPromptSubmit'), {})
        task.write_text('PERSISTED_TASK_TWO', encoding='utf8')
        text = invoke('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('PERSISTED_TASK_TWO', text)
        self.assertNotIn('白话', text)
        self.preferences.unlink()
        task.write_text('PERSISTED_TASK_THREE', encoding='utf8')
        text = invoke('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('该来源不可读取', text)
        self.assertIn('PERSISTED_TASK_THREE', text)
        self.assertEqual(invoke('UserPromptSubmit'), {})
        state_file = next(Path(self.policy['stateDir']).glob('*.json'))
        saved = state_file.read_text(encoding='utf8')
        self.assertNotIn('PERSISTED_TASK_THREE', saved)
        self.assertNotIn('白话', saved)

    def test_outside_write_is_denied_without_touching_files(self):
        target = self.root / 'other.txt'; target.write_text('keep me')
        response = self.call('PreToolUse', tool_name='apply_patch', tool_input={'command': '*** Update File: ' + str(target)})
        self.assertEqual(response['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertEqual(target.read_text(), 'keep me')

    def test_existing_nondefault_task_record_is_recovered_without_scanning(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task-state.md'
        task.write_text('继续既定目标，不重开审批', encoding='utf8')
        unrelated = self.cwd / 'nested/work'
        unrelated.mkdir(parents=True)
        (unrelated / 'task.md').write_text('其他任务秘密', encoding='utf8')
        text = self.call('SessionStart')['hookSpecificOutput']['additionalContext']
        self.assertIn('继续既定目标', text)
        self.assertNotIn('其他任务秘密', text)
        self.assertEqual(self.call('UserPromptSubmit'), {})
        task.write_text('下一步核对实际成果', encoding='utf8')
        self.assertIn('核对实际成果', self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext'])

    def test_ambiguous_records_require_selection_and_explicit_record_wins(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task.md'
        task.write_text('DEFAULT_PRIVATE_TEXT', encoding='utf8')
        selected = self.cwd / 'work/task-notes.md'
        selected.write_text('SELECTED_PRIVATE_TEXT', encoding='utf8')
        text = self.call('SessionStart')['hookSpecificOutput']['additionalContext']
        self.assertIn('发现多份任务记录', text)
        self.assertNotIn('DEFAULT_PRIVATE_TEXT', text)
        self.assertNotIn('SELECTED_PRIVATE_TEXT', text)
        self.state['bindings'][0]['taskRecord'] = str(selected)
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('SELECTED_PRIVATE_TEXT', text)
        self.assertNotIn('DEFAULT_PRIVATE_TEXT', text)
        selected.unlink()
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('任务记录不可读取', text)
        self.assertNotIn('DEFAULT_PRIVATE_TEXT', text)

    def test_automatic_record_rejects_linked_external_folder_or_file(self):
        outside = self.root / 'private-material'
        outside.mkdir()
        external_record = outside / 'task-state.md'
        external_record.write_text('EXTERNAL_PRIVATE_MATERIAL', encoding='utf8')
        work = self.cwd / 'work'
        try:
            work.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest('Host cannot create symlinks')
        text = self.call('SessionStart')['hookSpecificOutput']['additionalContext']
        self.assertNotIn('EXTERNAL_PRIVATE_MATERIAL', text)
        work.unlink()
        work.mkdir()
        (work / 'task-state.md').symlink_to(external_record)
        text = self.call('SessionStart')['hookSpecificOutput']['additionalContext']
        self.assertNotIn('EXTERNAL_PRIVATE_MATERIAL', text)
        self.state['bindings'][0]['taskRecord'] = str(external_record)
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('EXTERNAL_PRIVATE_MATERIAL', text)
        self.assertNotIn('白话', text)
        self.assertLess(text.index('当前任务资料参考'), text.index('EXTERNAL_PRIVATE_MATERIAL'))

    def test_long_record_keeps_original_goal_and_latest_decision_and_detects_middle_edits(self):
        (self.cwd / 'work').mkdir()
        task = self.cwd / 'work/task.md'
        task.write_text('ORIGINAL_GOAL' + 'x' * 8000 + '\n验收要求保留\n' + 'x' * 8000 + 'LATEST_DECISION', encoding='utf8')
        text = self.call('SessionStart')['hookSpecificOutput']['additionalContext']
        self.assertIn('ORIGINAL_GOAL', text)
        self.assertIn('LATEST_DECISION', text)
        self.assertIn('中间内容省略', text)
        self.assertIn('验收要求保留', text)
        self.assertEqual(self.call('UserPromptSubmit'), {})
        task.write_text('ORIGINAL_GOAL' + 'x' * 8000 + 'middle changed' + 'x' * 8000 + 'LATEST_DECISION', encoding='utf8')
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('任务记录参考', text)
        self.assertNotIn('白话', text)

    def test_skill_and_explicit_topic_changes_notify_once_without_loading_body(self):
        skill = self.root / 'skill'
        (skill / 'scripts').mkdir(parents=True)
        entry = skill / 'SKILL.md'
        entry.write_text('version one', encoding='utf8')
        topic = self.root / 'topic.md'
        topic.write_text('PRIVATE_TOPIC_BODY', encoding='utf8')
        self.policy['watchFiles'] = [str(topic)]
        with mock.patch.object(hooks, '__file__', str(skill / 'scripts/codex_hooks.py')):
            self.call('SessionStart')
            self.assertEqual(self.call('UserPromptSubmit'), {})
            entry.write_text('version two', encoding='utf8')
            text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
            self.assertIn(str(entry), text)
            self.assertNotIn(str(topic), text)
            self.assertNotIn('白话', text)
            self.assertEqual(self.call('UserPromptSubmit'), {})
            topic.write_text('UPDATED_PRIVATE_TOPIC_BODY', encoding='utf8')
            text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
            self.assertIn(str(topic), text)
            self.assertNotIn('UPDATED_PRIVATE_TOPIC_BODY', text)

    def test_unreadable_guidance_does_not_hide_context_updates(self):
        topic = self.root / 'topic.md'
        topic.write_text('PRIVATE_TOPIC_BODY', encoding='utf8')
        self.policy['watchFiles'] = [str(topic)]
        self.call('SessionStart')
        self.preferences.write_text('PREFERENCE_STILL_UPDATES', encoding='utf8')
        read_bytes = Path.read_bytes
        def with_failure(path):
            if path == topic:
                raise PermissionError('blocked topic')
            return read_bytes(path)
        with mock.patch.object(Path, 'read_bytes', with_failure):
            text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
            self.assertIn('PREFERENCE_STILL_UPDATES', text)
            self.assertIn(str(topic), text)
            self.assertIn('本次不可读取', text)
            self.assertNotIn('PRIVATE_TOPIC_BODY', text)
            self.assertEqual(self.call('UserPromptSubmit'), {})

    def test_offline_binding_is_not_probed_for_current_task(self):
        self.call('SessionStart')
        task = self.cwd / 'current.md'
        task.write_text('CURRENT_ONLY', encoding='utf8')
        self.state['bindings'][0]['taskRecord'] = str(task)
        old = self.root / 'offline'
        stale = {'path': str(old), 'taskRecord': str(old / 'old.md'),
                 'identity': {'root': str(old), 'common': str(old / '.git')}}
        self.state['bindings'].append(stale)
        resolve = Path.resolve
        def guarded(path, *args, **kwargs):
            if old == path or old in path.parents:
                self.fail('probed offline directory')
            return resolve(path, *args, **kwargs)
        with mock.patch.object(Path, 'resolve', guarded):
            self.assertEqual(hooks.normalize_state_paths(self.state, self.policy), [])
            self.assertIn('CURRENT_ONLY', str(self.call('UserPromptSubmit')))
            self.assertEqual(self.call('PostToolUse'), {})
            self.assertIn(stale, self.state['bindings'])

    def test_unmappable_binding_is_deferred_intact(self):
        self.call('SessionStart')
        old = {'path': 'foreign', 'identity': None}
        self.state['bindings'].append(old)
        with mock.patch.object(hooks, 'native', side_effect=OSError(1326, 'offline')):
            self.assertEqual(hooks.normalize_state_paths(self.state, self.policy), [old])
        self.assertEqual([b['path'] for b in self.state['bindings']], [str(self.cwd)])

    def test_record_uses_most_specific_current_binding_or_reports_ambiguity(self):
        self.call('SessionStart')
        current = self.cwd / 'consensus.md'
        current.write_text('CURRENT_TASK', encoding='utf8')
        other = self.root / 'other'
        other.mkdir()
        other_record = other / 'consensus.md'
        other_record.write_text('OTHER_TASK', encoding='utf8')
        self.state['bindings'][0]['taskRecord'] = str(current)
        self.state['bindings'].append({'path': str(other), 'identity': None, 'taskRecord': str(other_record)})
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('CURRENT_TASK', text)
        self.assertNotIn('OTHER_TASK', text)
        self.cwd = self.root
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('多份任务记录', text)
        self.assertNotIn('CURRENT_TASK', text)
        self.assertNotIn('OTHER_TASK', text)

    def test_rebinding_root_preserves_task_record(self):
        task = self.cwd / 'existing-consensus.md'
        task.write_text('KEEP_REGISTERED_CONSENSUS', encoding='utf8')
        command = [sys.executable, str(SCRIPT), '--policy', str(self.policy_path),
                   'bind', '--session', 'session-one', '--root', str(self.cwd)]
        subprocess.run(command + ['--task-record', str(task)], check=True, stdout=subprocess.PIPE)
        subprocess.run(command, check=True, stdout=subprocess.PIPE)
        state_file = next(Path(self.policy['stateDir']).glob('*.json'))
        self.state = json.loads(state_file.read_text(encoding='utf8'))
        text = self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext']
        self.assertIn('KEEP_REGISTERED_CONSENSUS', text)

    def test_registered_repo_allows_commits_but_rejects_branch_drift(self):
        repo = self.repository('repo')
        self.call('SessionStart')
        self.state['bindings'].append({'path': str(repo), 'identity': hooks.identity(repo, self.policy), 'owned': True})
        patch = {'tool_name': 'apply_patch', 'tool_input': {'command': '*** Update File: ' + str(repo / 'file.txt')}}
        self.assertEqual(self.call('PreToolUse', **patch), {})
        (repo / 'file.txt').write_text('new\n'); self.git(repo, 'commit', '-am', 'normal commit')
        self.assertEqual(self.call('PreToolUse', **patch), {})
        self.git(repo, 'switch', '-c', 'another-task')
        self.assertEqual(self.call('PreToolUse', **patch)['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_move_destination_is_checked(self):
        patch = '*** Update File: ' + str(self.cwd / 'file.txt') + '\n*** Move to: ' + str(self.root / 'other/file.txt')
        self.assertEqual(self.call('PreToolUse', tool_name='apply_patch', tool_input={'command': patch})['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_symlink_escape_is_not_an_allowed_child(self):
        outside = self.root / 'outside'; outside.mkdir()
        link = self.cwd / 'link'
        try: link.symlink_to(outside, target_is_directory=True)
        except OSError: self.skipTest('Host cannot create symlinks')
        response = self.call('PreToolUse', tool_name='apply_patch', tool_input={'command': '*** Add File: ' + str(link / 'file.txt')})
        self.assertEqual(response['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_post_checks_new_html_without_hiding_original_result(self):
        self.call('SessionStart')
        target = self.cwd / 'outputs/report.html'; target.write_text('<img src="missing.png">')
        response = self.call('PostToolUse', tool_name='Bash', tool_input={'command': 'create report'}, tool_response={'exit_code': 0})
        self.assertIn('missing.png', response['hookSpecificOutput']['additionalContext'])
        self.assertNotIn('decision', response)
        self.assertTrue(target.exists())

    def test_plain_answer_is_not_forced_to_produce_files(self):
        self.assertEqual(self.call('Stop', last_assistant_message='这句话的意思是：已经保存。'), {})

    def test_existing_directory_link_does_not_trigger_false_missing_file(self):
        response = self.call('Stop', last_assistant_message='[仓库](<' + str(self.cwd) + '>)')
        self.assertEqual(response, {})

    def test_html_resource_query_is_not_part_of_local_filename(self):
        (self.cwd / 'outputs/image.png').write_bytes(b'local picture')
        path = self.cwd / 'outputs/report.html'; path.write_text('<img src="image.png?v=1">')
        self.assertEqual(hooks.check_artifact(path, self.policy), ([], []))

    def test_broken_anchor_is_reported_even_when_document_has_no_ids(self):
        path = self.cwd / 'outputs/report.html'; path.write_text('<a href="#missing">section</a>')
        errors, _ = hooks.check_artifact(path, self.policy)
        self.assertTrue(errors); self.assertIn('#missing', errors[0])

    def test_missing_delivery_continues_only_once_then_fix_passes(self):
        target = self.cwd / 'outputs/final with spaces.html'
        message = '[打开](<' + str(target) + '>)'
        first = self.call('Stop', last_assistant_message=message)
        self.assertEqual(first['decision'], 'block')
        second = self.call('Stop', last_assistant_message=message, stop_hook_active=False)
        self.assertNotIn('decision', second); self.assertIn('systemMessage', second)
        target.write_text('<h1>complete</h1>')
        self.assertEqual(self.call('Stop', last_assistant_message=message, stop_hook_active=True), {})

    def test_existing_continuation_never_loops(self):
        response = self.call('Stop', last_assistant_message='[missing](' + str(self.cwd / 'gone.txt') + ')', stop_hook_active=True)
        self.assertNotIn('decision', response)

    def test_readonly_shell_is_not_blocked_due_to_unknown_folder(self):
        self.assertEqual(self.call('PreToolUse', tool_name='Bash', tool_input={'command': 'pwd', 'cwd': str(self.root)}), {})

    def test_remote_html_dependency_is_reported_without_fetch(self):
        path = self.cwd / 'outputs/remote.html'; path.write_text('<script src="https://example.invalid/a.js"></script>')
        errors, warnings = hooks.check_artifact(path, self.policy)
        self.assertEqual(errors, []); self.assertTrue(warnings)

    def test_bind_uses_actual_repo_and_stdin_handler_persists_state(self):
        repo = self.repository('binding repo')
        run = subprocess.run([sys.executable, str(SCRIPT), '--policy', str(self.policy_path), 'bind', '--session', 'session-one', '--root', str(repo)], capture_output=True, text=True, encoding='utf8', check=True)
        self.assertEqual(json.loads(run.stdout)['registered']['identity']['branch'], 'main')
        event = self.event('PreToolUse', tool_name='apply_patch', tool_input={'command': '*** Update File: ' + str(repo / 'file.txt')})
        response = subprocess.run([sys.executable, str(SCRIPT), '--policy', str(self.policy_path)], input=json.dumps(event), capture_output=True, text=True, encoding='utf8', check=True)
        self.assertEqual(json.loads(response.stdout), {})

    def test_stop_never_calls_repository_checker_even_with_owned_binding(self):
        repo = self.repository('checked repo')
        actual = hooks.identity(repo, self.policy)
        self.call('SessionStart')
        self.state['bindings'].append({'path': str(repo), 'identity': actual, 'owned': True})
        self.policy['resourceChecks'] = [{
            'repository': str(repo), 'gitCommonDir': actual['common'], 'command': ['old-repository-check'],
        }]
        with mock.patch.object(hooks.subprocess, 'run') as run:
            for turn, message in [('normal', '普通回复。'), ('progress', '目前做到这一步。')]:
                self.assertEqual(self.call('Stop', turn_id=turn, last_assistant_message=message), {})
            run.assert_not_called()

    def test_task_handoff_checks_only_selected_registered_git_resources(self):
        repo = self.repository('checked repo')
        task = self.root / 'owned tree'
        other = self.root / 'other tree'
        self.git(repo, 'worktree', 'add', '-b', 'task', str(task))
        self.git(repo, 'worktree', 'add', '-b', 'other', str(other))
        command = [sys.executable, str(SCRIPT), '--policy', str(self.policy_path)]

        def invoke(action, root, *options):
            result = subprocess.run(command + [action, '--session', 'session-one', '--root', str(root), *options],
                                    capture_output=True, text=True, encoding='utf8')
            return result.returncode, json.loads(result.stdout)

        self.assertEqual(invoke('bind', task, '--owned')[0], 0)
        self.assertEqual(invoke('bind', other, '--owned')[0], 0)
        status, report = invoke('check-task-resources', task)
        self.assertEqual(status, 1)
        self.assertEqual(report['checked'], [str(task)])
        self.assertEqual([item['kind'] for item in report['findings']], ['worktree_registered', 'branch_present'])
        self.assertEqual(report['findings'][1]['branch'], 'task')
        self.assertEqual(invoke('check-task-resources', repo)[0], 2)

        self.git(repo, 'worktree', 'remove', str(task))
        self.assertEqual([item['kind'] for item in invoke('check-task-resources', task)[1]['findings']],
                         ['branch_present'])
        self.git(repo, 'branch', '-d', 'task')
        self.git(repo, 'branch', 'task/elsewhere')
        self.assertEqual(invoke('check-task-resources', task), (0, {'checked': [str(task)], 'findings': []}))
        self.assertTrue(other.is_dir())
        self.assertEqual(self.git(repo, 'rev-parse', 'other'), self.git(repo, 'rev-parse', 'HEAD'))


class CrossPlatformPathTests(unittest.TestCase):
    @unittest.skipUnless(os.name != 'nt' and os.environ.get('WSL_DISTRO_NAME'), 'real WSL UNC storage')
    def test_file_uri_wsl_unc_reads_original_file(self):
        with tempfile.TemporaryDirectory(prefix='uri regression ') as folder:
            original = Path(folder) / 'original.txt'
            original.write_text('original file content', encoding='utf8')
            distro = os.environ['WSL_DISTRO_NAME']
            for host in ('wsl.localhost', 'wsl$'):
                uri = 'file://///' + host + '/' + distro + str(original).replace(' ', '%20')
                with self.subTest(uri=uri):
                    resolved = hooks.native(uri, {})
                    self.assertEqual(resolved, original.resolve())
                    self.assertEqual(resolved.read_text(encoding='utf8'), 'original file content')
            for authority in ('wsl.localhost/DefinitelyAnotherDistribution', 'network-server/share'):
                with self.subTest(authority=authority), self.assertRaises(ValueError):
                    hooks.native('file://///' + authority + str(original), {})
            self.assertEqual(list(Path(folder).iterdir()), [original])

    def test_drive_relative_path_is_rejected(self):
        with self.assertRaises(ValueError):
            hooks.native('C:relative-state', {})

    @unittest.skipIf(os.name == 'nt', 'POSIX conversion failure')
    def test_missing_converter_never_treats_windows_drive_as_relative(self):
        with mock.patch.object(hooks.subprocess, 'run', side_effect=FileNotFoundError('wslpath')):
            with self.assertRaises(ValueError):
                hooks.native(r'C:\Users\someone\state', {})

    @unittest.skipIf(os.name == 'nt', 'POSIX conversion failure')
    def test_relative_conversion_result_is_rejected(self):
        result = subprocess.CompletedProcess([], 0, stdout='C:/still-windows', stderr='')
        with mock.patch.object(hooks.subprocess, 'run', return_value=result):
            with self.assertRaises(ValueError):
                hooks.native(r'C:\Users\someone\state', {})

    @unittest.skipIf(os.name == 'nt', 'unmapped network UNC on POSIX')
    def test_unmapped_unc_is_rejected(self):
        with self.assertRaises(ValueError):
            hooks.native(r'\\network-server\share\state', {})

    @unittest.skipIf(os.name == 'nt', 'missing converter on POSIX')
    def test_conversion_failure_creates_no_project_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); task=root/'project';task.mkdir()
            policy=root/'policy.json'
            policy.write_text(json.dumps({'stateDir':r'C:\\Users\\someone\\state','contextFiles':[]}),encoding='utf8')
            result=subprocess.run([sys.executable,str(SCRIPT),'--policy',str(policy),'bind',
                                   '--session','no-converter','--root',str(task)],cwd=task,
                                   env={**os.environ,'PATH':''},capture_output=True,text=True,check=True)
            self.assertIn('systemMessage',json.loads(result.stdout))
            self.assertEqual(list(task.iterdir()),[])

    @unittest.skipUnless(os.name != 'nt' and os.environ.get('WSL_DISTRO_NAME'), 'real WSL path conversion')
    def test_wrong_wsl_distribution_is_rejected(self):
        with self.assertRaises(ValueError):
            hooks.native(r'\\wsl.localhost\DefinitelyAnotherDistribution\tmp\state', {})

    @unittest.skipUnless(os.name != 'nt' and os.environ.get('WSL_DISTRO_NAME'), 'real WSL command and storage')
    def test_windows_policy_and_saved_paths_use_the_real_location(self):
        with tempfile.TemporaryDirectory(dir=SCRIPT.parent, prefix='path regression ') as folder:
            root=Path(folder).resolve(); task=root/'task'; task.mkdir()
            preference=root/'preference.txt'; preference.write_text('CONTEXT_PATH_SENTINEL', encoding='utf8')
            record=root/'task-note.txt'; record.write_text('TASK_RECORD_SENTINEL', encoding='utf8')
            def windows(path):
                return subprocess.check_output(['wslpath','-w',str(path)],text=True).strip()
            state_dir=root/'state outside task'
            policy={'contextFiles':[windows(preference)],'stateDir':windows(state_dir),
                    'wslDistribution':os.environ['WSL_DISTRO_NAME']}
            policy_path=root/'policy.json'; policy_path.write_text(json.dumps(policy),encoding='utf8')
            command=[sys.executable,str(SCRIPT),'--policy',str(policy_path)]
            result=subprocess.run(command+['bind','--session','cross-platform','--root',windows(task),
                                          '--task-record',windows(record)],cwd=task,capture_output=True,text=True,check=True)
            self.assertIn('registered',json.loads(result.stdout))
            files=list(state_dir.glob('*.json'));self.assertEqual(len(files),1)
            state=json.loads(files[0].read_text(encoding='utf8'))
            # A prior Windows process may have stored Windows-spelled paths.
            state['bindings'][0]['path']=windows(task)
            state['bindings'][0]['taskRecord']=windows(record)
            files[0].write_text(json.dumps(state),encoding='utf8')
            command=[sys.executable,str(SCRIPT),'--policy',windows(policy_path)]
            event={'session_id':'cross-platform','turn_id':'one','cwd':windows(task),'hook_event_name':'UserPromptSubmit'}
            result=subprocess.run(command,input=json.dumps(event),cwd=task,capture_output=True,text=True,check=True)
            context=json.loads(result.stdout)['hookSpecificOutput']['additionalContext']
            self.assertIn('CONTEXT_PATH_SENTINEL',context);self.assertIn('TASK_RECORD_SENTINEL',context)
            self.assertEqual(list(task.iterdir()),[], 'no Windows-named state directory in the project')
            distro=os.environ['WSL_DISTRO_NAME']
            self.assertEqual(hooks.native('//'+'wsl.localhost/'+distro+str(task),policy),task)
            self.assertEqual(hooks.native('file:///' + windows(state_dir).replace('\\','/').replace(' ','%20'),policy),state_dir)


if __name__ == '__main__': unittest.main()
