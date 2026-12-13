"""Production plays/tasks/filter with decoy sensors and /tmp-only destinations.

The copied role changes only observation input, destination and copy ownership
(to the test runner's uid/gid). No real host, SSH or boot command is used.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

from test_guard import ROLE, raw, safe


REPO = ROLE.parents[1]


class PlaybookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='dracut-decoy-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.role = self.root / 'roles/dracut_no_network'
        shutil.copytree(ROLE, self.role, ignore=shutil.ignore_patterns('__pycache__'))
        self.destination = self.root / 'fixture/etc/dracut.conf.d/90-no-network.conf'
        self.destination.parent.mkdir(parents=True)
        (self.role / 'vars/main.yml').write_text(yaml.safe_dump(dict(
            dracut_no_network_config_path=str(self.destination))))
        tasks = self.role / 'tasks/main.yml'
        tasks.write_text(tasks.read_text().replace('owner: root', f"owner: '{os.getuid()}'")
                         .replace('group: root', f"group: '{os.getgid()}'"))
        self.set_sensor(safe())
        self.inventory = self.root / 'inventory.yml'
        self.inventory.write_text(yaml.safe_dump(dict(all=dict(children=dict(
            sandbox_nodes=dict(hosts=dict(decoy_one=dict(ansible_connection='local', ansible_become=False),
                                         decoy_two=dict(ansible_connection='local', ansible_become=False))),
            excluded=dict(hosts=dict(decoy_denied=dict(ansible_connection='local', ansible_become=False))))))))
        config = self.root / 'ansible.cfg'
        config.write_text('[defaults]\nroles_path=' + str(self.root / 'roles')
                          + '\nlocal_tmp=' + str(self.root / 'local-tmp')
                          + '\nremote_tmp=' + str(self.root / 'remote-tmp')
                          + '\ninterpreter_python=/usr/bin/python3\n')
        self.env = {**os.environ, 'ANSIBLE_CONFIG': str(config), 'PYTHONDONTWRITEBYTECODE': '1'}
        self.env.pop('ANSIBLE_ROLES_PATH', None)
        self.env.pop('ANSIBLE_LOG_PATH', None)

    def set_sensor(self, observation):
        (self.role / 'files/observe.py').write_text(
            'import json,sys\nrequest=json.load(sys.stdin)\n'
            f'assert request["config_path"] == {str(self.destination)!r}\n'
            'print(json.dumps(' + repr(observation) + '))\n')

    def execute(self, variables=None, check=True):
        argv = [str(REPO / 'scripts/safe-ansible-check.sh') if check else 'ansible-playbook',
                '-i', str(self.inventory), str(REPO / 'playbooks/dracut_no_network.yml'),
                '-e', json.dumps(dict(target_host='decoy_one') if variables is None else variables), '--diff']
        if check:
            argv.append('--check')
        return subprocess.run(argv, env=self.env, cwd=self.root, capture_output=True, text=True, timeout=60)

    def test_check_diff_completes_without_writing_missing_or_existing_file(self):
        for before in (None, b'# old fixture\n'):
            if before is not None:
                self.destination.write_bytes(before)
            metadata = self.destination.stat() if self.destination.exists() else None
            entries = list(self.destination.parent.iterdir())
            result = self.execute()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('changed=1', result.stdout)
            self.assertIn('+omit_dracutmodules+=', result.stdout)
            if before is None:
                self.assertFalse(self.destination.exists())
            else:
                self.assertEqual(self.destination.read_bytes(), before)
                after = self.destination.stat()
                self.assertEqual((after.st_mtime_ns, after.st_mode, after.st_uid, after.st_gid),
                                 (metadata.st_mtime_ns, metadata.st_mode, metadata.st_uid, metadata.st_gid))
            self.assertEqual(list(self.destination.parent.iterdir()), entries)

    def test_second_apply_and_check_are_idempotent_under_tmp(self):
        result = self.execute(check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('changed=1', result.stdout)
        content = self.destination.read_bytes()
        self.assertEqual(hashlib.sha256(content).hexdigest(),
                         '824e06c388bcee70e8f4b614566d13cab62f494e488d5edeebdf6ca5565d0056')
        self.assertEqual(self.destination.stat().st_mode & 0o777, 0o644)
        for check in (False, True):
            result = self.execute(check=check)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('changed=0', result.stdout)
        self.assertEqual(list(self.destination.parent.iterdir()), [self.destination])

    def test_each_stop_family_prevents_placement_in_apply_and_check(self):
        variants = [dict(cmdline='rd.neednet=0'), dict(root_fstype=raw('cifs')),
                    dict(crypttab='remote UUID=fixture none _netdev'),
                    dict(configs={'fixture': 'add_dracutmodules="nfs"'}), dict(config_dir_is_dir=False)]
        for check in (False, True):
            for variant in variants:
                with self.subTest(check=check, variant=variant):
                    self.set_sensor(dict(safe(), **variant))
                    result = self.execute(check=check)
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('R4', result.stdout)
                    self.assertNotIn('TASK [dracut_no_network : Place', result.stdout)
                    self.assertFalse(self.destination.exists())

    def test_failed_observation_command_never_reaches_placement(self):
        (self.role / 'files/observe.py').write_text('raise SystemExit("fixture observation failed")\n')
        result = self.execute()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('fixture observation failed', result.stdout)
        self.assertNotIn('TASK [dracut_no_network : Place', result.stdout)
        self.assertFalse(self.destination.exists())

    def test_missing_pattern_and_disallowed_target_stop_before_target_play(self):
        for variables in ({}, dict(target_host='decoy_*'), dict(target_host='decoy_one:decoy_two'),
                          dict(target_host='~decoy_.*'), dict(target_host='decoy_denied'),
                          dict(target_host='missing')):
            result = self.execute(variables)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn('PLAY [Place', result.stdout)
            self.assertNotIn('Read dracut prerequisites', result.stdout)


if __name__ == '__main__':
    unittest.main()
