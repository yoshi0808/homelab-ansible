"""Production plays with copied roles and explicit /tmp-only command doubles.

No real inventory names, SSH, update-initramfs, lsinitrd, reboot, systemd-run,
qnetd command or recovery mute survives in the executable fixture task tree.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

from test_guard import BOOT_B, LISTING, ROLE, observation

REPO = ROLE.parents[1]


class PlaybookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='initramfs-decoy-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.role = self.root / 'roles/initramfs_rebuild_reboot'
        shutil.copytree(ROLE, self.role, ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        self.log = self.root / 'mutations.jsonl'
        self.fixture = self.root / 'observation.json'
        self.fixture.write_text(json.dumps(observation(True)))
        self.listing = self.root / 'listing.txt'
        self.listing.write_text(LISTING)
        self.record = self.root / 'state/before.json'
        sensor = self.role / 'files/observe.py'
        sensor.write_text('from pathlib import Path\nwith Path(' + repr(str(self.log)) +
                          ').open("a") as stream: stream.write(\'"observe"\\n\')\nprint(Path(' +
                          repr(str(self.fixture)) + ').read_text())\n')
        double = self.root / 'command.py'
        double.write_text('''import json,sys
from pathlib import Path
log, fixture, listing = map(Path, sys.argv[1:4])
action = sys.argv[4]
with log.open('a') as stream: stream.write(json.dumps(action) + '\\n')
if action == 'listing': print(listing.read_text())
value=json.loads(fixture.read_text())
if action == 'reserve': sys.exit(value.get('reserve_rc', 0))
if action == 'stamp': print(json.dumps(dict(epoch=100.5, boot_id=value['boot_id']['value'])))
if action == 'settle':
    result=value.get('settle',dict(rc=0,stdout='running',stderr=''))
    if 'after_failed' in value:
        value['failed']['stdout'] += value['after_failed']
        fixture.write_text(json.dumps(value))
    print(result['stdout']); sys.stderr.write(result['stderr']); sys.exit(result['rc'])
if action == 'reboot':
    value['boot']['value']='btime 101\\n'
    value['boot_id']['value']='22222222-2222-4222-8222-222222222222'
    fixture.write_text(json.dumps(value))
''')
        def mock(action):
            return dict(argv=['/usr/bin/python3', str(double), str(self.log),
                              str(self.fixture), str(self.listing), action])
        replaced = set()
        def transform(tasks):
            for task in tasks:
                if 'ansible.builtin.command' in task:
                    first = task['ansible.builtin.command']['argv'][0]
                    if first in ('update-initramfs', 'lsinitrd', 'systemd-run', 'timeout'):
                        action = {'update-initramfs': 'rebuild', 'lsinitrd': 'listing',
                                  'systemd-run': 'reserve', 'timeout': 'settle'}[first]
                        task['ansible.builtin.command'] = mock(action)
                        replaced.add(first)
                    else:
                        self.assertEqual(first, '/usr/bin/python3')
                        if task.get('register') == 'initramfs_rebuild_reboot_reservation':
                            task['ansible.builtin.command'] = mock('stamp')
                            replaced.add('stamp')
                if 'ansible.builtin.reboot' in task:
                    del task['ansible.builtin.reboot']
                    task['ansible.builtin.command'] = mock('reboot')
                    task['changed_when'] = True
                    replaced.add('reboot')
                if 'ansible.builtin.include_role' in task:
                    self.assertEqual(task['ansible.builtin.include_role']['name'], 'recovery_mute')
                    del task['ansible.builtin.include_role']
                    task['ansible.builtin.command'] = mock('mute')
                    task['changed_when'] = True
                    replaced.add('mute')
                for kind in ('block', 'rescue', 'always'):
                    if kind in task:
                        transform(task[kind])
        for path in (self.role / 'tasks').glob('*.yml'):
            tasks = yaml.safe_load(path.read_text())
            transform(tasks)
            text = yaml.safe_dump(tasks, sort_keys=False)
            text = text.replace('owner: root', "owner: '" + str(os.getuid()) + "'")
            text = text.replace('group: root', "group: '" + str(os.getgid()) + "'")
            path.write_text(text)
        self.assertEqual(replaced, {'update-initramfs', 'lsinitrd', 'systemd-run', 'reboot', 'mute', 'timeout', 'stamp'})
        # Rename copied control/managed nodes as decoys, including filter's
        # fixed record-node check; production files are never edited for tests.
        self.names = dict(quory='decoy_control', authy='decoy_radius', monnie='decoy_monitor', ansy='decoy_dev')
        for path in self.role.rglob('*'):
            if path.is_file():
                text = path.read_text()
                for name, decoy in self.names.items():
                    text = text.replace("'" + name + "'", "'" + decoy + "'")
                path.write_text(text)
        canonical = self.root / 'roles/dracut_no_network'
        shutil.copytree(REPO / 'roles/dracut_no_network', canonical,
                        ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        self.conf = self.root / 'dracut.conf'
        self.conf.write_bytes((canonical / 'files/90-no-network.conf').read_bytes())
        # Keep basename for canonical lookup, adjust only parent directory.
        self.conf = self.conf.rename(self.root / '90-no-network.conf')
        (canonical / 'vars/main.yml').write_text(yaml.safe_dump(dict(dracut_no_network_config_path=str(self.conf))))
        play = (REPO / 'playbooks/initramfs_rebuild_reboot.yml').read_text()
        for name, decoy in self.names.items():
            play = play.replace("'" + name + "'", "'" + decoy + "'")
        self.play = self.root / 'playbook.yml'
        self.play.write_text(play)
        self.inventory = self.root / 'inventory.yml'
        hosts = {name: dict(ansible_connection='local', ansible_become=False) for name in self.names.values()}
        self.inventory.write_text(yaml.safe_dump(dict(all=dict(children=dict(
            sandbox_nodes=dict(hosts=dict(decoy_sandbox=dict(ansible_connection='local', ansible_become=False))),
            fixtures=dict(hosts=hosts))))))
        config = self.root / 'ansible.cfg'
        config.write_text('[defaults]\nroles_path=' + str(self.root / 'roles') +
                          '\nlocal_tmp=' + str(self.root / 'local-tmp') +
                          '\nremote_tmp=' + str(self.root / 'remote-tmp') +
                          '\ninterpreter_python=/usr/bin/python3\n')
        self.env = dict(os.environ, ANSIBLE_CONFIG=str(config), PYTHONDONTWRITEBYTECODE='1')
        for key in ('ANSIBLE_ROLES_PATH', 'ANSIBLE_LOG_PATH', 'ANSIBLE_LOCAL_TEMP', 'ANSIBLE_REMOTE_TEMP'):
            self.env.pop(key, None)

    def execute(self, check=False, node='decoy_control', **variables):
        values = dict(target_host=node, initramfs_rebuild_reboot_confirm=node,
                      initramfs_rebuild_reboot_record_path=str(self.record))
        values.update(variables)
        argv = [str(REPO / 'scripts/safe-ansible-check.sh') if check else 'ansible-playbook',
                '-i', str(self.inventory), str(self.play), '-e', json.dumps(values)]
        if check:
            argv.append('--check')
        result = subprocess.run(argv, cwd=self.root, env=self.env, capture_output=True, text=True, timeout=60)
        self.output = result.stdout + result.stderr
        return result.returncode

    def actions(self):
        return [step for step in self.events() if step not in ('observe', 'settle', 'stamp')]

    def events(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_quory_check_finishes_with_no_mutations_or_record(self):
        self.assertEqual(self.execute(check=True), 0, self.output)
        self.assertIn('CHECK ONLY', self.output)
        self.assertEqual(self.actions(), [])
        self.assertFalse(self.record.exists())
        self.assertFalse(Path(str(self.record) + '.attempt').exists())

    def test_quory_reservation_then_post_and_readonly_check_post(self):
        self.assertEqual(self.execute(), 0, self.output)
        self.assertEqual(self.actions(), ['rebuild', 'listing', 'reserve'])
        saved = self.record.read_bytes()
        attempt = Path(str(self.record) + '.attempt')
        saved_attempt = attempt.read_bytes()
        self.assertEqual(self.execute(check=True), 0, self.output)
        self.assertEqual(self.record.read_bytes(), saved)
        self.assertEqual(attempt.read_bytes(), saved_attempt)
        self.assertEqual(self.execute(initramfs_rebuild_reboot_phase='post'), 2, self.output)
        value = observation(True)
        value['boot']['value'] = 'btime 101\n'
        value['boot_id']['value'] = BOOT_B
        self.fixture.write_text(json.dumps(value))
        self.assertEqual(self.execute(initramfs_rebuild_reboot_phase='post'), 0, self.output)
        self.assertEqual(self.execute(check=True, initramfs_rebuild_reboot_phase='post'), 0, self.output)
        self.assertEqual(self.record.read_bytes(), saved)
        self.assertEqual(attempt.read_bytes(), saved_attempt)
        self.assertEqual(self.actions(), ['rebuild', 'listing', 'reserve'])
        value['sysctls']['eth0']['value'] = '0'
        self.fixture.write_text(json.dumps(value))
        self.assertNotEqual(self.execute(initramfs_rebuild_reboot_phase='post'), 0, self.output)

    def test_missing_record_rejected(self):
        self.assertNotEqual(self.execute(initramfs_rebuild_reboot_phase='post'), 0, self.output)
        self.assertEqual(self.actions(), [])

    def test_invalid_initrd_stops_after_rebuild(self):
        self.listing.write_text('Version: dracut-110\ndracut modules:\n')
        self.assertNotEqual(self.execute(), 0, self.output)
        self.assertEqual(self.actions(), ['rebuild', 'listing'])
        self.assertIn('remains on disk', self.output)

    def test_bad_prerequisite_and_qnetd_prevent_all_mutations(self):
        self.conf.write_text('wrong fixture\n')
        self.assertNotEqual(self.execute(), 0, self.output)
        self.assertEqual(self.actions(), [])
        self.conf.write_bytes((REPO / 'roles/dracut_no_network/files/90-no-network.conf').read_bytes())
        value = observation(True)
        value['qnetd'] = None
        self.fixture.write_text(json.dumps(value))
        self.assertNotEqual(self.execute(), 0, self.output)
        self.assertEqual(self.actions(), [])

    def test_confirmation_mismatch_fails_before_collecting(self):
        self.fixture.unlink()
        self.assertNotEqual(self.execute(initramfs_rebuild_reboot_confirm='other'), 0, self.output)
        self.assertNotIn('TASK [initramfs_rebuild_reboot', self.output)
        self.assertEqual(self.actions(), [])

    def test_authy_check_skips_mute_and_reboot_then_apply_orders_them(self):
        value = observation()
        self.fixture.write_text(json.dumps(value))
        self.assertEqual(self.execute(check=True, node='decoy_radius'), 0, self.output)
        self.assertEqual(self.actions(), [])
        self.assertEqual(self.execute(node='decoy_radius'), 0, self.output)
        self.assertEqual(self.actions(), ['rebuild', 'listing', 'mute', 'reboot'])
        self.assertIn('manual_followup: Authy healthcheck(playbooks/radius_healthcheck.yml)', self.output)
        self.assertNotIn('Wi-Fi', self.output)
        self.assertEqual(self.events(), ['observe', 'observe', 'rebuild', 'listing', 'mute', 'reboot', 'settle', 'observe'])

    def test_failed_rebuild_invalidates_previous_record_even_after_unrelated_reboot(self):
        self.assertEqual(self.execute(), 0, self.output)
        previous = self.record.read_bytes()
        self.listing.write_text('invalid initrd fixture')
        self.assertNotEqual(self.execute(), 0, self.output)
        self.assertFalse(self.record.exists())
        value = observation(True)
        value['boot']['value'] = 'btime 101\n'
        value['boot_id']['value'] = BOOT_B
        self.fixture.write_text(json.dumps(value))
        self.assertNotEqual(self.execute(initramfs_rebuild_reboot_phase='post'), 0, self.output)
        # Even restoring the old baseline cannot match the new attempt marker.
        self.record.write_bytes(previous)
        self.assertNotEqual(self.execute(initramfs_rebuild_reboot_phase='post'), 0, self.output)

    def test_reservation_failure_cannot_authorize_post(self):
        self.assertEqual(self.execute(), 0, self.output)
        value = observation(True)
        value['reserve_rc'] = 1
        self.fixture.write_text(json.dumps(value))
        self.assertNotEqual(self.execute(), 0, self.output)
        self.assertFalse(self.record.exists())

    def test_settle_timeout_prevents_post_collection(self):
        value = observation(True)
        value['settle'] = dict(rc=124, stdout='', stderr='')
        self.fixture.write_text(json.dumps(value))
        self.assertNotEqual(self.execute(initramfs_rebuild_reboot_phase='post'), 0, self.output)
        self.assertEqual(self.events(), ['settle'])

    def test_degraded_startup_is_checked_for_new_failed_units(self):
        value = observation()
        value['settle'] = dict(rc=1, stdout='degraded', stderr='')
        value['after_failed'] = 'new.service loaded failed failed New fixture\n'
        self.fixture.write_text(json.dumps(value))
        self.assertNotEqual(self.execute(node='decoy_radius'), 0, self.output)
        self.assertIn('Require a newer boot and healthy post state', self.output)
        self.assertEqual(self.events()[-3:], ['reboot', 'settle', 'observe'])


if __name__ == '__main__':
    unittest.main()
