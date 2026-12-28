#!/usr/bin/python3
"""Exercise the unchanged monthly apply tasks with a shared /tmp lock.

The source apply.yml is copied byte-for-byte into the decoy project. Only
recovery_mute/reboot includes and apt-get are replaced; no original include
can reach a managed host or run reboot.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import yaml

REPO = Path(__file__).resolve().parents[3]


class MonthlyLock(unittest.TestCase):
    def test_pin_removed_before_lock_release(self):
        tasks = yaml.safe_load((REPO / 'roles/ubuntu_vm_full_upgrade/tasks/apply.yml').read_text())
        always = next(t['always'] for t in tasks if isinstance(t, dict) and 'always' in t and any('pin_dir' in json.dumps(x) for x in t['always']))
        names = [t.get('name', '') for t in always]
        pin = next(i for i, t in enumerate(always) if 'ubuntu_vm_full_upgrade_pin_dir' in json.dumps(t))
        lock = next(i for i, t in enumerate(always) if 'monnie_package_lock_dir' in json.dumps(t))
        self.assertLess(pin, lock, names)

    def test_actual_apply_task_paths(self):
        workspace = Path(tempfile.mkdtemp(prefix='monthly-monnie-lock-'))
        print(f'Monthly fixture evidence: {workspace}', flush=True)
        package_defaults = yaml.safe_load((REPO / 'roles/monnie_package_update/defaults/main.yml').read_text())
        monthly_defaults = yaml.safe_load((REPO / 'roles/ubuntu_vm_full_upgrade/defaults/main.yml').read_text())
        self.assertEqual(package_defaults['monnie_package_update_lock_dir'],
                         monthly_defaults['ubuntu_vm_full_upgrade_monnie_package_lock_dir'])

        def run(case, host, rc=0, busy=False, config=None):
            root = workspace / case
            root.mkdir()
            (root / 'config.json').write_text(json.dumps(config or {}))
            (root / 'bin').mkdir()
            (root / 'playbooks').mkdir()
            mute = root / 'roles/recovery_mute/tasks'
            mute.mkdir(parents=True)
            (mute / 'set.yml').write_text('''---
- name: Record fixture mute
  ansible.builtin.copy:
    dest: "{{ fixture_root }}/mute"
    content: mute
    mode: '0600'
''')
            notify = root / 'roles/common_slack/tasks'
            notify.mkdir(parents=True)
            (notify / 'notify.yml').write_text('---\n- name: Record fixture notification\n  ansible.builtin.copy:\n    dest: "{{ fixture_root }}/notice"\n    content: "{{ slack_message }}"\n    mode: \'0600\'\n')
            with (notify / 'notify.yml').open('a') as stream:
                stream.write('''- name: Record fixture notification routing
  ansible.builtin.copy:
    dest: "{{ fixture_root }}/notice-meta"
    content: "{{ {'channel':slack_channel,'status':slack_status} | to_json }}"
    mode: '0600'
''')
            # The reboot stand-ins also assert that lock release precedes judgement.
            for filename in ['reboot_local.yml', 'reboot_quory.yml']:
                (root / 'playbooks' / filename).write_text('''---
- name: Observe lock at fixture reboot handling
  ansible.builtin.stat:
    path: "{{ ubuntu_vm_full_upgrade_monnie_package_lock_dir }}"
  register: monthly_fixture_lock
- name: Require lock released before fixture reboot handling
  ansible.builtin.assert:
    that: not monthly_fixture_lock.stat.exists
- name: Record that fixture reboot handling was reached
  ansible.builtin.copy:
    dest: "{{ fixture_root }}/reboot-marker"
    content: reached
    mode: '0600'
''')
            shutil.copyfile(REPO / 'roles/ubuntu_vm_full_upgrade/tasks/apply.yml', root / 'playbooks/apply.yml')
            apt = root / 'bin/apt-get'
            from exclusion_fixture import provision
            provision(root)
            apt.chmod(0o755)
            if busy:
                (root / 'lock').mkdir()
            shutil.copyfile(REPO / 'roles/ubuntu_vm_full_upgrade/tasks/prepare_pin.yml', root / 'playbooks/prepare_pin.yml')
            variables = {'ubuntu_vm_full_upgrade_weekly_packages': monthly_defaults['ubuntu_vm_full_upgrade_weekly_packages'],
                         'ubuntu_vm_full_upgrade_pin_helper': str(REPO / 'roles/ubuntu_vm_full_upgrade/files/ubuntu-full-upgrade-pin.py'),
                         'ubuntu_vm_full_upgrade_preferences': str(root / 'preferences'),
                         'fixture_root': str(root), 'inventory_hostname': host,
                         'ubuntu_vm_full_upgrade_monnie_package_lock_dir': str(root / 'lock'),
                         'ubuntu_vm_full_upgrade_apply_timeout_seconds': 10,
                         'ubuntu_vm_full_upgrade_apply_kill_after_seconds': 2}
            play = [{'name': 'Monthly fixture only', 'hosts': 'fixture-monthly', 'gather_facts': False,
                     'vars': variables,
                     'environment': {'PATH': str(root / 'bin') + ':' + os.environ['PATH']},
                     'tasks': [{'name': 'Actual monthly apply file', 'ansible.builtin.include_tasks': 'apply.yml'}]}]
            playbook = root / 'playbooks/fixture.yml'
            playbook.write_text(yaml.safe_dump(play, sort_keys=False))
            inventory = root / 'inventory.yml'
            inventory.write_text(yaml.safe_dump({'all': {'hosts': {'fixture-monthly': {'ansible_connection': 'local', 'ansible_python_interpreter': '/usr/bin/python3'}}}}))
            env = {**os.environ, 'MONTHLY_FIXTURE_ROOT': str(root), 'MONTHLY_FIXTURE_RC': str(rc), 'EXCLUSION_ROOT': str(root),
                   'ANSIBLE_LOCAL_TEMP': str(root / 'local-tmp'), 'ANSIBLE_REMOTE_TEMP': str(root / 'remote-tmp')}
            proc = subprocess.run(['ansible-playbook', '-i', str(inventory), str(playbook)],
                                  env=env, text=True, capture_output=True, timeout=90)
            (root / 'ansible.log').write_text(proc.stdout + proc.stderr)
            blocked = config is not None and case != 'same'
            if busy or rc in [124, 137]:
                self.assertIn(str(root / 'lock'), proc.stdout)
                self.assertIn('状態を確かめてから人が消す', proc.stdout)
            self.assertEqual(proc.returncode, 0 if not busy and not blocked and rc == 0 else 2, root)
            self.assertEqual((root / 'lock').exists(), busy or rc in [124, 137], root)
            self.assertEqual((root / 'reboot-marker').exists(), not busy and not blocked and rc == 0, root)
            if rc in [124, 137]:
                notice = (root / 'notice').read_text()
                self.assertIn(str(root / 'lock'), notice)
                self.assertIn('状態を確かめてから人が消す', notice)
            if blocked:
                self.assertFalse((root / 'apt.json').exists())
                self.assertTrue((root / 'notice').exists())
                self.assertTrue((root / 'mute').exists())
                self.assertEqual(json.loads((root / 'notice-meta').read_text()),
                                 {'channel': 'patches', 'status': 'error'})
            elif busy:
                self.assertFalse((root / 'apt.json').exists())
                self.assertFalse((root / 'mute').exists())
            else:
                observed = json.loads((root / 'apt.json').read_text())
                self.assertEqual(observed['locked'], host == 'monnie')
                self.assertIn('Dpkg::Options::=--force-confold', observed['args'])
                pin_args = [x for x in observed['args'] if x.startswith('Dir::Etc::Preferences=')]
                if host == 'monnie':
                    self.assertEqual(len(pin_args), 1)
                    self.assertFalse(Path(pin_args[0].split('=',1)[1]).parent.exists())
                    simulation_pin = json.loads((root / 'pins.jsonl').read_text().splitlines()[-1])[1]
                    self.assertEqual(observed['pin_content'], simulation_pin)
                    self.assertIn('Pin-Priority: 999', observed['pin_content'])
                else:
                    self.assertFalse(pin_args)
            if (root / 'pins.jsonl').exists():
                for line in (root / 'pins.jsonl').read_text().splitlines():
                    self.assertFalse(Path(json.loads(line)[0]).parent.exists())
            print(f'PASS monthly {case}', flush=True)

        cases = [('success', 'monnie', 0, False), ('busy', 'monnie', 0, True),
                 ('timeout', 'monnie', 124, False), ('sigkill', 'monnie', 137, False),
                 ('failure', 'monnie', 100, False), ('other_host', 'fixture-other', 0, False),
                 ('leak', 'monnie', 0, False, {'pinned':'Inst grafana [13.3.4] (13.4.1 fixture)'}),
                 ('remove', 'monnie', 0, False, {'pinned':'Remv loki [3.8.0]'}),
                 ('query_fail', 'monnie', 0, False, {'query_fail':True}),
                 ('same', 'monnie', 0, False, {'pinned':'Inst unpoller [3.3.1+git] (3.3.1+git fixture)'})]
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(run, *case) for case in cases]
            for future in as_completed(futures):
                future.result()


if __name__ == '__main__':
    unittest.main()
