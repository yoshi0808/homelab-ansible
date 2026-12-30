#!/usr/bin/env python3
"""Offline contract tests; only the fixed PATH line is changed in the test copy."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROLE = Path(__file__).resolve().parents[1]
SOURCE = ROLE / 'files/homelab-investigate-quory'
PATH_LINE = 'readonly PATH=/usr/sbin:/usr/bin:/sbin:/bin'
SHOW = ['systemctl', '--no-pager', 'show',
        '--property=Id,LoadState,ActiveState,SubState,UnitFileState,ActiveEnterTimestamp,NRestarts',
        'semaphore.service', 'recovery-probe.service', 'recovery-io.service',
        'corosync-qnetd.service', 'chrony.service', 'ssh.service']
STATE = ['systemctl', '--no-pager', 'is-system-running']
FAILED = ['systemctl', '--no-pager', '--full', 'list-units', '--failed', '--all']
TIMERS = ['systemctl', '--no-pager', '--full', 'list-timers', '--all']
BOOT = [['uptime', '-s'], ['uname', '-r'], ['test', '-e', '/run/reboot-required']]
PACKAGES = ['cat', '/run/reboot-required.pkgs']
PACKAGES_EXISTS = ['test', '-e', '/run/reboot-required.pkgs']
CALLS = {'boot': BOOT, 'failed': [STATE, FAILED], 'services': [SHOW],
         'timers': [TIMERS], 'disk': [['df', '-h']], 'memory': [['free', '-h']],
         'load': [['uptime']]}
OUTPUTS = {'boot': '2026-12-30 09:00:00\nfixture-kernel\nreboot-required: no\n',
           'failed': 'running\nfixture-failed-units\n',
           'services': 'Id=fixture.service\nLoadState=not-found\n',
           'timers': 'fixture-timers JST\n', 'disk': 'fixture-disk\n',
           'memory': 'fixture-memory\n', 'load': 'fixture-load\n'}


class QuoryCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.log = self.root / 'calls.jsonl'
        self.script = self.root / 'check'
        text = getattr(self, 'source_override', SOURCE.read_text())
        self.assertEqual(text.count(PATH_LINE), 1)
        self.script.write_text(text.replace(PATH_LINE, f'readonly PATH={self.bin}'))
        self.script.chmod(0o755)

    def invoke(self, args, *, overrides=None, env=None):
        responses = {
            tuple(BOOT[0]): [0, '2026-12-30 09:00:00\n'],
            tuple(BOOT[1]): [0, 'fixture-kernel\n'],
            tuple(BOOT[2]): [1, ''], tuple(PACKAGES): [0, 'fixture-package\n'],
            tuple(PACKAGES_EXISTS): [0, ''],
            tuple(STATE): [0, 'running\n'], tuple(FAILED): [0, 'fixture-failed-units\n'],
            tuple(SHOW): [0, OUTPUTS['services']], tuple(TIMERS): [0, OUTPUTS['timers']],
            ('df', '-h'): [0, OUTPUTS['disk']], ('free', '-h'): [0, OUTPUTS['memory']],
            ('uptime',): [0, OUTPUTS['load']],
        }
        responses.update(overrides or {})
        table = {'\0'.join(key): value for key, value in responses.items()}
        stub = (
            '#!/usr/bin/python3\nimport json, os, pathlib, sys\n'
            f'with open({str(self.log)!r}, "a") as out:\n'
            '    out.write(json.dumps([pathlib.Path(sys.argv[0]).name, sys.argv[1:], dict(os.environ)]) + "\\n")\n'
            f'table = {table!r}\n'
            'key = "\\0".join([pathlib.Path(sys.argv[0]).name, *sys.argv[1:]])\n'
            'code, output = table.get(key, [98, "unexpected argv\\n"])\n'
            'sys.stdout.write(output)\nsys.exit(code)\n'
        )
        for name in ('uptime', 'uname', 'test', 'cat', 'systemctl', 'df', 'free'):
            path = self.bin / name
            path.write_text(stub)
            path.chmod(0o755)
        self.log.unlink(missing_ok=True)
        result = subprocess.run([str(self.script), *args], capture_output=True, text=True,
                                env={'PATH': '/untrusted', **(env or {})}, timeout=10)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        # Python may add LC_CTYPE during its own locale coercion at startup.
        for _, _, environment in calls:
            self.assertEqual({k: v for k, v in environment.items() if k != 'LC_CTYPE'},
                             {'PATH': str(self.bin), 'LC_ALL': 'C', 'TZ': 'Asia/Tokyo'})
        return result, [[name, *args] for name, args, _ in calls]

    def test_all_checks_exact_output_and_argv(self):
        for check in CALLS:
            with self.subTest(check=check):
                result, calls = self.invoke([check])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, OUTPUTS[check])
                self.assertEqual(result.stderr, '')
                self.assertEqual(calls, CALLS[check])

    def test_invalid_arguments_execute_nothing(self):
        invalid = [[], ['unknown'], [''], ['BOOT'], ['--help'], ['$(id)'], ['boot;id']]
        for check in CALLS:
            invalid.extend([[check, 'extra'], [check, ''], [check + '\n'], [' ' + check],
                            [check + ' '], [check + '\t'], [check + '\r'], [check + '\nx']])
        for args in invalid:
            with self.subTest(args=args):
                result, calls = self.invoke(args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('denied:', result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertEqual(calls, [])

    def test_reboot_required_includes_packages(self):
        result, calls = self.invoke(['boot'], overrides={tuple(BOOT[2]): [0, '']})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, OUTPUTS['boot'].replace(
            'no\n', 'yes\nreboot-required-packages:\nfixture-package\n'))
        self.assertEqual(calls, BOOT + [PACKAGES_EXISTS, PACKAGES])

    def test_reboot_required_without_packages_succeeds(self):
        result, calls = self.invoke(['boot'], overrides={
            tuple(BOOT[2]): [0, ''], tuple(PACKAGES_EXISTS): [1, '']})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, OUTPUTS['boot'].replace(
            'no\n', 'yes\nreboot-required-packages: (not present)\n'))
        self.assertEqual(result.stderr, '')
        self.assertEqual(calls, BOOT + [PACKAGES_EXISTS])

    def test_existing_unreadable_packages_fails(self):
        result, calls = self.invoke(['boot'], overrides={
            tuple(BOOT[2]): [0, ''], tuple(PACKAGES): [1, '']})
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('(not present)', result.stdout)
        self.assertEqual(calls, BOOT + [PACKAGES_EXISTS, PACKAGES])

    def test_each_command_failure_is_nonzero(self):
        for check, commands in CALLS.items():
            for command in commands + ([PACKAGES_EXISTS, PACKAGES] if check == 'boot' else []):
                with self.subTest(check=check, command=command):
                    overrides = {tuple(BOOT[2]): [0, ''], tuple(command): [42, 'fixture-error\n']}
                    result, calls = self.invoke([check], overrides=overrides)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(command, calls)
                    self.assertEqual(calls[-1], command)

    def test_failed_state_code_matrix(self):
        accepted = {('running', 0), *((s, 1) for s in
                    ('initializing', 'starting', 'degraded', 'maintenance', 'stopping'))}
        for state in ('running', 'initializing', 'starting', 'degraded', 'maintenance',
                      'stopping', '', 'offline', 'unknown', 'surprise', 'running\nunknown', ' running'):
            for code in (0, 1, 2, 42):
                with self.subTest(state=state, code=code):
                    result, calls = self.invoke(['failed'], overrides={tuple(STATE): [code, state + '\n']})
                    if (state, code) in accepted:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, state + '\nfixture-failed-units\n')
                        self.assertEqual(calls, [STATE, FAILED])
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(calls, [STATE])

    def test_caller_environment_is_discarded(self):
        startup = self.root / 'startup'
        marker = self.root / 'startup-ran'
        startup.write_text(f'echo injected > {marker}\n')
        poison = {'LC_ALL': 'POSIX', 'LANG': 'ja_JP.UTF-8', 'LANGUAGE': 'ja',
                  'TZ': 'UTC', 'SYSTEMD_HOST': 'fixture.invalid', 'SYSTEMD_PAGER': '/untrusted',
                  'SYSTEMD_BUS_ADDRESS': 'invalid', 'SYSTEMD_COLORS': '1',
                  'SYSTEMD_UNIT_PATH': '/untrusted', 'SYSTEMD_OFFLINE': '1',
                  'DBUS_SYSTEM_BUS_ADDRESS': 'invalid', 'PAGER': '/untrusted',
                  'COLUMNS': '1', 'LINES': '1', 'TERM': 'dumb', 'POSIXLY_CORRECT': '1',
                  'DF_BLOCK_SIZE': '1', 'BLOCK_SIZE': '1', 'TIME_STYLE': 'invalid',
                  'BASH_ENV': str(startup), 'ENV': str(startup), 'SHELLOPTS': 'xtrace',
                  'BASHOPTS': 'extdebug', 'IFS': 'x',
                  'BASH_FUNC_run%%': '() { echo injected; }'}
        for check in CALLS:
            with self.subTest(check=check):
                result, calls = self.invoke([check], env=poison)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, OUTPUTS[check])
                self.assertEqual(result.stderr, '')
                self.assertEqual(calls, CALLS[check])
        self.assertFalse(marker.exists())


class IntegrationTests(unittest.TestCase):
    def test_readonly_script(self):
        text = SOURCE.read_text()
        self.assertTrue(text.startswith('#!/bin/bash -p\n'))
        for forbidden in ('sudo', 'journalctl', 'systemctl status', 'eval ', 'source ',
                          'tee ', 'touch ', 'rm ', 'systemctl start', 'systemctl restart'):
            self.assertNotIn(forbidden, text)
        self.assertNotIn('>>', text)
        self.assertNotRegex(text, r'(?m)^\s*[^#\n]*>(?!&2)')
        self.assertEqual(subprocess.run(['/bin/bash', '-n', str(SOURCE)], capture_output=True).returncode, 0)

    def test_deployment_drift_and_codex_exclusion(self):
        tasks = yaml.safe_load((ROLE / 'tasks/main.yml').read_text())
        matches = [t for t in tasks if t.get('ansible.builtin.copy', {}).get('src') == SOURCE.name]
        self.assertEqual(len(matches), 1)
        task = matches[0]
        self.assertEqual(task['ansible.builtin.copy'], {
            'src': SOURCE.name, 'dest': '/usr/local/bin/' + SOURCE.name,
            'owner': 'root', 'group': 'root', 'mode': '0755'})
        self.assertEqual(task['when'], 'not ansible_check_mode')
        self.assertTrue(task['become'])
        self.assertEqual(task['tags'], ['destructive'])
        catalog = yaml.safe_load((ROLE.parent / 'deployment_drift_check/defaults/main.yml').read_text())
        entries = [e for e in catalog['deployment_drift_check_files'] if e['src'].endswith('/' + SOURCE.name)]
        self.assertEqual(entries, [{'hosts': ['quory'], 'src': 'roles/recovery_exec/files/' + SOURCE.name,
                                    'dest': task['ansible.builtin.copy']['dest'],
                                    'playbook': 'playbooks/recovery_exec_setup.yml'}])
        self.assertIn('Do not call `homelab-investigate-quory`', (ROLE / 'templates/AGENTS.md.j2').read_text())


class MutationTests(unittest.TestCase):
    def test_deliberately_broken_copies_fail_contract_tests(self):
        text = SOURCE.read_text()
        mutations = [
            ('arity', '[[ $# != 1 ]]', '[[ $# == 0 ]]', 'test_invalid_arguments_execute_nothing'),
            ('failure masking', 'set -euo pipefail', 'set -uo pipefail', 'test_each_command_failure_is_nonzero'),
            ('environment', '/usr/bin/env -i ', '/usr/bin/env ', 'test_caller_environment_is_discarded'),
            ('startup injection', '#!/bin/bash -p', '#!/bin/bash', 'test_caller_environment_is_discarded'),
            ('state/code mismatch', 'running:0|initializing:1', 'running:1|initializing:1', 'test_failed_state_code_matrix'),
            ('package failure', 'run cat /run/reboot-required.pkgs', 'run cat /run/reboot-required.pkgs || true',
             'test_each_command_failure_is_nonzero'),
            ('service property', 'ActiveEnterTimestamp,NRestarts', 'ActiveEnterTimestamp', 'test_all_checks_exact_output_and_argv'),
            ('timer argv', 'list-timers --all', 'list-timers', 'test_all_checks_exact_output_and_argv'),
        ]
        for name, before, after, method in mutations:
            with self.subTest(mutation=name):
                self.assertEqual(text.count(before), 1)
                case = QuoryCheckTests(method)
                case.source_override = text.replace(before, after)
                result = unittest.TestResult()
                case.run(result)
                self.assertTrue(result.failures, f'{name}: mutant escaped; errors={result.errors}')


if __name__ == '__main__':
    unittest.main()
