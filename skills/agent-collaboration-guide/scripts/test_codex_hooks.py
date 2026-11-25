"""Lifecycle behavior against actual isolated files and Git repositories."""
import importlib.util
import json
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
        self.assertIn('检查下载', self.call('UserPromptSubmit')['hookSpecificOutput']['additionalContext'])

    def test_outside_write_is_denied_without_touching_files(self):
        target = self.root / 'other.txt'; target.write_text('keep me')
        response = self.call('PreToolUse', tool_name='apply_patch', tool_input={'command': '*** Update File: ' + str(target)})
        self.assertEqual(response['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertEqual(target.read_text(), 'keep me')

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

    def test_resource_checker_is_actually_called_and_unrelated_findings_do_not_loop(self):
        repo = self.repository('checked repo'); actual = hooks.identity(repo, self.policy)
        self.call('SessionStart'); self.state['bindings'].append({'path': str(repo), 'identity': actual, 'owned': False})
        marker = self.root / 'executed.txt'
        checker = self.root / 'checker.py'; checker.write_text('from pathlib import Path\nPath(' + repr(str(marker)) + ').write_text("called")\nprint("unrelated active task")\nraise SystemExit(1)\n')
        self.policy['resourceChecks'] = [{'repository': str(repo), 'gitCommonDir': actual['common'], 'command': [sys.executable, str(checker)]}]
        result = self.call('Stop', last_assistant_message='本次只读检查已结束。')
        self.assertEqual(marker.read_text(), 'called'); self.assertNotIn('decision', result)
        self.assertEqual(self.state['lastStop']['resourceChecks'][0]['exitCode'], 1)


if __name__ == '__main__': unittest.main()
