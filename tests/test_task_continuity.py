"""Host-independent stages and observations, with a late counterexample."""
import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

script = Path(__file__).resolve().parents[1] / 'skills/agent-collaboration-guide/scripts/codex_hooks.py'
spec = importlib.util.spec_from_file_location('host', script)
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class Boundaries(unittest.TestCase):
    def test_limits(self):
        import sys
        sys.path.insert(0, str(script.parent))
        self.addCleanup(sys.path.remove, str(script.parent))
        import collaboration_task as task
        g = {}
        self.assertTrue(task.observe(g, '仍无法读取'))
        long = '甲' * 500 + '仍无法读取' + '乙' * 500
        self.assertTrue(task.observe(g, long))
        self.assertIn('仍无法读取', g['findings']['F2']['text'])
        self.assertLessEqual(len(g['findings']['F2']['text']), 200)
        for text in [long + '密码', long + '现已恢复', '假如' + long, '未通过？']:
            self.assertFalse(task.observe({}, text))
        names = [str(i) + '.pdf' for i in range(200)]
        self.assertTrue(host.delivery_names(names, '打开199.pdf').startswith('199.pdf'))
        self.assertIn('3.pdf', host.delivery_names(names[:4], ''))

class FollowUp(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.state = dict(session='thread', bindings=[], artifactStats={})
        self.parser = argparse.ArgumentParser()
        host.add_arguments(self.parser)
        self.call('--start', '交付内容可用', '--need', '接收方取回原文',
                  '--proof', '1', '离线可读', '--basis', '1', '收件人副本下载记录')

    def call(self, *args):
        return host.goal_command(self.state, self.parser.parse_args(args))[0]

    def stop(self, message, **event):
        return host.dispatch(dict(session_id='thread', cwd=self.root.name, turn_id='first',
                                  hook_event_name='Stop', last_assistant_message=message,
                                  **event), {'contextFiles': []}, self.state, Path(self.root.name)/'policy')

    def test_review_pending_preserves_the_answer_and_ticket(self):
        ticket = self.call('--check')['ticket']
        self.assertEqual(self.stop('完整交付内容'), {})
        self.assertTrue(self.state['lastStop']['pendingReview'])
        self.assertEqual(self.state['goal']['reviewing']['ticket'], ticket)
        self.assertNotIn('lastGoal', self.state)
        self.assertEqual(self.state['continuedTurns'], [])
        self.assertIn('收件人副本', self.call('--status')['record'])

    def test_internal_review_steps_do_not_request_a_rewrite(self):
        self.call('--need', '核对页码', '--proof', '2', '末页正确', '--basis', '2', '比对原件')
        self.assertTrue(self.call('--check')['effectPending'])
        self.assertEqual(self.stop('已交付'), {})
        self.assertNotIn('ticket', self.call('--check'))

    def test_partial_delivery_still_blocks_even_with_all_evidence(self):
        self.call('--effect', '1', 'partial', '只有第一页可读')
        self.assertEqual(self.stop('第一页可读')['decision'], 'block')

    def test_stop_rechecks_final_contradiction_before_review(self):
        self.call('--check')
        result = self.stop('收件人仍然无法读取附录。')
        self.assertEqual(result['decision'], 'block')
        self.assertIn('冲突', result['reason'])
        self.assertIn('完整交付', result['reason'])
        self.assertNotIn('ticket', self.call('--check'))
        self.assertNotIn('decision', self.stop('收件人仍然无法读取附录。', stop_hook_active=True))

    def test_missing_lesson_receipt_alone_does_not_request_a_rewrite(self):
        from unittest.mock import patch
        self.state['reviewTicket'] = 'test'
        with patch('lessons.execute', return_value=True), patch('lessons.finish_review', return_value=None):
            self.assertEqual(self.stop('交付完成'), {})
        self.assertTrue(self.state['lastStop']['lessonReviewMissing'])

    def test_stop_checks_changed_files_without_an_explicit_check(self):
        path = Path(self.root.name) / 'report.txt'
        path.write_text('first')
        self.call('--proof', '1', '正文齐全', '--artifact', '1', str(path))
        path.write_text('changed')
        self.assertEqual(self.stop('交付完成')['decision'], 'block')
        self.assertEqual(self.call('--check')['missing'], [1])

    def test_stop_reports_only_missing_numbers(self):
        self.call('--gap', '1', '收件人无法下载附件')
        result = self.stop('已交付')
        self.assertEqual(result['decision'], 'block')
        self.assertIn('条件 1 尚缺依据', result['reason'])
        self.assertNotIn('收件人无法下载附件', result['reason'])
        self.assertNotIn('ticket', self.call('--check'))

    def test_core_on_start_restore_and_change_only(self):
        state = {}
        self.assertIn('先弄清用户这次要拿到什么', host.changed_guidance({}, state))
        self.assertEqual('', host.changed_guidance({}, state))
        self.assertIn('先弄清用户这次要拿到什么', host.changed_guidance({}, state, refresh=True))
        state['guidanceHashes'] = dict.fromkeys(state['guidanceHashes'], 'old')
        self.assertIn('先弄清用户这次要拿到什么', host.changed_guidance({}, state))

    def test_agreement_survives_stage_and_decision_churn(self):
        self.call('--agree', '1', '收件人确认稿', '离线读取附录', '--stage', '排版')
        self.call('--stage-done', '版式完成', '--decision', '字号', '--decision', '封面', '--decision', '日期')
        self.state = json.loads(json.dumps(self.state))
        self.assertIn('离线读取附录', host.goal_view(self.state, brief=True))
        with self.assertRaises(ValueError):
            self.call('--proof', '1', '版式通过', '--basis', '1', '检查首页')
        with self.assertRaises(ValueError):
            self.call('--compare', '1', '离线读取附录', '--basis', '1', '仅重复约定')
        self.call('--compare', '1', '正文可读', '--gap', '1', '离线时附件缺失')
        self.assertNotIn('ticket', self.call('--check'))
        self.call('--compare', '1', '离线下载的附录与原件一致', '--basis', '1', '独立副本断网后核对')
        self.assertIn('ticket', self.call('--check'))

    def test_handoff_preserves_agreement_and_unmet_result(self):
        self.call('--agree','1','确认稿','正文离线可读','--gap','1','副本空白')
        self.call('--next','调整格式')
        self.call('--next','交付')
        self.assertIn('副本空白', self.call('--status')['record'])
        self.assertIn('正文离线可读', self.call('--status')['record'])
        self.assertIn('调整格式', self.call('--history')['record'])

    def test_closed_task_needs_current_result(self):
        ticket = self.call('--check')['ticket']
        self.call('--close','--ticket',ticket,'--review','验证下载副本','--observed','收件人成功取回')
        with self.assertRaises(ValueError):
            self.call('--start','无关任务','--need','新目标')
        self.call('--next','更新附件','--rethink','旧下载只证明前一版，检查新版')
        with self.assertRaises(ValueError):
            self.call('--effect','1','met','现在能下载')
        self.call('--proof','1','新版取回','--basis','1','收件箱记录','--effect','1','met','取得新附件')
        self.assertIn('ticket', self.call('--check'))

    def test_later_delivery_cannot_override_partial_use(self):
        self.call('--need','已交付','--proof','2','已签收','--basis','2','快递记录',
                  '--effect','1','partial','附录不能打开','--effect','2','met','收件人拿到包裹',
                  '--rethink','签收无法证明阅读，改查离线副本')
        check = self.call('--check')
        self.assertTrue(check['effectPending'])
        self.assertNotIn('ticket', check)
        self.assertIn('附录不能打开', check['record'])

    def test_reference_instead_of_actual_outcome(self):
        self.call('--next','交付第二版','--rethink','核验新版的附件',
                  '--proof','1','正文正常；附件详见交付报告','--basis','1','客户记录',
                  '--effect','1','met','副本可用')
        check = self.call('--check')
        self.assertNotIn('ticket', check)
        self.assertEqual(check['references'], {'1':'附件详见交付报告'})
        self.call('--proof','1','正文和附件断网可读','--basis','1','详见交付报告',
                  '--effect','1','met','副本可用')
        self.assertIn('ticket', self.call('--check'))

    def test_stall_requires_reassessment(self):
        for i, verdict in enumerate(('partial','partial','flat')):
            result = self.call('--effect','1',verdict,'正文可读但附录缺失')
            self.assertEqual(bool(result['reassess']), i > 0)
        self.assertNotIn('ticket', self.call('--check'))
        self.call('--rethink','检查收件人副本，改用内嵌附件')
        self.assertNotIn('ticket', self.call('--check'))

    def test_review_uses_original_words_without_creating_gaps(self):
        self.call('--next','断网打开附件时保留原始签章。','--rethink','收件人已核验原件',
                  '--proof','1','核验一致','--basis','1','收件人反馈','--effect','1','met','原件可用')
        check = self.call('--check')
        self.assertIn('原始签章', check['reviewFocus'])
        before = json.dumps(self.state)
        view = self.call('--audit')
        self.assertEqual(view['proof']['1'], '核验一致')
        self.assertTrue({'needs','effect','route','reviewing'}.isdisjoint(view))
        self.assertEqual(before, json.dumps(self.state))
        self.assertFalse(check['missing'])
        self.assertIn('ticket', check)
        self.call('--close','--ticket',check['ticket'],'--observed','离线读回','--review','收件人核对电子签章有效')
        self.call('--start','另一项目','--separate','--need','打印')
        self.assertNotIn('原始签章', self.call('--status')['record'])

    def test_change_retires_only_bound_result(self):
        self.call('--need', '保留旧版', '--proof', '2', '旧版保留', '--basis', '2', '目录清单')
        self.call('--agree', '1', '确认稿', '离线阅读', '--compare', '1', '离线打开', '--basis', '1', '阅读器')
        self.call('--effect','1','met','收件人离线读回全文且旧版保留','--rethink','从旧版入口也能打开，保留交付')
        ticket = self.call('--check')['ticket']
        with self.assertRaises(ValueError):
            self.call('--agree', '1', '第二稿', '在线阅读')
        result = self.call('--agree', '1', '第二稿', '在线阅读', '--decision', '用户改用共享页面')
        self.assertEqual(result['missing'], [1])
        self.assertIn('离线阅读', self.call('--history')['record'])
        self.assertNotIn('离线阅读', result['record'])
        self.assertFalse(self.call('--close', '--ticket', ticket, '--observed', '打开', '--review', '复核')['ready'])

    def test_reference_cannot_pass_as_delivery_or_change_silently(self):
        src = Path(self.root.name)/'confirmed.txt'
        dst = Path(self.root.name)/'actual.txt'
        src.write_text('A')
        dst.write_text('A')
        self.call('--agree', '1', '@'+str(src), '保留原文')
        with self.assertRaises(ValueError):
            self.call('--compare', '1', '已检查', '--artifact', '1', str(src))
        self.call('--compare', '1', '取回内容一致', '--artifact', '1', str(dst))
        ticket = self.call('--check')['ticket']
        src.write_text('B')
        self.assertEqual(self.call('--close', '--ticket', ticket, '--observed', '打开', '--review', '复核')['missing'], [1])
        with self.assertRaises(ValueError):
            self.call('--compare', '1', '再次比对', '--artifact', '1', str(dst))

    def test_short_acceptance_recovers_context_without_authorizing_anything(self):
        self.call('--agree', '1', '初稿', '读者能看原文',
                  '--compare', '1', '正文已读回', '--basis', '1', '离线预览')
        self.call('--close', '--ticket', self.call('--check')['ticket'],
                  '--observed', '正文可用', '--review', '在读者端实测')
        src = Path(self.root.name)/'plan.md'
        src.write_text('draft')
        self.stop(f'[稿件]({src.as_posix()})')
        def prompt(text):
            res = host.dispatch(dict(session_id='thread', cwd=self.root.name, turn_id='second',
                                     hook_event_name='UserPromptSubmit', prompt=text),
                                {'contextFiles': []}, self.state, Path(self.root.name)/'policy')
            return res.get('hookSpecificOutput', {}).get('additionalContext', '')
        note = prompt('实现吧')
        self.assertIn('plan.md', note)
        self.assertIn('--resume', note)
        self.assertNotIn('goal', self.state)
        self.assertNotIn('plan.md', prompt('其他问题'))
        self.assertIn('读者能看原文', self.call('--resume')['record'])

    def test_background_in_final_result_does_not_consume_review(self):
        result = self.call('--close', '--ticket', self.call('--check')['ticket'],
                           '--observed', '正文可读。历史样稿没有找到。', '--review', '核对交付版原件')
        self.assertTrue(result['ready'])
        self.assertIn('历史样稿', self.call('--history')['record'])

    def test_repeated_failure_in_delivery_is_still_a_conflict(self):
        text = '收件人无法正常读取附录。'
        self.call('--observe', text)
        result = self.call('--close', '--ticket', self.call('--check')['ticket'],
                           '--observed', text, '--review', '从接收方查看交付版')
        self.assertFalse(result['ready'])
        self.assertEqual(result['conflicts'], ['F1'])
        self.assertEqual(result['observationCount'], 1)

    def test_phase_and_contrary_observation_outlive_other_success(self):
        self.call('--stage', '审阅格式')
        self.assertNotIn('ticket', self.call('--check'))
        self.call('--stage-done', '表格正常，但正文的授权附件无法打开。', '--stage', '整理目录')
        self.state = json.loads(json.dumps(self.state))
        self.assertEqual(self.state['goal']['stage'], '整理目录')
        self.call('--stage-done', '目录可浏览')
        self.call('--proof', '1', '本机可以读', '--basis', '1', '作者机器')
        check = self.call('--check')
        self.assertNotIn('ticket', check)
        self.assertIn('交付内容可用', check['record'])
        self.assertIn('授权附件', check['record'])
        self.assertEqual(check['openFindings'], ['F1'])
        self.call('--resolve', 'F1', '已补授权，收件人重新下载并打开附件')
        self.assertIn('ticket', self.call('--check'))

    def test_late_counterexample_reopens_only_current_closure(self):
        ticket = self.call('--check')['ticket']
        self.call('--close', '--ticket', ticket, '--observed', '取回原文', '--review', '下载后核对附件')
        self.assertEqual(self.stop('新收件人仍然无法读取附录。')['decision'], 'block')
        self.assertEqual(self.call('--status')['openFindings'], ['F1'])
        self.assertNotIn('decision', self.stop('新收件人仍然无法读取附录。', stop_hook_active=True))
        new = self.call('--resolve', 'F1', '权限生效后从接收方账号实际读取附录成功')
        self.assertFalse(new['openFindings'])
        self.call('--close', '--ticket', self.call('--check')['ticket'],
                  '--observed', '取回原文', '--review', '分别从两个入口打开')
        host.dispatch(dict(session_id='thread', cwd=self.root.name, turn_id='next',
                           hook_event_name='UserPromptSubmit', prompt='换个话题'),
                      {'contextFiles': []}, self.state, Path(self.root.name)/'policy')
        self.stop('其他任务中的附录无法打开。')
        self.assertNotIn('goal', self.state)

    def test_result_report_with_a_contrary_fact_blocks_close(self):
        ticket = self.call('--check')['ticket']
        result = self.call('--close', '--ticket', ticket, '--observed', '收件人仍然无法读取附录。',
                           '--review', '附件版本已核实')
        self.assertEqual(result['openFindings'], ['F1'])
        self.assertFalse(result['ready'])
        self.assertNotIn('reviewing', self.state['goal'])

    def test_non_claims_and_sensitive_material_are_not_saved(self):
        self.call('--observe', '没有使用外部服务。若还是无法读取就联系对方。'
                  '客户之前无法打开附件，现在已能下载并打开。附件无法打开？样例：新用户无法打开附件。'
                  '用户的密码 secret123 没有找到。' + chr(96)*3 + 'This document was not found.' + chr(96)*3)
        self.assertNotIn('secret123', str(self.state))
        self.assertFalse(self.call('--status')['openFindings'])
        self.call('--observe', 'The file was not found.')
        self.assertEqual(self.call('--status')['openFindings'], ['F1'])
        with self.assertRaises(ValueError):
            self.call('--exclude', 'F1', '')
        self.call('--exclude', 'F1', '该文件是另一个已取消的项目')
        self.call('--observe', 'The file was not found.')
        self.assertIn('ticket', self.call('--check'))

    def test_partial_or_unrelated_result_cannot_settle_the_observation(self):
        self.call('--observe', '收件人无法读取附录。')
        for outcome in ('首页加载成功', '附录在作者机器可读，未核对收件人'):
            self.assertEqual(self.call('--resolve', 'F1', outcome)['partial'], ['F1'])
            self.assertNotIn('ticket', self.call('--check'))
        self.call('--resolve', 'F1', '重新授权后收件人能读完整附录')
        self.assertIn('ticket', self.call('--check'))

    def test_same_item_in_another_environment_keeps_original_question(self):
        self.call('--observe', '编辑端已经通过，但附件在读者页面中没有找到。')
        self.assertEqual(self.call('--resolve', 'F1', '编辑端已成功预览附件')['partial'], ['F1'])
        self.assertIn('编辑端已成功预览附件', self.call('--status')['record'])
        self.state['delivery'] = True
        first = self.stop('下一步整理目录。')
        self.assertIn('读者页面', first['reason'])
        self.assertNotIn('decision', self.stop('下一步整理目录。', stop_hook_active=True))
        self.assertNotIn('ticket', self.call('--check'))
        self.call('--resolve', 'F1', '读者页面可直接下载附件，原件内容未变')
        self.assertIn('ticket', self.call('--check'))

    def test_cross_host_english_observation(self):
        self.call('--observe', 'Export was not found in production.')
        self.assertEqual(self.call('--resolve', 'F1', 'Export works on staging')['partial'], ['F1'])
        self.call('--resolve', 'F1', 'Export worked in production after refresh')
        self.assertIn('ticket', self.call('--check'))

    def test_advice_does_not_expand_scope_or_block_a_verified_outcome(self):
        for n in range(12):
            self.call('--finding', f'外部依赖 {n} 未来可能需要升级')
        self.call('--finding', '外部依赖 0 未来可能需要升级')
        record = self.call('--check')
        self.assertEqual(record['observationCount'], 12)
        self.assertLessEqual(len(record['openFindings']), 3)
        self.assertTrue(self.call('--close', '--ticket', record['ticket'],
                                  '--observed', '收件人可离线下载', '--review', '复核断网结果')['ready'])
        self.assertEqual(self.call('--history')['observationCount'], 12)

    def test_parent_gap_stays_open_until_its_own_result_is_observed(self):
        self.call('--gap', '1', '接收方取不到原文')
        self.call('--watch', '换版 发布', '先核对原件是否沿用')
        self.call('--stage', '准备演示')
        self.assertNotIn('原件是否沿用', self.call('--status')['record'])
        nxt = self.call('--stage-done', '演示目录可以打开', '--stage', '发布交付件')
        self.assertIn('原件是否沿用', nxt['record'])
        self.call('--stage-done', '发布入口已更新')
        self.assertEqual(self.call('--check')['missing'], [1])
        self.call('--proof', '1', '从替代入口下载正文与原件一致', '--basis', '1', '接收端离线读回')
        self.assertIn('ticket', self.call('--check'))

    def test_same_purpose_can_be_met_elsewhere(self):
        self.call('--observe', '附件在旧入口中没有找到。')
        self.call('--resolve', 'F1', '交付要求是离线取回，不依赖旧入口',
                  '--proof', '1', '副本含完整附件', '--basis', '1', '收件人从独立副本下载原件并核对')
        self.assertEqual(self.call('--check')['status'], 'review')

    def test_progress_on_unfinished_condition_cannot_settle_a_scope_conflict(self):
        self.call('--observe', '附件在读者页面中没有找到。')
        item = self.call('--resolve', 'F1', '附件在编辑端能读',
                         '--proof', '1', '作者能下载附件', '--gap', '1', '收件人入口仍待核')
        self.assertEqual(item['missing'], [1])
        self.assertEqual(item['conflicts'], ['F1'])
        self.assertNotIn('ticket', self.call('--check'))
        self.call('--resolve', 'F1', '离线交付用途已满足',
                  '--proof', '1', '附件从独立副本成功下载', '--basis', '1', '收件端核对摘要')
        self.assertIn('ticket', self.call('--check'))

    def test_inherited_observations_are_not_all_requirements(self):
        g = self.state['goal']
        g['findings'] = {f'F{i}': {'text': f'历史说明 {i}', 'source': 'executor'}
                         for i in range(1, 22)}
        before = json.dumps(g)
        self.assertFalse(self.call('--status')['openFindings'])
        self.assertEqual(len(self.call('--history')['openFindings']), 21)
        self.assertEqual(before, json.dumps(g))
        self.assertIn('ticket', self.call('--check'))
