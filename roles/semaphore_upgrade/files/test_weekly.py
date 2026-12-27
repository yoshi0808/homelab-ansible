import secrets
"""Fake GitHub/Semaphore transports and /tmp-only state/transaction fixtures."""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / 'roles/semaphore_upgrade_weekly/files/semaphore-upgrade-weekly.py'
spec = importlib.util.spec_from_file_location('weekly', HELPER)
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
d = w.d
HASH = 'a' * 64
TX = 'b' * 32
SYNTHETIC = secrets.token_hex(32)


def state(host):
    return {'schema': 1, 'host': host, 'excluded': [], 'passed': []}


def host(name, version='2.20.23'):
    return {'version': version, 'binary_sha256': HASH, 'state': state(name)}


def release(version='2.20.26'):
    return {'url': 'https://api.github.com/repos/semaphoreui/semaphore/releases/1',
        'draft': False, 'prerelease': False, 'tag_name': 'v' + version, 'assets': [
        {'name': f'semaphore_community_{version}_linux_amd64.deb', 'digest': 'sha256:' + HASH,
         'browser_download_url': f'https://github.com/semaphoreui/semaphore/releases/download/v{version}/semaphore_community_{version}_linux_amd64.deb'}]}


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.a, self.q = host('ansy'), host('quory')

    def test_resume_candidate_uses_quory_version(self):
        self.a['version'] = '2.20.26'
        self.assertEqual(w.select_release([release()], self.a, self.q)['version'], '2.20.26')

    def test_complete_no_update_and_major_notification(self):
        value = w.select_release([release('2.20.23'), release('3.0.0')], self.a, self.q)
        self.assertEqual(value, {'status': 'no_update', 'major_available': ['3.0.0']})

    def test_major_mismatch_and_ansy_downgrade_refused(self):
        for ver in ('3.0.0', '2.20.27'):
            with self.subTest(ver=ver):
                self.a['version'] = ver
                with self.assertRaises(RuntimeError):
                    w.select_release([release()], self.a, self.q)

    def test_exclusion_and_exact_one_run_override(self):
        self.q['state']['excluded'] = ['2.20.26']
        for allowed, expected in [('', 'no_update'), ('2.20.25', 'no_update'), ('2.20.26', 'candidate')]:
            with self.subTest(allowed=allowed):
                self.assertEqual(w.select_release([release()], self.a, self.q, allowed)['status'], expected)
        self.assertEqual(self.q['state']['excluded'], ['2.20.26'])

    def test_invalid_releases_assets_and_records_stop(self):
        bad = []
        for field, value in [('draft', None), ('prerelease', 'false'), ('tag_name', 'latest'), ('assets', None), ('assets', [])]:
            row = release(); row[field] = value; bad.append([row])
        row = release(); row['assets'] *= 2; bad.append([row])
        for value in (None, '', 'sha256:no', 'sha512:' + HASH):
            row = release(); row['assets'][0]['digest'] = value; bad.append([row])
        bad.append([release(), release()])
        for rows in bad:
            with self.subTest(rows=rows), self.assertRaises(RuntimeError):
                w.select_release(rows, self.a, self.q)
        for value in (None, {}, {'schema': 1, 'host': 'ansy', 'excluded': None, 'passed': []}):
            self.a['state'] = value
            with self.assertRaises(RuntimeError):
                w.select_release([release()], self.a, self.q)

    def test_pagination_failure_shapes_cycles_and_foreign_next_stop(self):
        base = 'https://api.github.com/repos/semaphoreui/semaphore/releases'
        second = base + '?per_page=100&page=2'
        with patch.object(w, 'public_request', side_effect=[(json.dumps([release()]).encode(), f'<{second}>; rel="next"'), (b'[]', '')]) as api:
            self.assertEqual(len(w.all_releases(base)), 1)
            self.assertEqual(api.call_count, 2)
        variants = [
            [(b'{}', '')], [(b'broken', '')], [(b'[null]', '')],
            [(b'[]', 'broken')], [(b'[]', '<https://foreign.invalid/releases>; rel="next"')],
            [(b'[]', f'<{base}?per_page=100&page=1>; rel="next"')],
            [(json.dumps([release()] * 100).encode(), '')],
            [(b'[]', f'<{second}>; rel="next"'), RuntimeError('page two failed')],
        ]
        for replies in variants:
            with self.subTest(replies=replies), patch.object(w, 'public_request', side_effect=replies), self.assertRaises(Exception):
                w.all_releases(base)

    def discover_fixture(self, cfg, package=b'package'):
        class Response(io.BytesIO):
            status = 200
            url = 'https://github.com/fake.deb'
        class Opener:
            def open(self, *_args, **_kwargs):
                return Response(package)
        def extract(argv, **_kwargs):
            dest = Path(argv[-1]) / 'usr/bin/semaphore'
            dest.parent.mkdir(parents=True)
            dest.write_bytes(b'binary')
            return subprocess.CompletedProcess(argv, 0)
        row = release(); row['assets'][0]['digest'] = 'sha256:' + d.hashlib.sha256(package).hexdigest()
        with patch.object(w, 'all_releases', return_value=[row]), patch.object(w.urllib.request, 'build_opener', return_value=Opener()), patch.object(w.subprocess, 'run', side_effect=extract):
            return w.discover(cfg)

    def test_discover_digest_and_same_version_pass_binding(self):
        cfg = {'releases_url': 'fake', 'ansy': self.a, 'quory': self.q}
        value = self.discover_fixture(cfg)
        self.assertFalse(value['skip_ansy'])
        self.assertEqual(value['binary_sha256'], d.hashlib.sha256(b'binary').hexdigest())
        self.a['version'] = '2.20.26'
        for field in ('missing', 'host', 'version', 'binary_sha256', 'transaction', 'live_hash'):
            with self.subTest(field=field):
                a = copy.deepcopy(self.a)
                a['binary_sha256'] = value['binary_sha256']
                row = {'host': 'ansy', 'version': '2.20.26', 'binary_sha256': value['binary_sha256'], 'transaction': TX}
                if field in row: row[field] = 'wrong'
                a['state']['passed'] = [] if field == 'missing' else [row]
                if field == 'live_hash': a['binary_sha256'] = HASH
                if field == 'excluded': a['state']['excluded'] = ['2.20.26']
                with self.assertRaises(RuntimeError):
                    self.discover_fixture({**cfg, 'ansy': a, 'allow_excluded_version': '2.20.26'})
        self.a['binary_sha256'] = value['binary_sha256']
        self.a['state']['passed'] = [{'host': 'ansy', 'version': '2.20.26', 'binary_sha256': value['binary_sha256'], 'transaction': TX}]
        self.assertEqual(self.discover_fixture(cfg)['ansy_transaction'], TX)
        self.a['state']['excluded'] = ['2.20.26']
        self.assertEqual(self.discover_fixture(cfg)['status'], 'no_update')
        self.assertEqual(self.discover_fixture({**cfg, 'allow_excluded_version': '2.20.26'})['ansy_transaction'], TX)
        with patch.object(w, 'all_releases', return_value=[release()]), patch.object(w.urllib.request, 'build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.status = 200
            opener.return_value.open.return_value.__enter__.return_value.url = 'https://github.com/fake'
            opener.return_value.open.return_value.__enter__.return_value.read.side_effect = [b'wrong', b'']
            with self.assertRaises(RuntimeError): w.discover({**cfg, 'ansy': host('ansy')})


class FakeSemaphore:
    def __init__(self, name='ansy'):
        self.name = name
        self.project = {'created': '2026-12-27T00:00:00Z', 'id': 1, 'name': 'homelab-ansible', 'type': ''}
        self.user = {'id': 7, 'username': 'semaphore-upgrade-smoke', 'name': 'Semaphore upgrade smoke (managed)',
                     'email': 'semaphore-upgrade-smoke@invalid.local', 'admin': False}
        self.members = [dict(self.user, role='task_runner')]
        self.inventory = [{'id': 2, 'name': 'homelab'}]
        self.environments = [{'id': 3, 'name': 'default'}]
        self.keys = [{'id': 4, 'type': 'none' if name == 'ansy' else 'ssh'}]
        if name == 'quory': self.inventory[0]['ssh_key_id'] = 4
        self.repositories = [{'id': 5, 'name': 'homelab-ansible', 'git_url': 'git@github.com:fixture/homelab-ansible.git', 'ssh_key_id': 8},
                             {'id': 6, 'name': 'semaphore-upgrade-smoke-https', 'git_url': 'https://github.com/fixture/homelab-ansible.git', 'git_branch': 'main', 'ssh_key_id': 4}]
        playbook = 'playbooks/semaphore_upgrade_smoke.yml' if name == 'ansy' else 'playbooks/semaphore_upgrade_quory_check.yml'
        self.templates = [{'id': 9, 'name': 'SAFE: Semaphore upgrade smoke' if name == 'ansy' else 'SAFE: Semaphore upgrade quory check', 'playbook': playbook, 'app': 'ansible',
                           'description': 'semaphore-upgrade-weekly:ansy-smoke' if name == 'ansy' else 'semaphore-templates:playbook=' + playbook + ' variant=',
                           'repository_id': 6 if name == 'ansy' else 5, 'inventory_id': 2, 'environment_id': 3,
                           'arguments': '[]', 'survey_vars': [{'name': 'smoke_nonce'}]}]
        self.users = [self.user]
        self.calls = []

    def __call__(self, _cfg, _token, method, path, payload=None):
        self.calls.append((method, path, payload))
        if method == 'DELETE': return None
        routes = {'/projects': [self.project], '/project/1': self.project, '/users': self.users,
                  '/user': self.user, '/project/1/users': self.members, '/project/1/inventory': self.inventory,
                  '/project/1/environment': self.environments, '/project/1/keys': self.keys,
                  '/project/1/repositories': self.repositories, '/project/1/templates': self.templates}
        if method == 'GET': return copy.deepcopy(routes[path])
        if path == '/users': self.users.append(dict(payload, id=7))
        elif path == '/project/1/users': self.members.append(dict(self.user, role=payload['role']))
        else: routes[path].append(dict(payload, id=6 if path.endswith('repositories') else 9))
        return None


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp'); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / 'config'; self.config.write_text('{"slack_alert": false}')
        self.cfg = {'host': 'ansy', 'api_url': 'https://fake.invalid/api', 'project_name': 'homelab-ansible',
                    'admin_token_file': '/fake/admin', 'config': str(self.config), 'binary': '/fake/semaphore',
                    'inventory_name': 'homelab', 'environment_name': 'default', 'repository_name': 'homelab-ansible',
                    'token_file': str(self.root / 'token'), 'transaction': TX}

    def provision(self, fake):
        with patch.object(w, 'api', side_effect=fake), patch.object(d, 'smoke_token', return_value=SYNTHETIC), patch.object(w.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, SYNTHETIC, '')) as command:
            result = w.provision(self.cfg)
            self.assertIn('--ttl', command.call_args.args[0])
            self.assertIn('1h', command.call_args.args[0])
            self.assertNotIn(SYNTHETIC, json.dumps(result))
            return result

    def test_notification_check_accepts_omitted_false_and_integer_zero(self):
        for value in ('omitted', False, 0):
            fake = FakeSemaphore()
            if value != 'omitted': fake.project['alert'] = value
            with self.subTest(value=value), patch.object(w, 'api', side_effect=fake):
                w.notification_check(self.cfg, SYNTHETIC, fake.project)
            self.assertTrue(all(method == 'GET' for method, _path, _body in fake.calls))

    def test_notification_check_rejects_enabled_and_invalid_values(self):
        for value in (True, 1, -1, None, 'false', '0', '', [], {}, 0.0):
            fake = FakeSemaphore(); fake.project['alert'] = value
            with self.subTest(value=value), patch.object(w, 'api', side_effect=fake), self.assertRaises(RuntimeError):
                w.notification_check(self.cfg, SYNTHETIC, fake.project)
        for response in (None, [], 'invalid'):
            with self.subTest(response=response), patch.object(w, 'api', return_value=response), self.assertRaises(RuntimeError):
                w.notification_check(self.cfg, SYNTHETIC, {'id': 1})

    def test_user_admin_is_required_because_it_has_no_omitempty(self):
        fake = FakeSemaphore(); fake.user.pop('admin')
        with self.assertRaises(RuntimeError): self.provision(fake)
        self.assertFalse((self.root / 'token').exists())
        fake = FakeSemaphore()
        def missing_owner_admin(cfg, token, method, path, payload=None):
            value = fake(cfg, token, method, path, payload)
            if path == '/user': value.pop('admin')
            return value
        with self.assertRaises(RuntimeError): self.provision(missing_owner_admin)

    def test_reuse_and_missing_resources_creation(self):
        for missing in (False, True):
            with self.subTest(missing=missing):
                fake = FakeSemaphore()
                if missing: fake.users = []; fake.members = []; fake.repositories.pop(); fake.templates = []
                self.assertEqual(self.provision(fake), {'template_id': 9, 'project_id': 1})
                self.assertEqual((self.root / 'token').stat().st_mode & 0o777, 0o600)
                (self.root / 'token').unlink()
                if not missing: self.assertTrue(all(c[0] == 'GET' for c in fake.calls))

    def test_conflicting_or_duplicate_resources_and_notifications_stop(self):
        for field in ('duplicate_project', 'duplicate_repository', 'repository_url', 'repository_key', 'repository_branch',
                      'duplicate_template', 'playbook', 'survey', 'arguments', 'template_marker', 'template_inventory',
                      'admin', 'role', 'duplicate_user', 'key', 'alert', 'slack', 'missing_slack'):
            with self.subTest(field=field):
                self.config.write_text('{"slack_alert": false}')
                fake = FakeSemaphore()
                if field == 'duplicate_project':
                    def api(*args, **kwargs):
                        if args[3] == '/projects': return [fake.project] * 2
                        return fake(*args, **kwargs)
                    transport = api
                else: transport = fake
                if field == 'duplicate_repository': fake.repositories.append(copy.deepcopy(fake.repositories[-1]))
                if field == 'repository_url': fake.repositories[-1]['git_url'] = 'https://wrong.invalid/repo'
                if field == 'repository_key': fake.repositories[-1]['ssh_key_id'] = 8
                if field == 'repository_branch': fake.repositories[-1]['git_branch'] = 'wrong'
                if field == 'duplicate_template': fake.templates *= 2
                if field == 'playbook': fake.templates[0]['playbook'] = 'wrong.yml'
                if field == 'survey': fake.templates[0]['survey_vars'] = []
                if field == 'arguments': fake.templates[0]['arguments'] = '["--limit", "quory"]'
                if field == 'template_marker': fake.templates[0]['description'] = 'wrong'
                if field == 'template_inventory': fake.templates[0]['inventory_id'] = 99
                if field == 'admin': fake.user['admin'] = True
                if field == 'role': fake.members[0]['role'] = 'owner'
                if field == 'duplicate_user': fake.users *= 2
                if field == 'key': fake.keys = []
                if field == 'alert': fake.project['alert'] = True
                if field == 'slack': self.config.write_text('{"slack_alert": true}')
                if field == 'missing_slack': self.config.write_text('{}')
                with self.assertRaises(RuntimeError): self.provision(transport)
                self.assertFalse((self.root / 'token').exists())

    def test_result_correlation_ledger_and_live_binary_gate(self):
        result_file = self.root / 'result'
        row = {'host': 'ansy', 'version': '2.20.26', 'binary_sha256': HASH, 'transaction': TX}
        cfg = {**self.cfg, **row, 'state_root': '/fake/state', 'result_file': str(result_file)}
        record = state('ansy'); record['passed'] = [row]
        result_file.write_text(json.dumps({**row, 'status': 'success'}))
        with patch.object(d, 'state_read', return_value=record), patch.object(d, 'version', return_value=row['version']), patch.object(d, 'sha256', return_value=HASH), patch.object(d, 'smoke_token', return_value=SYNTHETIC), patch.object(w, 'api', side_effect=FakeSemaphore()):
            self.assertEqual(w.verify_result(cfg)['status'], 'verified')
            for field, value in [('status', 'failed'), ('status', 'aborted'), ('transaction', 'c' * 32), ('host', 'quory'), ('binary_sha256', 'c' * 64), ('version', '2.20.25')]:
                result_file.write_text(json.dumps({**row, 'status': 'success', field: value}))
                with self.subTest(field=field), self.assertRaises(RuntimeError): w.verify_result(cfg)
            result_file.unlink()
            self.assertEqual(w.verify_result({**cfg, 'reuse': True})['status'], 'verified')
            record['passed'] = []
            with self.assertRaises(RuntimeError): w.verify_result({**cfg, 'reuse': True})

    def test_quory_reuses_only_catalog_check(self):
        self.cfg['host'] = 'quory'
        self.assertEqual(self.provision(FakeSemaphore('quory'))['template_id'], 9)

    def test_cleanup_removes_file_even_if_revoke_fails_and_suppresses_raw_error(self):
        token = self.root / 'token'; token.write_text(SYNTHETIC)
        with patch.object(d, 'smoke_token', return_value=SYNTHETIC), patch.object(w, 'api', side_effect=RuntimeError(SYNTHETIC)):
            with self.assertRaises(RuntimeError): w.cleanup(self.cfg)
        self.assertFalse(token.exists())
        config = self.root / 'cfg'; config.write_text(json.dumps(self.cfg))
        for action in ('provision', 'cleanup'):
            out, err = io.StringIO(), io.StringIO()
            with patch.object(sys, 'argv', ['helper', action, str(config)]), patch.object(w, action.replace('-', '_'), side_effect=RuntimeError(SYNTHETIC)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(w.main(), 1)
            self.assertNotIn(SYNTHETIC, out.getvalue() + err.getvalue())


class RetryTests(unittest.TestCase):
    def test_terminal_failure_retries_with_new_job_and_nonce(self):
        cfg = {'weekly': True, 'host': 'quory', 'smoke': {'timeout': 2, 'api_timeout': 1, 'template_id': 8, 'api_url': 'http://fake/api', 'project_name': 'project', 'token_file': '/fake'}}
        posts = []
        def api(_smoke, _token, method, path, _deadline, payload=None):
            if path == '/projects': return [{'id': 1, 'name': 'project'}]
            if method == 'POST':
                posts.append(payload); return {'id': len(posts), 'template_id': 8}
            if path.endswith('/output'): return [{'output': json.loads(posts[-1]['environment'])['smoke_nonce']}]
            return {'id': len(posts), 'template_id': 8, 'status': 'error' if len(posts) == 1 else 'success'}
        with patch.object(d, 'smoke_api', side_effect=api), patch.object(d, 'smoke_token', return_value=SYNTHETIC):
            result = {}; d.checked_smoke(cfg, result)
        self.assertEqual(len(posts), 2)
        self.assertNotEqual(posts[0]['environment'], posts[1]['environment'])
        self.assertEqual([x['task_id'] for x in result['smoke_attempts']], [1, 2])

    def test_indeterminate_never_retries_and_precheck_runs_once(self):
        for error in (d.SmokeFailure('launch unknown'), d.SmokeFailure('timeout'), d.SmokeFailure('nonce missing')):
            with patch.object(d, 'run_smoke', side_effect=error) as run:
                with self.assertRaises(d.SmokeFailure): d.checked_smoke({'weekly': True, 'host': 'quory'}, {})
                self.assertEqual(run.call_count, 1)
        with patch.object(d, 'run_smoke', side_effect=d.SmokeTerminalFailure('error')) as run:
            with self.assertRaises(d.SmokeTerminalFailure): d.checked_smoke({'weekly': True, 'host': 'quory'}, {}, before_stop=True)
            self.assertEqual(run.call_count, 1)
        with patch.object(d, 'run_smoke', side_effect=d.SmokeTerminalFailure('stopped')) as run:
            with self.assertRaises(d.SmokeTerminalFailure): d.checked_smoke({'weekly': True, 'host': 'quory'}, {})
            self.assertEqual(run.call_count, 2)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp'); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_state_validation_without_root(self):
        for bad in ({}, dict(state('ansy'), host='quory'), dict(state('ansy'), excluded=['x']), dict(state('ansy'), passed=[{}])):
            with self.assertRaises(RuntimeError): d.validate_state(bad, 'ansy')

    def test_ledger_read_failures_and_poison_with_synthetic_root_metadata(self):
        root = self.root / 'ledger'; root.mkdir(mode=0o700)
        path = root / 'state.json'; path.write_text(json.dumps(state('ansy'))); path.chmod(0o600)
        original_stat, original_fstat = Path.stat, os.fstat
        def root_stat(path, *args, **kwargs):
            value = list(original_stat(path, *args, **kwargs)); value[4] = 0
            return os.stat_result(value)
        def root_fstat(fd):
            value = list(original_fstat(fd)); value[4] = 0
            return os.stat_result(value)
        with patch.object(Path, 'stat', root_stat), patch.object(os, 'fstat', root_fstat):
            self.assertEqual(d.state_read(root, 'ansy')['excluded'], [])
            d.state_write(root, state('ansy'))
            with patch.object(d, 'write_result', side_effect=OSError('disk full')):
                with self.assertRaises(OSError): d.state_write(root, state('ansy'))
            with self.assertRaises(RuntimeError): d.state_read(root, 'ansy')
            (root / 'blocked').unlink()
            for contents in ('broken', '{}', '{"schema": 1, "host": "quory", "excluded": [], "passed": []}'):
                path.write_text(contents)
                with self.assertRaises((ValueError, RuntimeError)): d.state_read(root, 'ansy')
            path.unlink()
            with self.assertRaises(FileNotFoundError): d.state_read(root, 'ansy', initialize=True)

    @unittest.skipUnless(os.getuid() == 0, 'Coordinator: run this test as root; /tmp only')
    def test_state_poison_invalidation_and_modes(self):
        root = self.root / 'ledger'
        value = d.state_read(root, 'ansy', initialize=True)
        value['passed'] = [{'host': 'ansy', 'version': '2.20.26', 'binary_sha256': HASH, 'transaction': TX}]
        d.state_write(root, value)
        d.exclude_version({'weekly_state_root': str(root), 'host': 'ansy'}, '2.20.26')
        value = d.state_read(root, 'ansy'); self.assertEqual(value['excluded'], ['2.20.26']); self.assertEqual(value['passed'], [])
        with patch.object(d, 'write_result', side_effect=OSError('disk full')):
            with self.assertRaises(OSError): d.state_write(root, value)
        with self.assertRaises(RuntimeError): d.state_read(root, 'ansy')
        (root / 'blocked').unlink()
        (root / 'state.json').chmod(0o644)
        with self.assertRaises(RuntimeError): d.state_read(root, 'ansy')
        (root / 'state.json').unlink()
        with self.assertRaises(FileNotFoundError): d.state_read(root, 'ansy', initialize=True)

    def test_exclusion_marks_before_read_or_full_write_failure(self):
        root = self.root / 'ledger'; root.mkdir(mode=0o700)
        cfg = {'weekly_state_root': str(root), 'host': 'ansy'}
        with patch.object(d, 'state_read', side_effect=RuntimeError('invalid state')):
            d.exclude_before_restore(cfg, '2.20.26')
        self.assertTrue((root / 'blocked').exists())
        self.assertIn('_exclusion_error', cfg)
        cfg.pop('_exclusion_error')
        with patch.object(d, 'state_read') as read:
            d.exclude_before_restore(cfg, '2.20.26')
            read.assert_not_called()
        self.assertTrue((root / 'blocked').exists())
        cfg.pop('_exclusion_error')
        with patch.object(d, 'mark_blocked', side_effect=PermissionError('no marker')):
            d.exclude_before_restore(cfg, '2.20.26')
        self.assertIn('_exclusion_error', cfg)

    def test_ansy_notifications_are_rechecked_after_restore_and_start(self):
        config = self.root / 'config'; config.write_text('{"slack_alert": false}')
        database = self.root / 'db'
        with contextlib.closing(sqlite3.connect(database)) as conn, conn:
            conn.execute('create table project (id integer, alert integer)')
            conn.execute('insert into project values (1,0)')
        cfg = {'weekly': True, 'host': 'ansy', 'config': str(config), 'db': str(database), 'weekly_project_id': 1}
        d.assert_notifications_disabled(cfg)
        for bad in ('alert', 'slack', 'missing'):
            config.write_text('{"slack_alert": false}')
            with contextlib.closing(sqlite3.connect(database)) as conn, conn:
                conn.execute('update project set alert=?', (1 if bad == 'alert' else 0,))
            if bad == 'slack': config.write_text('{"slack_alert": true}')
            if bad == 'missing': config.write_text('{}')
            with self.subTest(bad=bad), self.assertRaises(RuntimeError): d.assert_notifications_disabled(cfg)
        config.write_text('{"slack_alert": false}')
        (self.root / 'semaphore-final.db').write_bytes(b'snapshot')
        (self.root / 'semaphore.bin').write_bytes(b'old')
        cfg.update(backup_dir=str(self.root), binary=str(self.root / 'binary'), service='fake',
                   skip_reading_path_check=True, current_version='2.20.23', current_binary_sha256=HASH, baseline={})
        with patch.object(d, 'stop'), patch.object(d, 'restore_database') as restore, patch.object(d, 'start_and_verify') as start:
            def bad_snapshot(*_args):
                with contextlib.closing(sqlite3.connect(database)) as conn, conn: conn.execute('update project set alert=1')
            restore.side_effect = bad_snapshot
            with self.assertRaises(RuntimeError): d.restore(cfg)
            start.assert_called_once()

    def generations(self, statuses):
        backup, work = self.root / 'backup', self.root / 'work'; backup.mkdir(); work.mkdir()
        paths = []
        for index, status in enumerate(statuses, 1):
            generation = f'202612{index:02}T010203+0900'
            path = backup / (generation + '-from-2.20.23'); path.mkdir()
            (work / generation).mkdir(); paths.append(path)
            if status is not None:
                (path / 'outcome.json').write_text(json.dumps({'status': status, 'host': 'ansy',
                    'version': '2.20.26', 'binary_sha256': HASH, 'transaction': TX}))
        cfg = {'host': 'ansy', 'backup_root': str(backup), 'work_root': str(work), 'backup_dir': str(paths[-1])}
        return paths, cfg

    def assert_survivors(self, paths, cfg, kept):
        for index, path in enumerate(paths, 1):
            self.assertEqual(path.exists(), index in kept, path.name)
            work = Path(cfg['work_root']) / path.name.split('-from-', 1)[0]
            self.assertEqual(work.exists(), index in kept, work.name)

    def test_prune_mixed_outcomes_uses_second_newest_success(self):
        paths, cfg = self.generations([None, 'success', 'failed', 'aborted', None, 'success', 'failed', 'success', 'aborted'])
        d.prune_generations(cfg)
        self.assert_survivors(paths, cfg, {1, 5, 6, 7, 8, 9})

    def test_prune_protects_current_generation(self):
        paths, cfg = self.generations(['aborted', 'failed', 'success', 'failed', 'success', 'success'])
        cfg.update(backup_dir=str(paths[0]))
        d.prune_generations(cfg)
        self.assert_survivors(paths, cfg, {1, 5, 6})

    def test_exactly_two_successes_prunes_older_failures(self):
        paths, cfg = self.generations(['failed', 'aborted', 'success', 'failed', 'success', 'aborted'])
        d.prune_generations(cfg)
        self.assert_survivors(paths, cfg, {3, 4, 5, 6})

    def test_fewer_than_two_successes_keeps_everything(self):
        paths, cfg = self.generations(['failed', 'success', 'aborted', None])
        d.prune_generations(cfg)
        self.assert_survivors(paths, cfg, {1, 2, 3, 4})
        (paths[1] / 'outcome.json').unlink()
        d.prune_generations(cfg)
        self.assert_survivors(paths, cfg, {1, 2, 3, 4})

    def test_any_invalid_record_aborts_before_any_deletion(self):
        paths, cfg = self.generations(['success', 'failed', 'aborted', 'success', 'success'])
        for raw in ('broken', 'null', '[]', '{}', '{"status":"unknown"}', '{"status":"failed"}',
                    json.dumps({'status': 'aborted', 'host': 'quory', 'version': '2.20.26', 'binary_sha256': HASH, 'transaction': TX})):
            (paths[2] / 'outcome.json').write_text(raw)
            with self.subTest(raw=raw), self.assertRaises((ValueError, RuntimeError)):
                d.prune_generations(cfg)
            self.assert_survivors(paths, cfg, {1, 2, 3, 4, 5})

    def test_symlinks_and_foreign_names_are_protected(self):
        paths, cfg = self.generations(['failed', 'aborted', 'failed', 'success', 'success'])
        outside = self.root / 'outside'; outside.mkdir(); (outside / 'sentinel').write_text('keep')
        (paths[0] / 'outcome.json').unlink()
        (paths[0] / 'outcome.json').symlink_to(outside / 'sentinel')
        link = Path(cfg['backup_root']) / '20261130T010203+0900-from-2.20.23'; link.symlink_to(outside, target_is_directory=True)
        work = Path(cfg['work_root']) / paths[1].name.split('-from-', 1)[0]
        work.rmdir(); work.symlink_to(outside, target_is_directory=True)
        foreign = Path(cfg['backup_root']) / 'foreign'; foreign.mkdir()
        d.prune_generations(cfg)
        self.assertTrue(paths[0].exists())
        self.assertFalse(paths[1].exists()); self.assertFalse(paths[2].exists())
        self.assertTrue(work.is_symlink()); self.assertTrue(link.is_symlink())
        self.assertEqual((outside / 'sentinel').read_text(), 'keep')
        self.assertTrue(foreign.is_dir())


if __name__ == '__main__': unittest.main()
