import importlib.util
from pathlib import Path
import tempfile
import unittest

src = Path(__file__).resolve().parents[1] / 'skills/agent-collaboration-guide/scripts/lessons.py'
spec = importlib.util.spec_from_file_location('lessons', src)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Adoption(unittest.TestCase):
    def test_adoption_is_independent_of_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            m.DB = Path(folder) / 'db'
            def run(op, **kw):
                return m.execute(m.DB, op, **kw)

            run('init')
            a = run('add', topic='部署', method='先核对入口', caution='限部署')
            run('withdraw', id=a['id'])
            b = run('add', topic='设计', method='核对下游', caution='限设计')
            self.assertEqual(run('adopt')['adopted'], 1)
            self.assertEqual(run('adopt')['adopted'], 0)
            self.assertEqual(run('list')['items'][0]['status'], 'withdrawn')
            self.assertFalse(run('list')['items'][1]['evidence'])
            g = dict(outcome='设计', needs=['真实用途'])
            self.assertIn('核对下游', m.hint('继续', dict(goal=g)))
            self.assertNotIn('核对下游', m.hint('继续', dict(lastGoal=g)))
            c = run('review', ticket=run('begin'), action='scope', topic=str(b['id']),
                    method='核对下游使用人', caution='仅限多方交接')
            self.assertEqual(c['status'], 'active')
            self.assertEqual(run('find', query='设计')[0]['id'], c['id'])
            run('off')
            self.assertFalse(run('find', query='设计'))
