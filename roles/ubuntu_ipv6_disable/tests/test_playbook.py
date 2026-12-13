"""Execute production tasks against a decoy and /tmp-only fixture sensors.

No real host names in inventory; no SSH, systemctl, sysctl, ip or netplan calls.
The temporary role replaces only sensor programs. Production task files and
filters are exercised unchanged, with mutation reachable only under --check.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


ROLE = Path(__file__).resolve().parents[1]
REPO = ROLE.parents[1]


def prepare_dracut_definition(root):
    """Use the shared definition with an advisory destination confined to /tmp."""
    definition = root / 'roles/dracut_no_network/vars'
    definition.mkdir(parents=True)
    config = root / 'advisory-dracut.conf'
    values = yaml.safe_load((REPO / 'roles/dracut_no_network/vars/main.yml').read_text())
    values['dracut_no_network_config_path'] = str(config)
    (definition / 'main.yml').write_text(yaml.safe_dump(values))
    return config


class PlaybookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='ipv6-decoy-')
        cls.root = Path(cls.temp.name)
        role = cls.root / 'roles/ubuntu_ipv6_disable'
        shutil.copytree(ROLE, role, ignore=shutil.ignore_patterns('__pycache__'))
        cls.dracut_config = prepare_dracut_definition(cls.root)
        cls.inventory = cls.root / 'inventory.yml'
        cls.inventory.write_text(yaml.safe_dump(dict(all=dict(children=dict(
            sandbox_nodes=dict(hosts=dict(decoy_one=dict(ansible_connection='local', ansible_user='fixture', ansible_become=False),
                                         decoy_two=dict(ansible_connection='local', ansible_user='fixture', ansible_become=False))))))))
        config = cls.root / 'ansible.cfg'
        config.write_text('[defaults]\nroles_path=' + str(cls.root / 'roles')
                          + '\nlocal_tmp=' + str(cls.root / 'local-tmp')
                          + '\nremote_tmp=' + str(cls.root / 'remote-tmp')
                          + '\ninterpreter_python=/usr/bin/python3\n')
        cls.env = {**os.environ, 'ANSIBLE_CONFIG': str(config), 'PYTHONDONTWRITEBYTECODE': '1'}
        cls.env.pop('ANSIBLE_ROLES_PATH', None)
        cls.env.pop('ANSIBLE_LOG_PATH', None)
        raw = lambda text: dict(rc=0, stdout=text, stderr='')
        cls.observation = dict(os_release='ID=ubuntu\n', sysctls=dict(all=1, default=1, lo=0, eth0=1),
                               collected_at='2026-12-08T00:00:00+09:00',
                               addresses=raw(json.dumps([dict(ifname='lo', addr_info=[dict(family='inet6', local='::1')])])),
                               sockets4=raw(''), sockets6=raw(''), services={}, failed_units=raw(''),
                               qnetd=None, pve_addresses={}, backups=['original.json'], pending=None)
        cls.sensor = role / 'files/state.py'
        cls.sensor.write_text('import json,sys\nobs=' + repr(cls.observation) + '\n'
                              'action=sys.argv[1]\n'
                              'if action == "inspect": result=obs\n'
                              'elif action == "backup": result=dict(sysctls=obs["sysctls"],effective={})\n'
                              'elif action in ("plan","sources"): result=dict(source={},before={},after={})\n'
                              'else: raise RuntimeError("Mutation reached fixture sensor")\n'
                              'print(json.dumps(result))\n')
        (role / 'files/controller.py').write_text(
            'import json,sys\njson.load(sys.stdin)\n'
            'print(json.dumps(dict(address="127.0.0.1",ssh=dict(rc=0),http=[])))\n')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def execute(self, variables, check=False):
        variables = dict(target_host='decoy_one', ubuntu_ipv6_disable_report_dir=str(self.root / 'reports'), **variables)
        argv = ['ansible-playbook', '-i', str(self.inventory), str(REPO / 'playbooks/ubuntu_ipv6_disable.yml'),
                '-e', json.dumps(variables)]
        if check:
            argv[0] = str(REPO / 'scripts/safe-ansible-check.sh')
            argv.append('--check')
        result = subprocess.run(argv, env=self.env, cwd=self.root, capture_output=True, text=True, timeout=60)
        (self.root / ('last-output.txt')).write_text(result.stdout + result.stderr)
        return result

    def test_check_apply_and_check_rollback_complete_without_mutations(self):
        for variables in ({}, dict(rollback=True)):
            result = self.execute(variables, check=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('planned', result.stdout)
            self.assertIn('changed=0', result.stdout)
        self.assertFalse((self.root / 'reports').exists())

    def test_verify_runs_to_json_report_without_target_configuration_changes(self):
        result = self.execute(dict(ubuntu_ipv6_disable_mode='verify'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        reports = list((self.root / 'reports').glob('*.json'))
        self.assertTrue(reports)
        report = max((json.loads(p.read_text()) for p in reports), key=lambda r: r['collected_at'])
        self.assertTrue(all(p.stat().st_mode & 0o777 == 0o644 for p in reports))
        self.assertEqual((self.root / 'reports').stat().st_mode & 0o777, 0o755)
        self.assertEqual(report['status'], 'verified')
        self.assertTrue(report['checks']['ok'])
        self.assertIsInstance(report['before']['pending'], type(None))
        self.assertIsInstance(report['checks']['ipv4_services'], list)
        self.assertIsInstance(report['controller_ipv4']['http'], list)
        self.assertFalse(report['dracut_no_network']['exists'])
        self.assertIn('WARNING: dracut configuration', result.stdout)

    def test_dracut_presence_does_not_change_status_or_checks(self):
        reports = []
        for present in (False, True):
            if present:
                self.dracut_config.write_text('fixture\n')
            try:
                result = self.execute(dict(ubuntu_ipv6_disable_mode='verify'), check=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('verified', result.stdout)
                self.assertIn('dracut_no_network', result.stdout)
                self.assertEqual('WARNING: dracut configuration' in result.stdout, not present)
                result = self.execute(dict(ubuntu_ipv6_disable_mode='verify'))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                report = max((json.loads(p.read_text()) for p in (self.root / 'reports').glob('*.json')),
                             key=lambda r: r['collected_at'])
                self.assertEqual(report['dracut_no_network']['exists'], present)
                reports.append(report)
            finally:
                if present:
                    self.dracut_config.unlink()
        self.assertEqual(reports[0]['status'], reports[1]['status'])
        self.assertEqual(reports[0]['checks'], reports[1]['checks'])

    def test_failed_verification_is_reported_and_returns_nonzero(self):
        old = self.sensor.read_text()
        self.sensor.write_text(old.replace("default': 1", "default': 0"))
        try:
            result = self.execute(dict(ubuntu_ipv6_disable_mode='verify'))
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            reports = [json.loads(p.read_text()) for p in (self.root / 'reports').glob('*.json')]
            self.assertTrue(any(r['status'] == 'failed' for r in reports))
        finally:
            self.sensor.write_text(old)

    def test_multiple_targets_and_zero_targets_fail_before_role_execution(self):
        for target in ('decoy_one:decoy_two', 'missing'):
            argv = ['ansible-playbook', '-i', str(self.inventory),
                    str(REPO / 'playbooks/ubuntu_ipv6_disable.yml'), '-e', json.dumps(dict(target_host=target))]
            result = subprocess.run(argv, env=self.env, cwd=self.root, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('Read target observations', result.stdout)


if __name__ == '__main__':
    unittest.main()
