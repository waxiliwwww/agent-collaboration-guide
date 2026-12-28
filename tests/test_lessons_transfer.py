"""Context retrieval across hosts and signals from repeated method revisions."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


src = Path(__file__).resolve().parents[1] / 'skills/agent-collaboration-guide/scripts/lessons.py'
spec = importlib.util.spec_from_file_location('transfer_lessons', src)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class LessonTransfer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / 'lessons.sqlite'
        self.patch = patch.object(m, 'DB', self.db)
        self.patch.start()
        self.run_op('init')
        self.run_op('adopt')

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def run_op(self, op, **kw):
        return m.execute(self.db, op, **kw)

    def add(self, topic, method):
        return self.run_op('add', topic=topic, method=method, caution='按当前任务事实核对')

    def test_decision_precedes_generic_explanation(self):
        self.add('explain', '先说明含义')
        scope = self.add('系统性 操作组合', '检查常见组合')
        query = '为什么不行，没懂这是什么意思，请系统性检查所有入口'
        result = m.decide(self.db, query)
        self.assertEqual(result['lessons'][0]['id'], scope['id'])
        self.assertTrue(result['probe'])
        self.assertEqual(m.decide(self.db, '为什么')['probe'], '')

    def test_action_can_reveal_a_different_risk_without_recording_it(self):
        row = self.add('复用', '核对二次使用时状态')
        before = self.db.read_bytes()
        self.assertFalse(m.decide(self.db, '给我一个方案')['probe'])
        result = m.decide(self.db, '给我一个方案', '复用旧入口')
        self.assertEqual(result['lessons'][0]['id'], row['id'])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertNotIn('复用', [r['topic'] for r in m.decide(self.db, '精简回复用户的措辞')['lessons']])

    def test_continuation_uses_only_live_stage(self):
        state = dict(goal=dict(outcome='完成交接', stage='复用原模板'))
        m.hint('继续', state)
        self.assertIn('decisionCue', state)
        state['goal']['hold'] = '等待'
        m.hint('继续', state)
        self.assertNotIn('decisionCue', state)
        m.hint('精简这段文字', state)
        self.assertNotIn('decisionCue', state)

    def test_followup_is_scoped_and_expires_even_if_repeated(self):
        state = {}
        m.hint('复用已有合同编辑器', state)
        self.assertNotIn('合同编辑器', str(state['activity']))
        m.hint('今天的安排', state)
        self.assertNotIn('decisionCue', state)
        m.hint('合同编辑器的附件呢', state)
        self.assertIn('同一任务', state['decisionCue'])
        m.hint('合同编辑器的附件呢', state)
        m.hint('合同编辑器的附件呢', state)
        self.assertNotIn('decisionCue', state)
        self.assertTrue(m.decide(self.db, '合同编辑器的附件呢', context='复用已有合同编辑器')['probe'])
        m.hint('复用已有合同编辑器', state)
        m.hint('不要记录', state)
        self.assertNotIn('activity', state)

    def test_generic_word_does_not_retrieve_unrelated_performance_lesson(self):
        self.add('性能 优化 数据库', '用相同输入比较整体耗时')
        self.assertEqual(self.run_op('find', query='继续优化协作规约的机制'), [])
        self.assertTrue(self.run_op('find', query='检查数据库调用'))

    def test_live_context_survives_long_followup_and_new_host(self):
        lesson = self.add('离线 文档', '交付前实际断网打开附件')
        goal = dict(outcome='读者能使用文档', needs=['交付能转发'], scenarios=['离线打开附件'])
        request = '继续按照我们已经确定的方向推进，把已有工作做完整并核对前面的实际成果。' * 3
        first = m.hint(request, dict(goal=goal))
        self.assertIn(lesson['method'], first)
        # The MCP/CLI entry point accepts the same portable task context.
        recalled = self.run_op('find', query='继续', context='离线打开文档')
        self.assertEqual(recalled[0]['id'], lesson['id'])
        self.assertNotIn(lesson['method'], m.hint(request, dict(lastGoal=goal)))
        self.assertNotIn(lesson['method'], m.hint(request, dict(goal={**goal, 'hold': '等待授权'})))

    def test_explicit_request_precedes_background_and_withdrawn_stays_out(self):
        a = self.add('价格 手机', '核对实际在售商品')
        b = self.add('附件 离线 文档', '从接收者入口打开原件')
        result = self.run_op('find', query='手机价格', context='离线文档附件')
        self.assertEqual(result[0]['id'], a['id'])
        self.run_op('withdraw', id=b['id'])
        self.assertEqual([r['id'] for r in self.run_op('find', query='继续', context='离线文档附件')], [])

    def test_repeated_method_failure_is_visible_without_new_storage(self):
        item = self.add('部署', '先看部署说明')
        for reason, method in [('missed', '先看说明和入口'), ('ineffective', '读取实际部署回执'),
                               ('scope', '读取当前环境的版本回执')]:
            item = self.run_op('review', ticket=self.run_op('begin'), action=reason,
                               topic=str(item['id']), method=method, caution='以当前环境为准')
            result = self.run_op('find', query='部署')[0]
            if reason != 'scope':
                self.assertNotIn('mechanismHint', result)
        self.assertIn('mechanismHint', result)
        self.assertEqual(result['id'], item['id'])
        self.assertEqual(len(self.run_op('list')['revisions']), 3)

    def test_english_terms_match_words(self):
        self.add('incident', '查清失败输入和实际回执')
        self.assertEqual(self.run_op('find', query='choose a debugger theme'), [])
        self.assertTrue(self.run_op('find', query='debug the timeout'))


if __name__ == '__main__':
    unittest.main()
