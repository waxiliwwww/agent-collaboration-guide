import importlib.util
from contextlib import chdir
import json
import os
import subprocess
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

    def test_drive_relative_home_is_rejected_before_creation(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);policy=root/'policy.json';policy.write_text('{}')
            skill=root/'skill';(skill/'scripts').mkdir(parents=True)
            (skill/'scripts/codex_hooks.py').write_text('# fixture')
            with chdir(root), self.assertRaises(ValueError):
                installer.install('C:relative-home',skill,policy,sys.executable)

    @unittest.skipUnless(os.name != 'nt' and os.environ.get('WSL_DISTRO_NAME'), 'real WSL installation paths')
    def test_windows_home_and_skill_are_written_to_actual_windows_location(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent,prefix='installer regression ') as folder:
            root=Path(folder).resolve();skill=root/'skill';(skill/'scripts').mkdir(parents=True)
            (skill/'scripts/codex_hooks.py').write_text('# fixture')
            policy=root/'policy.json';policy.write_text('{}')
            def windows(path):return subprocess.check_output(['wslpath','-w',str(path)],text=True).strip()
            home=root/'actual home'
            with chdir(root):
                result=installer.install(windows(home),windows(skill),windows(policy),sys.executable)
            self.assertEqual(Path(result['path']),home/'hooks.json')
            self.assertTrue((home/'hooks.json').is_file())
            self.assertEqual(sorted(p.name for p in root.iterdir()),['actual home','policy.json','skill'])

    def test_dry_run_does_not_write_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);skill=root/'skill';(skill/'scripts').mkdir(parents=True)
            (skill/'scripts/codex_hooks.py').write_text('# fixture')
            policy=root/'policy.json';policy.write_text('{}')
            home=root/'new-home'
            installer.install(home,skill,policy,sys.executable,dry_run=True)
            self.assertFalse(home.exists())


if __name__=='__main__':unittest.main()
