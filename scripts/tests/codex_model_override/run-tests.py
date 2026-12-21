#!/usr/bin/env python3
"""Offline regression tests. Only localhost and temporary files are used.

Never calls Codex, sudo, deployment tasks or a real host. Smoke tests import
production tasks with a fixture executable and become=False at the task level.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest

import yaml

REPO = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
ROLES = ('incident_inspect', 'recovery_exec')


class OverrideTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='codex-model-test-')
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        config = self.work / 'ansible.cfg'
        config.write_text('[defaults]\nroles_path = ' + str(REPO / 'roles')
                          + '\nretry_files_enabled = False\ninterpreter_python = /usr/bin/python3\n')
        self.env = {**os.environ, 'ANSIBLE_CONFIG': str(config),
                    'ANSIBLE_LOCAL_TEMP': str(self.work / 'local'),
                    'ANSIBLE_REMOTE_TEMP': str(self.work / 'remote'),
                    'ANSIBLE_NOCOLOR': '1', 'ANSIBLE_STDOUT_CALLBACK': 'default'}

    def run_play(self, tasks, variables=None, check=False, verbose=False):
        play = [{'name': 'Offline fixture', 'hosts': 'localhost',
                 'connection': 'local', 'gather_facts': False,
                 'vars': variables or {}, 'tasks': tasks}]
        path = self.work / 'play.yml'
        path.write_text(yaml.safe_dump(play, allow_unicode=True))
        command = ['ansible-playbook', '-i', 'localhost,', str(path)]
        if check:
            command.append('--check')
        if verbose:
            command.append('-vvv')
        return subprocess.run(command, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=60)

    def test_render_bytes_and_toml(self):
        # Use the actual template module, including Ansible's Jinja settings.
        tasks = []
        for role in ROLES:
            for label, model in [('empty', ''), ('override', 'gpt-6.1-sol')]:
                tasks.append({'name': f'Render {role} {label}',
                              'ansible.builtin.template': {
                                  'src': str(REPO / f'roles/{role}/templates/codex-config.toml.j2'),
                                  'dest': str(self.work / f'{role}-{label}.toml'), 'mode': '0600'},
                              'vars': {f'{role}_codex_model_override': model}})
        result = self.run_play(tasks)
        self.assertEqual(result.returncode, 0, result.stdout)
        for role in ROLES:
            baseline = (HERE / f'fixtures/{role}.toml').read_bytes()
            for label, prefix in [('empty', b''), ('override', b'model = "gpt-6.1-sol"\n')]:
                actual = (self.work / f'{role}-{label}.toml').read_bytes()
                self.assertEqual(actual, prefix + baseline)
                parsed = tomllib.loads(actual.decode())
                self.assertEqual(parsed.get('model'), 'gpt-6.1-sol' if prefix else None)

    def test_validation(self):
        invalid = ['a"b', 'abc\n', 'ab\ncd', 'a b', 'a' * 65,
                   None, 123, True, False, [], {}, '-abc', 'é']
        valid = ['', 'gpt-6.1-sol', 'A' + 'a' * 63, 'Z_0.1-a']
        for role in ROLES:
            task = yaml.safe_load((REPO / f'roles/{role}/tasks/main.yml').read_text())[0]
            self.assertIn('ansible.builtin.assert', task)
            for check in (False, True):
                for value in invalid + valid:
                    with self.subTest(role=role, check=check, value=value):
                        result = self.run_play([task], {f'{role}_codex_model_override': value}, check)
                        self.assertEqual(result.returncode == 0, value in valid, result.stdout)
                        if value in invalid:
                            self.assertIn('Codex model override must be empty', result.stdout)

    def test_whole_roles_check(self):
        # All deployment tasks must skip: no sudo, users, keys, files or targets.
        for role in ROLES:
            result = self.run_play([{'name': 'Run guarded role', 'ansible.builtin.import_role': {'name': role}}],
                                   {'recovery_exec_setup_targets': False}, check=True)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertNotIn('"rc":', result.stdout)
            self.assertIn('changed=0', result.stdout)

    def test_smoke_fixtures(self):
        for role in ROLES:
            source = yaml.safe_load((REPO / f'roles/{role}/tasks/codex_smoke.yml').read_text())
            main = yaml.safe_load((REPO / f'roles/{role}/tasks/main.yml').read_text())
            self.assertEqual(main[-1]['ansible.builtin.import_tasks'], 'codex_smoke.yml')
            command = source[0]['block'][0]
            self.assertEqual(command['become_user'], '{{ ' + role + '_user }}')
            self.assertTrue(command['become'])
            self.assertEqual(command['environment']['HOME'], '{{ ' + role + '_home }}')
            defaults = yaml.safe_load((REPO / f'roles/{role}/defaults/main.yml').read_text())
            self.assertEqual(defaults[f'{role}_codex_model_override'], '')
            self.assertEqual(command['ansible.builtin.command']['argv'], [
                '/usr/bin/timeout', '300',
                '{{ ' + role + '_codex_wrapper }}', 'exec', '--cd',
                '{{ ' + role + '_workspace }}', 'OKとだけ答えて'])
            for case, rc, response, banner, check in [
                ('success', 0, 'PRIVATE_RESPONSE OK', 'gpt-6.1-sol', False),
                ('failure', 9, 'PRIVATE_RESPONSE OK', 'gpt-6.1-sol', False),
                ('no_response', 0, '', 'gpt-6.1-sol', False),
                ('whitespace', 0, '   ', 'gpt-6.1-sol', False),
                ('non_ok_response', 0, 'PRIVATE_RESPONSE hello', 'gpt-6.1-sol', False),
                ('no_model', 0, 'PRIVATE_RESPONSE OK', '', False),
                ('check', 0, 'PRIVATE_RESPONSE OK', 'gpt-6.1-sol', True),
            ]:
                with self.subTest(role=role, case=case):
                    called = self.work / 'called'
                    called.unlink(missing_ok=True)
                    fixture = self.work / 'wrapper'
                    fixture.write_text('#!/usr/bin/python3\nimport pathlib, sys\n'
                                       + f'pathlib.Path({str(called)!r}).touch()\n'
                                       + f'print({response!r})\n'
                                       + f'print({("PRIVATE_BANNER\nmodel: " + banner) if banner else "PRIVATE_BANNER"!r}, file=sys.stderr)\n'
                                       + f'sys.exit({rc})\n')
                    fixture.chmod(0o700)
                    tasks = copy.deepcopy(source)
                    tasks[0]['block'][0]['become'] = False
                    variables = {**defaults, f'{role}_codex_wrapper': str(fixture),
                                 f'{role}_workspace': str(self.work)}
                    result = self.run_play(tasks, variables, check, verbose=True)
                    self.assertEqual(result.returncode == 0,
                                     check or (rc == 0 and bool(response.strip())), result.stdout)
                    self.assertEqual(called.exists(), not check)
                    self.assertNotIn('PRIVATE_RESPONSE', result.stdout)
                    self.assertNotIn('PRIVATE_BANNER', result.stdout)
                    if not check:
                        self.assertIn(f'"rc": {rc}', result.stdout)
                        self.assertIn('"contains_ok": ' + str('OK' in response).lower(), result.stdout)
                        self.assertIn('"model": ' + json.dumps(banner), result.stdout)
                        self.assertNotIn('"stdout":', result.stdout)
                        self.assertNotIn('"stderr":', result.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
