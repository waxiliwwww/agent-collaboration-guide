import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

spec=importlib.util.spec_from_file_location('install_hooks',Path(__file__).with_name('install_codex_hooks.py'))
installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)


class InstallationTests(unittest.TestCase):
    def test_existing_hook_and_user_config_are_preserved_and_repeat_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);home=root/'home';home.mkdir();skill=root/'skill';(skill/'scripts').mkdir(parents=True)
            (skill/'scripts/codex_hooks.py').write_text('# fixture')
            policy=root/'policy.json';policy.write_text('{}')
            config=home/'config.toml';config.write_bytes(b'notify = ["keep-existing-notify"]\n')
            original={'description':'keep description','hooks':{'Stop':[{'hooks':[{'type':'command','command':'existing-check'}]}]}}
            (home/'hooks.json').write_text(json.dumps(original))
            first=installer.install(home,skill,policy,sys.executable)
            second=installer.install(home,skill,policy,sys.executable)
            result=json.loads((home/'hooks.json').read_text())
            self.assertEqual(result['description'],'keep description')
            self.assertEqual(result['hooks']['Stop'][0],original['hooks']['Stop'][0])
            self.assertEqual(sum(len(g['hooks']) for groups in result['hooks'].values() for g in groups),6)
            self.assertNotIn('additionalContextLimit', result['hooks']['Stop'][1]['hooks'][0])
            self.assertEqual(config.read_bytes(),b'notify = ["keep-existing-notify"]\n')
            self.assertEqual(json.loads(Path(first['backup']).read_text()),original)

    def test_dry_run_does_not_write_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);skill=root/'skill';(skill/'scripts').mkdir(parents=True)
            (skill/'scripts/codex_hooks.py').write_text('# fixture')
            policy=root/'policy.json';policy.write_text('{}')
            home=root/'new-home'
            installer.install(home,skill,policy,sys.executable,dry_run=True)
            self.assertFalse(home.exists())


if __name__=='__main__':unittest.main()
