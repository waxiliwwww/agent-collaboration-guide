"""Regression for compound checks, stale receipts and a valid outcome review."""
import importlib.util
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest


path = Path(__file__).resolve().parents[1] / 'skills/agent-collaboration-guide/scripts/codex_hooks.py'
spec = importlib.util.spec_from_file_location('hooks', path)
hooks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hooks)


class GoalReview(unittest.TestCase):
    def test_review_requires_fresh_output_and_returned_call(self):
        state = dict(lastEvent='PreToolUse', counts={'PostToolUse': 0})
        def run(**kw):
            args = dict(start=None, need=[], proof=[], cancel=None, hold=None, resume=False,
                        check=False, close=False, review=None, observed=None, ticket=None)
            return hooks.goal_command(state, SimpleNamespace(**{**args, **kw}))

        run(start='读者能离线查原件', need=['离线打开附件'])
        with self.assertRaises(ValueError):
            run(proof=[('1', '按钮在页面上')])
        run(proof=[('1', '附件已嵌入')], basis=[('1', '检查文档附件目录')])
        reply = dict(close=True, review='断网下载与原件一致', observed='读者能打开原件')
        self.assertEqual(run(**reply)[1], 1)
        self.assertEqual(run(**reply)[1], 1)
        ticket = run(check=True)[0]['ticket']
        self.assertEqual(run(ticket=ticket, **reply)[1], 1)
        state['counts']['PostToolUse'] += 1
        self.assertEqual(run(**reply)[1], 1)
        run(proof=[('1', '离线打开成功')], basis=[('1', '断网后打开副本中的附件')])
        self.assertEqual(run(ticket=ticket, **reply)[1], 1)
        current = run(check=True)[0]['ticket']
        state['counts']['PostToolUse'] += 1
        self.assertEqual(run(ticket=ticket, **reply)[1], 1)
        self.assertEqual(run(ticket=current, close=True, review='通过')[1], 1)
        self.assertTrue(run(ticket=current, **reply)[0]['ready'])
        self.assertEqual(state['lastGoal']['observed'], reply['observed'])
        self.assertEqual(run(resume=True)[0]['missing'], [1])

    def test_artifact_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first, second = root / 'first.txt', root / 'second.txt'
            first.write_bytes(b'v1')
            second.write_bytes(b'ok')
            state = {}

            def run(**kw):
                args = dict(start=None, need=[], proof=[], cancel=None, hold=None, resume=False,
                            check=False, close=False, review=None, observed=None, ticket=None)
                return hooks.goal_command(state, SimpleNamespace(**{**args, **kw}))[0]

            run(start='读者能使用正文和附件', need=['正文可读', '附件可用'])
            run(proof=[('1', '核对正文'), ('2', '附件可下载')],
                artifact=[('1', str(first)), ('2', str(second))])
            reply = dict(close=True, observed='能离线阅读', review='断网另存后核对过原文')
            self.assertNotIn('ticket', run(check=True))
            run(effect=[('2','met','读者离线打开了正文与原附件')], rethink='另存后还能读附录，保留交付方式')
            old = run(check=True)['ticket']
            t = first.stat().st_mtime_ns
            first.write_bytes(b'v2')
            os.utime(first, ns=(t,t))
            changed = run(ticket=old, **reply)
            self.assertEqual(changed['missing'], [1])
            self.assertFalse(changed['ready'])
            self.assertNotIn('reviewing', state['goal'])
            run(proof=[('1', '核对修改稿')])
            second.unlink()
            self.assertEqual(run(check=True)['missing'], [2])
            second.write_bytes(b'new')
            run(proof=[('2', '新附件下载正常')])
            run(effect=[('2','met','读者从修改稿取回新附件')])
            ticket = run(check=True)['ticket']
            self.assertFalse(run(ticket=old, **reply)['ready'])
            first.read_bytes()
            second.touch()
            (root / 'notes.txt').write_bytes(b'unrelated')
            self.assertTrue(run(ticket=ticket, **reply)['ready'])

    def test_output_change_via_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / 'outputs'
            out.mkdir()
            target = out / 'result.txt'
            state = {'session': 'test', 'bindings': [], 'artifactStats': {}}

            def post():
                return hooks.dispatch(dict(cwd=tmp, session_id='test', hook_event_name='PostToolUse',
                                           tool_name='Bash', tool_input={}), {}, state, root/'policy')

            def run(**kw):
                params = dict(start=None, need=[], proof=[], hold=None, cancel=None,
                              resume=False, check=False, close=False)
                return hooks.goal_command(state, SimpleNamespace(**{**params, **kw}))[0]

            run(start='交付可读文件', need=['读回核对'])
            target.write_bytes(b'one')
            post()
            run(proof=[('1', '读回成功')], artifact=[('1', str(target))])
            run(check=True)
            (out/'other.txt').write_bytes(b'x')
            post()
            self.assertIn('reviewing', state['goal'])
            target.write_bytes(b'changed')
            self.assertIn('作废', str(post()))
            self.assertNotIn('reviewing', state['goal'])
            self.assertEqual(run(check=True)['missing'], [1])

    def test_follow_up_rearms_once_but_respects_wait_and_pause(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = dict(outcome='离线取回原件', needs=['打开附件'], proof={})
            state = dict(goal=g, bindings=[], session='s')
            def event(name, n, **kw):
                return hooks.dispatch(dict(hook_event_name=name, cwd=tmp, session_id='s',
                                           turn_id=str(n), **kw), {'contextFiles': []},
                                      state, Path(tmp)/'policy').get('decision')
            self.assertEqual(event('Stop', 1), 'block')
            self.assertIsNone(event('Stop', 1, stop_hook_active=True))
            event('UserPromptSubmit', 2, prompt='继续')
            self.assertEqual(event('Stop', 2), 'block')
            self.assertIsNone(event('Stop', 2))
            event('UserPromptSubmit', 3, prompt='停止操作电脑')
            self.assertIsNone(event('Stop', 3))
            g['hold'] = '缺授权'
            event('UserPromptSubmit', 4, prompt='继续')
            self.assertIsNone(event('Stop', 4))

    def test_measurable_result_cannot_be_replaced_with_text(self):
        import argparse
        state = {}
        parser = argparse.ArgumentParser()
        hooks.add_arguments(parser)
        def run(*args):
            return hooks.goal_command(state, parser.parse_args(args))[0]
        with tempfile.TemporaryDirectory() as tmp:
            result = Path(tmp)/'external.json'
            run('--start', '能取回原件', '--need', '取回一个附件',
                '--expect', '1', str(result), 'export.count', '1')
            for actual in [None, 'true', '0', '"1"']:
                if actual:
                    result.write_text('{"export":{"count":' + actual + '}}')
                run('--proof', '1', '页面可见')
                self.assertEqual(run('--check')['missing'], [1])
            result.write_text('{"export":{"count":1}}')
            ticket = run('--check')['ticket']
            run('--gap', '1', '尚未核实原件来源')
            self.assertEqual(run('--check')['missing'], [1])
            run('--proof', '1', '已核对原件来源')
            self.assertFalse(run('--close','--ticket',ticket)['ready'])
            ticket = run('--check')['ticket']
            result.write_text('{"export":{"count":0}}')
            self.assertFalse(run('--close', '--ticket', ticket, '--observed', '取回一个',
                                 '--review', '核对副本')['ready'])
            with self.assertRaises(ValueError):
                run('--expect', '1', str(result), 'export.count', '0')
            run('--decision', '用户确认改为空附件场景', '--expect', '1', str(result), 'export.count', '0')
            self.assertIn('ticket', run('--check'))

    def test_partial_progress_survives_handoff(self):
        import argparse
        parser = argparse.ArgumentParser()
        hooks.add_arguments(parser)
        state = {}
        def run(*args):
            return hooks.goal_command(state, parser.parse_args(args))[0]
        run('--start', '在新环境工作', '--need', '能读原资料')
        run('--proof', '1', '已备份', '--gap', '1', '尚未在新环境打开')
        self.assertIn('已备份', run('--status')['record'])
        self.assertEqual(run('--check')['missing'], [1])
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/'result.txt'
            f.write_bytes(b'origin')
            run('--proof','1','取回文件','--artifact','1',str(f))
        run('--proof','1','新环境已能打开','--basis','1','新宿主隔离页面下载并核对来源')
        self.assertEqual(run('--check')['manual'], [1])
