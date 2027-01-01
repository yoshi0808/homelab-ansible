"""Fake API and CLI with real /tmp file publication; never connect to hosts."""
import contextlib
import copy
import fcntl
import importlib.util
import io
import json
import os
from pathlib import Path
import pwd
import secrets
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error
import yaml

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location('operator_token', Path(__file__).with_name('semaphore-operator-token.py'))
m = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(m)
PROBE_SPEC = importlib.util.spec_from_file_location('operator_token_ansy_probe', Path(__file__).with_name('test_ansy_operator_token.py'))
probe = importlib.util.module_from_spec(PROBE_SPEC); PROBE_SPEC.loader.exec_module(probe)


class Fake:
    def __init__(self):
        self.user = None; self.member = None; self.tokens = {}; self.calls = []; self.cli_calls = []
        self.fail = None

    def api(self, cfg, token, method, path, payload=None):
        self.calls.append((method, path))
        if path == self.fail: raise RuntimeError(token)
        if path == '/projects': return [{'id': 1, 'name': 'project'}]
        if path == '/users':
            if method == 'GET': return [self.user] if self.user else []
            self.user = {k: v for k, v in payload.items() if k != 'password'}; self.user['id'] = 2
            return None
        if path == '/project/1/users':
            if method == 'POST': self.member = {'id': 2, 'role': payload['role']}; return None
            return [self.member] if self.member else []
        if path == '/users/2' and method == 'DELETE': self.user = None; self.member = None; self.tokens.clear(); return None
        if token not in self.tokens or self.tokens[token]['expired']: raise m.InvalidToken('invalid')
        if path == '/user': return self.user
        if path == '/user/tokens': return copy.deepcopy(list(self.tokens.values()))
        if path.startswith('/user/tokens/'):
            prefix = path.rsplit('/', 1)[-1]
            for value in list(self.tokens):
                if value.startswith(prefix): del self.tokens[value]
            return None
        raise RuntimeError('unexpected fake route')

    def mint(self, argv, **kwargs):
        self.cli_calls.append(argv)
        value = secrets.token_hex(32)
        self.tokens[value] = {'id': value[:8], 'name': argv[argv.index('--name') + 1], 'expired': False, 'user_id': 2}
        return subprocess.CompletedProcess(argv, 0, value, '')


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp'); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.owner = pwd.getpwuid(os.getuid())
        self.path = self.root / 'credentials/token'
        self.cfg = {'owner': self.owner.pw_name, 'kinds': {'test-kind': {'username': 'fixture-runner', 'path': str(self.path)}},
                    'kind': '', 'action': 'ensure', 'api_url': 'https://fake.invalid/api', 'project_name': 'project',
                    'binary': '/fake/semaphore', 'config': '/fake/config', 'admin_file': '/fake/admin',
                    'lock': str(self.root / 'lock'), 'shared_script': str(ROOT / 'roles/semaphore_upgrade/files/semaphore-upgrade-detached.py')}
        self.fake = Fake()
        self.stack = contextlib.ExitStack(); self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(m, 'api', side_effect=self.fake.api))
        self.stack.enter_context(patch.object(m.subprocess, 'run', side_effect=self.fake.mint))
        original = m.shared
        def load(path):
            shared = original(path); shared.smoke_token = lambda p: secrets.token_hex(32); return shared
        self.stack.enter_context(patch.object(m, 'shared', side_effect=load))

    def test_create_idempotence_rotate_missing_and_revoked_revoke(self):
        self.assertTrue(m.execute(self.cfg)['changed'])
        first = self.path.read_text(); metadata = self.path.stat()
        self.assertEqual(metadata.st_mode & 0o777, 0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        self.assertNotIn('--ttl', self.fake.cli_calls[0])
        self.assertFalse(m.execute(self.cfg)['changed'])
        self.assertEqual(self.path.stat().st_ino, metadata.st_ino)
        self.path.unlink(); self.assertTrue(m.execute(self.cfg)['changed'])
        self.assertNotIn(first, self.fake.tokens)
        self.fake.tokens[self.path.read_text()]['expired'] = True
        self.assertTrue(m.execute(self.cfg)['changed'])
        self.assertEqual(len([r for r in self.fake.tokens.values() if not r['expired']]), 1)
        self.cfg.update(action='revoke', kind='test-kind')
        self.assertTrue(m.execute(self.cfg)['changed']); self.assertFalse(self.path.exists())
        self.assertFalse(m.execute(self.cfg)['changed'])

    def test_conflict_does_not_mint(self):
        self.fake.user = {**m.identity(self.cfg['kinds']['test-kind']), 'id': 2, 'admin': True}
        with self.assertRaises(RuntimeError): m.execute(self.cfg)
        self.assertFalse(self.fake.cli_calls); self.assertFalse(self.path.exists())
        self.fake.user['admin'] = False; self.fake.member = {'id': 2, 'role': 'owner'}
        with self.assertRaises(RuntimeError): m.execute(self.cfg)
        self.assertFalse(self.fake.cli_calls)

    def test_revoke_user_without_project_membership(self):
        self.fake.user = {**m.identity(self.cfg['kinds']['test-kind']), 'id': 2}
        self.cfg.update(action='revoke', kind='test-kind')
        self.assertTrue(m.execute(self.cfg)['changed'])
        self.assertIsNone(self.fake.user)
        self.assertFalse(self.path.exists())
        self.assertIn(('DELETE', '/users/2'), self.fake.calls)
        self.assertFalse(any(method == 'POST' for method, path in self.fake.calls))
        self.assertFalse(self.fake.cli_calls)

    def test_revoke_rejects_wrong_role_admin_or_identity(self):
        m.execute(self.cfg)
        original_user = copy.deepcopy(self.fake.user)
        before_file = self.path.read_bytes(); before_tokens = copy.deepcopy(self.fake.tokens)
        self.cfg.update(action='revoke', kind='test-kind')
        for change, member, error in (({}, {'id': 2, 'role': 'owner'}, 'project role differs'),
                                      ({'admin': True}, None, 'user identity differs'),
                                      ({'email': 'different@invalid.local'}, None, 'user identity differs')):
            with self.subTest(change=change, member=member):
                self.fake.user = {**original_user, **change}; self.fake.member = member
                before_user = copy.deepcopy(self.fake.user); before_calls = len(self.fake.calls)
                with self.assertRaisesRegex(RuntimeError, error): m.execute(self.cfg)
                self.assertEqual(self.fake.user, before_user)
                self.assertEqual(self.fake.member, member)
                self.assertEqual(self.path.read_bytes(), before_file)
                self.assertEqual(self.fake.tokens, before_tokens)
                self.assertFalse(any(method in ('DELETE', 'POST') for method, path in self.fake.calls[before_calls:]))

    def test_verify_failure_keeps_old_file(self):
        m.execute(self.cfg); before = self.path.read_bytes()
        self.fake.tokens[self.path.read_text()]['expired'] = True
        original = self.fake.api
        def api(*args, **kwargs):
            if args[3] == '/projects' and args[1] in self.fake.tokens: return []
            return original(*args, **kwargs)
        with patch.object(m, 'api', side_effect=api), self.assertRaises(RuntimeError): m.execute(self.cfg)
        self.assertEqual(self.path.read_bytes(), before)

    def test_identity_conflict_and_ambiguous_api_failure_do_not_mint(self):
        self.fake.user = {**m.identity(self.cfg['kinds']['test-kind']), 'id': 2, 'email': 'different@invalid.local'}
        with self.assertRaises(RuntimeError): m.execute(self.cfg)
        self.assertFalse(self.fake.cli_calls)
        self.fake.user = None
        m.execute(self.cfg); before = self.path.read_bytes(); count = len(self.fake.cli_calls)
        self.fake.fail = '/user'
        with self.assertRaises(RuntimeError): m.execute(self.cfg)
        self.assertEqual(len(self.fake.cli_calls), count)
        self.assertEqual(self.path.read_bytes(), before)

    def test_revoke_absent_parent_and_failed_delete(self):
        self.cfg.update(action='revoke', kind='test-kind')
        self.assertFalse(m.execute(self.cfg)['changed'])
        self.cfg['action'] = 'ensure'; m.execute(self.cfg)
        before = self.path.read_bytes(); self.cfg['action'] = 'revoke'
        self.fake.fail = '/users/2'
        with self.assertRaises(RuntimeError): m.execute(self.cfg)
        self.assertEqual(self.path.read_bytes(), before)

    def test_prune_failure_retry_cleans_old_active_tokens(self):
        m.execute(self.cfg); self.path.unlink()
        old_api = self.fake.api
        def fail_delete(*args, **kwargs):
            if args[2] == 'DELETE': raise RuntimeError('offline')
            return old_api(*args, **kwargs)
        with patch.object(m, 'api', side_effect=fail_delete), self.assertRaises(RuntimeError): m.execute(self.cfg)
        self.assertEqual(len([r for r in self.fake.tokens.values() if not r['expired']]), 2)
        self.assertTrue(m.execute(self.cfg)['changed'])
        self.assertEqual(len([r for r in self.fake.tokens.values() if not r['expired']]), 1)

    def test_symlink_and_lock_rejected(self):
        self.path.parent.mkdir(); target = self.root / 'outside'; target.write_text('sentinel'); self.path.symlink_to(target)
        with self.assertRaises(RuntimeError): m.execute(self.cfg)
        self.assertEqual(target.read_text(), 'sentinel'); self.assertFalse(self.fake.cli_calls)
        self.path.unlink()
        with open(self.cfg['lock'], 'w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError): m.execute(self.cfg)
        self.assertFalse(self.fake.cli_calls)

    def test_prefix_collision_and_invalid_token_list_do_not_delete(self):
        m.execute(self.cfg)
        value = self.path.read_text()
        self.fake.tokens[secrets.token_hex(32)] = {'id': value[:8], 'name': 'other', 'expired': False, 'user_id': 2}
        before = len([c for c in self.fake.calls if c[0] == 'DELETE'])
        with self.assertRaises(RuntimeError): m.execute(self.cfg)
        self.assertEqual(len([c for c in self.fake.calls if c[0] == 'DELETE']), before)

    def test_directory_mode_is_preserved_and_parent_symlink_rejected(self):
        self.path.parent.mkdir(mode=0o755)
        m.execute(self.cfg)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o755)
        self.path.unlink(); self.path.parent.rmdir()
        other = self.root / 'other'; other.mkdir()
        self.path.parent.symlink_to(other, target_is_directory=True)
        with self.assertRaises((OSError, RuntimeError)): m.execute(self.cfg)
        self.assertFalse(list(other.iterdir()))

    def test_atomic_publish_failure_leaves_original(self):
        m.execute(self.cfg); old = self.path.read_bytes()
        self.fake.tokens[self.path.read_text()]['expired'] = True
        with patch.object(m.os, 'replace', side_effect=OSError('rename failed')), self.assertRaises(OSError):
            m.execute(self.cfg)
        self.assertEqual(self.path.read_bytes(), old)
        self.assertFalse(list(self.path.parent.glob('.operator-token-*')))

    def test_kind_selection_and_revoke_leave_other_files_untouched(self):
        m.execute(self.cfg)
        other = self.root / 'other-token'; value = secrets.token_hex(32); other.write_text(value)
        self.cfg['kinds']['other'] = {'username': 'another-runner', 'path': str(other)}
        with patch.object(m, 'ensure', return_value=False) as ensure:
            self.assertFalse(m.execute(self.cfg)['changed'])
            self.assertEqual(ensure.call_count, 2)
        self.cfg.update(action='revoke', kind='test-kind')
        m.execute(self.cfg)
        self.assertEqual(other.read_text(), value)

    def test_operation_validation_and_sanitized_failure(self):
        for change in ({'action': 'revoke'}, {'kind': 'unknown'}, {'action': 'bad'}):
            with self.subTest(change=change), self.assertRaises(RuntimeError): m.execute({**self.cfg, **change})
        path = self.root / 'input'; path.write_text(json.dumps(self.cfg))
        value = secrets.token_hex(32); out, err = io.StringIO(), io.StringIO()
        with patch.object(m, 'execute', side_effect=RuntimeError(value)), patch.object(sys, 'argv', ['helper', str(path)]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(m.main(), 1)
        self.assertNotIn(value, out.getvalue() + err.getvalue())


class LocalAnsible(unittest.TestCase):
    def test_catalog_offers_every_token_kind(self):
        kinds = yaml.safe_load((ROOT / 'roles/semaphore_operator_token/defaults/main.yml').read_text())['semaphore_operator_token_kinds']
        catalog = yaml.safe_load((ROOT / 'roles/semaphore_templates/defaults/main.yml').read_text())['semaphore_templates_catalog']
        entry, = [e for e in catalog if e['playbook'] == 'playbooks/semaphore_operator_token.yml']
        survey, = [s for s in entry['survey_vars'] if s['name'] == 'token_kind']
        self.assertEqual({v['value'] for v in survey['values']}, set(kinds))
        for field in ('username', 'path'):
            self.assertEqual(len({k[field] for k in kinds.values()}), len(kinds))

    def test_real_command_no_log_cleanup_and_unchanged_result(self):
        role = ROOT / 'roles/semaphore_operator_token'
        tasks = yaml.safe_load((role / 'tasks/main.yml').read_text())
        outer = next(t for t in tasks if 'block' in t)
        operation = copy.deepcopy([t for t in outer['block'] if t['name'] in
                                  ('Allocate private operation inputs', 'Run credential operation with private inputs')])
        nested = next(t for t in operation if 'block' in t)
        nested['block'][0]['ansible.builtin.copy'].update(owner=str(os.getuid()), group=str(os.getgid()))
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            helper = Path(tmp) / 'helper'; value = secrets.token_hex(32)
            operation[0]['ansible.builtin.tempfile']['path'] = tmp
            defaults = yaml.safe_load((role / 'defaults/main.yml').read_text())
            play = Path(tmp) / 'command.yml'
            play.write_text(yaml.safe_dump([{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                'vars': {**defaults, 'role_path': str(role), 'inventory_hostname': 'ansy', 'semaphore_operator_token_script': str(helper)},
                'tasks': [tasks[0], *operation]}]))
            for fails in (False, True):
                helper.write_text('#!/usr/bin/env python3\nimport json,sys\n' +
                                  (f'print({value!r}); sys.exit(1)\n' if fails else
                                   'print(json.dumps({"changed": False, "summary": "completed"}))\n'))
                helper.chmod(0o700)
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], cwd=ROOT, capture_output=True, text=True)
                self.assertEqual(result.returncode != 0, fails, result.stdout + result.stderr)
                self.assertNotIn(value, result.stdout + result.stderr)
                self.assertFalse(list(Path(tmp).glob('semaphore-operator-token-*')))
                if not fails: self.assertIn('changed=0', result.stdout)

    def test_check_mode_without_helper_or_any_mutation(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            root = Path(tmp); marker = root / 'must-not-exist'
            play = root / 'check.yml'
            play.write_text(yaml.safe_dump([{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                'vars': {'inventory_hostname': 'ansy', 'semaphore_operator_token_script': str(marker)},
                'roles': ['semaphore_operator_token']}]))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play), '--check'], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('no credentials or files changed', result.stdout)
            self.assertFalse(marker.exists())
    def test_actual_input_expression_consumes_default_paths_and_types(self):
        role = ROOT / 'roles/semaphore_operator_token'
        defaults = yaml.safe_load((role / 'defaults/main.yml').read_text())
        tasks = yaml.safe_load((role / 'tasks/main.yml').read_text())
        outer = next(t for t in tasks if 'block' in t)
        nested = next(t for t in outer['block'] if 'block' in t)
        task = copy.deepcopy(nested['block'][0])
        task['ansible.builtin.copy'].update(owner=str(os.getuid()), group=str(os.getgid()))
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            dest = tmp + '/inputs'
            values = {**defaults, 'role_path': str(role), 'inventory_hostname': 'ansy', 'token_kind': None,
                      'semaphore_operator_token_inputs': {'path': dest}}
            play = Path(tmp) / 'render.yml'
            play.write_text(yaml.safe_dump([{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                'vars': values, 'tasks': [tasks[0], task, {'name': 'Read inputs', 'ansible.builtin.slurp': {'src': dest}, 'register': 'inputs'},
                {'name': 'Consume input types', 'ansible.builtin.assert': {'fail_msg': '{{ (inputs.content | b64decode | from_json).api_url }}', 'that': [
                    '(inputs.content | b64decode | from_json).kinds is mapping',
                    '(inputs.content | b64decode | from_json).kinds["semaphore-upgrade"].path == "/home/yoshi/.semaphore/semaphore-upgrade-token"',
                    '(inputs.content | b64decode | from_json).kinds["monitoring-update"].path == "/home/yoshi/.semaphore/monitoring-update-token"',
                    '(inputs.content | b64decode | from_json).kinds["monitoring-update"].username == "monitoring-update-runner"',
                    '(inputs.content | b64decode | from_json).kinds["confirm-run"].path == "/home/yoshi/.semaphore/confirm-run-token"',
                    '(inputs.content | b64decode | from_json).kinds["confirm-run"].username == "confirm-run-runner"',
                    '(inputs.content | b64decode | from_json).kinds | length == 4',
                    '(inputs.content | b64decode | from_json).kind == ""',
                    '(inputs.content | b64decode | from_json).action == "ensure"',
                    '(inputs.content | b64decode | from_json).api_url == "https://ansy.internal:3000/api"',
                    '(inputs.content | b64decode | from_json).binary == "/usr/bin/semaphore"',
                    '(inputs.content | b64decode | from_json).admin_file | length > 0']}}]}]))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class SudoUserChild(unittest.TestCase):
    def test_missing_sudo_user_stops_before_inputs_or_api(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(probe.socket, 'gethostname', return_value='ansy'), \
                patch.object(probe.os, 'geteuid', return_value=0):
            with self.assertRaisesRegex(RuntimeError, 'SUDO_USER required'):
                probe.run(SimpleNamespace(run_on_ansy=True))

    def test_child_identity_environment_and_failure_cleanup(self):
        caller = SimpleNamespace(pw_name='fixture-caller', pw_uid=1234, pw_gid=1235,
                                 pw_dir='/home/fixture-caller', pw_shell='/bin/sh')
        with tempfile.TemporaryDirectory(prefix='semaphore-operator-token-ansy-', dir='/tmp') as tmp:
            variables = Path(tmp) / 'vars.json'
            variables.write_text(json.dumps({'semaphore_operator_token_owner': caller.pw_name,
                'semaphore_operator_token_kinds': {k: {'username': k, 'path': str(Path(tmp) / k)}
                                                  for k in ('semaphore-upgrade', 'operator-token')}}))
            def unpublished(*args):
                raise RuntimeError('fixture has no published token')
            fake = SimpleNamespace(shared=lambda path: SimpleNamespace(smoke_token=lambda path: secrets.token_hex(32)),
                                   api=lambda *args: [], unique=lambda *args, **kwargs: None,
                                   token_file=unpublished)
            spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
            args = SimpleNamespace(run_on_ansy=True, vars_file=str(variables), api_url='https://fake.invalid/api',
                                   admin_file='/fake/admin', ansible_playbook='/fake/ansible-playbook')
            output = io.StringIO()
            with patch.dict(os.environ, {'SUDO_USER': caller.pw_name, 'HOME': '/root', 'XDG_CONFIG_HOME': '/root/config',
                                         'ANSIBLE_VAULT_PASSWORD_FILE': '/root/vault'}, clear=True), \
                    patch.object(probe.socket, 'gethostname', return_value='ansy'), \
                    patch.object(probe.os, 'geteuid', return_value=0), \
                    patch.object(probe.pwd, 'getpwnam', return_value=caller), \
                    patch.object(probe.os, 'getgrouplist', return_value=[1235, 1236]), \
                    patch.object(probe.importlib.util, 'spec_from_file_location', return_value=spec), \
                    patch.object(probe.importlib.util, 'module_from_spec', return_value=fake), \
                    patch.object(probe.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', '')) as child, \
                    contextlib.redirect_stdout(output):
                with self.assertRaisesRegex(RuntimeError, 'fixture has no published token'): probe.run(args)
                self.assertEqual(os.environ['HOME'], '/root')
            options = child.call_args.kwargs
            self.assertEqual((options['user'], options['group'], options['extra_groups']), (1234, 1235, [1235, 1236]))
            self.assertEqual(options['env']['HOME'], caller.pw_dir)
            self.assertEqual(options['env']['USER'], caller.pw_name)
            self.assertEqual(options['env']['LOGNAME'], caller.pw_name)
            self.assertEqual(options['env']['SHELL'], caller.pw_shell)
            self.assertTrue(options['env']['PATH'].startswith(caller.pw_dir + '/.local/bin' + os.pathsep))
            self.assertNotIn('XDG_CONFIG_HOME', options['env'])
            self.assertNotIn('ANSIBLE_VAULT_PASSWORD_FILE', options['env'])
            self.assertEqual(child.call_args.args[0][0], args.ansible_playbook)
            self.assertIn('PASS cleanup', output.getvalue())

    @unittest.skipUnless(os.geteuid() == 0 and os.environ.get('SUDO_USER'), 'Coordinator sudo-only identity test')
    def test_real_child_identity_and_environment(self):
        caller = pwd.getpwnam(os.environ['SUDO_USER'])
        options = probe.sudo_user_process_options()
        script = ('import json,os; print(json.dumps([os.getuid(),os.getgid(),sorted(os.getgroups()),'
                  '[os.environ[k] for k in ("HOME","USER","LOGNAME","SHELL")]]))')
        result = subprocess.run([sys.executable, '-I', '-c', script], capture_output=True, text=True, **options)
        self.assertEqual(result.returncode, 0, 'child identity probe failed')
        self.assertEqual(json.loads(result.stdout), [caller.pw_uid, caller.pw_gid,
            sorted(os.getgrouplist(caller.pw_name, caller.pw_gid)),
            [caller.pw_dir, caller.pw_name, caller.pw_name, caller.pw_shell]])


class ApiTransport(unittest.TestCase):
    def test_only_user_401_allows_rotation_and_errors_are_sanitized(self):
        cfg = {'api_url': 'https://fake.invalid/api',
               '_shared': m.shared(ROOT / 'roles/semaphore_upgrade/files/semaphore-upgrade-detached.py')}
        value = secrets.token_hex(32)
        for method, path, code, expected in [('GET', '/user', 401, m.InvalidToken),
                ('GET', '/user', 404, RuntimeError), ('GET', '/user/tokens', 401, RuntimeError)]:
            error = urllib.error.HTTPError(cfg['api_url'] + path, code, value, {}, None)
            with patch.object(m.urllib.request, 'build_opener') as build:
                build.return_value.open.side_effect = error
                with self.assertRaises(expected) as caught: m.api(cfg, value, method, path)
                self.assertNotIn(value, str(caught.exception))
        with patch.object(m.urllib.request, 'build_opener') as build:
            build.return_value.open.side_effect = TimeoutError(value)
            with self.assertRaises(RuntimeError) as caught: m.api(cfg, value, 'GET', '/user')
            self.assertNotIn(value, str(caught.exception))


if __name__ == '__main__': unittest.main()
