"""Stage 3 preparation uses fake APIs and runtime credentials, never real hosts."""
import contextlib
import io
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
import copy
import os
import yaml
from unittest.mock import patch

from test_weekly import FakeSemaphore, w, d, ROOT

WEEKLY = ROOT / 'roles/semaphore_upgrade_weekly'


class Preparation(unittest.TestCase):
    def test_success_and_all_failure_paths_cleanup(self):
        for failure in (None, 'error', 'nonce', 'provision', 'poll', 'revoke'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory(dir='/tmp') as tmp:
                token = secrets.token_hex(32)
                cfg = {'host': 'quory', 'api_url': 'https://fake.invalid/api', 'project_name': 'homelab-ansible',
                       'admin_token_file': '/fake/admin', 'config': '/fake/config', 'binary': '/fake/bin',
                       'inventory_name': 'homelab', 'environment_name': 'default', 'repository_name': 'homelab-ansible',
                       'token_file': tmp + '/token', 'smoke_timeout': 2, 'smoke_api_timeout': 1}
                fake = FakeSemaphore('quory'); posts = []
                def api(config, bearer, method, path, payload=None):
                    if failure == 'provision' and path == '/user': raise RuntimeError(token)
                    if failure == 'revoke' and method == 'DELETE': raise RuntimeError(token)
                    return fake(config, bearer, method, path, payload)
                def smoke_api(smoke, bearer, method, path, deadline, payload=None):
                    if path == '/projects': return [fake.project]
                    if method == 'POST':
                        posts.append(payload); return {'id': 10, 'template_id': 9}
                    if failure == 'poll': raise d.SmokeFailure('poll failed')
                    if path.endswith('/output'):
                        return [{'output': '' if failure == 'nonce' else json.loads(posts[0]['environment'])['smoke_nonce']}]
                    return {'id': 10, 'template_id': 9, 'status': 'error' if failure == 'error' else 'success'}
                with patch.object(w, 'api', side_effect=api), patch.object(d, 'smoke_api', side_effect=smoke_api), \
                     patch.object(d, 'smoke_token', return_value=token), \
                     patch.object(w.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, token, '')) as mint, \
                     patch.object(w, 'cleanup', wraps=w.cleanup) as cleanup, \
                     patch.object(d, 'state_read', side_effect=AssertionError('ledger accessed')), patch.object(d, 'notify') as notify:
                    if failure:
                        with self.assertRaises(Exception): w.prepare_only(cfg)
                    else:
                        result = w.prepare_only(cfg)
                        self.assertEqual(result['status'], 'success')
                        self.assertNotIn(token, json.dumps(result))
                    cleanup.assert_called_once()
                    notify.assert_not_called()
                    self.assertIn('1h', mint.call_args.args[0])
                self.assertFalse(Path(cfg['token_file']).exists())
                self.assertEqual(len(posts), 0 if failure == 'provision' else 1)
                if failure != 'revoke': self.assertTrue(any(method == 'DELETE' for method, path, body in fake.calls))

    def test_existing_token_is_neither_revoked_nor_removed(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            path = Path(tmp) / 'existing-token'
            contents = secrets.token_hex(32).encode()
            path.write_bytes(contents); path.chmod(0o600)
            before = path.stat()
            with patch.object(w, 'provision') as provision, patch.object(w, 'cleanup') as cleanup, \
                 patch.object(w, 'api') as api, patch.object(d, 'run_smoke') as smoke:
                with self.assertRaisesRegex(RuntimeError, 'previous smoke token file still exists'):
                    w.prepare_only({'host': 'quory', 'token_file': str(path)})
                provision.assert_not_called(); cleanup.assert_not_called()
                api.assert_not_called(); smoke.assert_not_called()
            self.assertEqual(path.read_bytes(), contents)
            self.assertEqual((path.stat().st_ino, path.stat().st_mtime_ns, path.stat().st_mode),
                             (before.st_ino, before.st_mtime_ns, before.st_mode))

    def test_failure_summary_does_not_expose_raw_errors(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            config = Path(tmp) / 'config'; config.write_text('{}')
            secret = secrets.token_hex(32); out = io.StringIO()
            with patch.object(sys, 'argv', ['weekly', 'prepare-only', str(config)]), \
                 patch.object(w, 'prepare_only', side_effect=RuntimeError(secret)), contextlib.redirect_stdout(out):
                self.assertEqual(w.main(), 1)
            self.assertEqual(len(out.getvalue().splitlines()), 1)
            self.assertEqual(json.loads(out.getvalue())['status'], 'failed')
            self.assertNotIn(secret, out.getvalue())

    def test_project_id_must_match(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            config = Path(tmp) / 'config'; config.write_text('{"slack_alert":false}')
            cfg = {'host': 'ansy', 'config': str(config)}
            for response in ({}, {'id': 2}, {'id': True}, {'id': '1'}, {'id': 1.0}):
                with self.subTest(response=response), patch.object(w, 'api', return_value=response), self.assertRaises(RuntimeError):
                    w.notification_check(cfg, secrets.token_hex(32), {'id': 1})

    def test_restore_notification_distinguishes_ledger_failure(self):
        cfg = {'mode': 'rollback', 'current_version': '2.19.12', 'target_version': '2.20.23'}
        result = {'status': 'failed', 'version': '2.19.12', 'exclusion_error': 'exclusion record incomplete'}
        _, message = d.notification_text(cfg, result)
        self.assertIn('旧版 2.19.12 で動いています', message)
        self.assertIn('除外記録エラー', message)
        _, message = d.notification_text({**cfg, 'mode': 'upgrade'}, {**result, 'rollback': 'success', 'error': 'smoke failed'})
        self.assertIn('除外記録エラー', message)
        self.assertIn('smoke failed', message)


class PreparationAnsible(unittest.TestCase):
    def execute(self, root, playbook, inventory):
        play = root / 'fixture.yml'; play.write_text(yaml.safe_dump(playbook))
        inv = root / 'inventory.yml'; inv.write_text(yaml.safe_dump(inventory))
        return subprocess.run(['ansible-playbook', '-i', str(inv), str(play)], cwd=ROOT,
            env={**os.environ, 'ANSIBLE_ROLES_PATH': str(root / 'roles'), 'SEMAPHORE_TASK_ID': '17'},
            capture_output=True, text=True)

    def write_tasks(self, root, name, tasks):
        path = root / 'roles/semaphore_upgrade_weekly/tasks' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(tasks))

    def test_normal_prepare_skips_all_upgrade_stages_and_detects_guard_mutations(self):
        original = yaml.safe_load((ROOT / 'playbooks/semaphore_upgrade_weekly.yml').read_text())
        branches = [t for t in yaml.safe_load((WEEKLY / 'tasks/main.yml').read_text())
                    if t.get('ansible.builtin.include_tasks') in ('prepare_only.yml', 'discover.yml')]
        for mutation in (None, 'discover', 'ansy', 'quory'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory(dir='/tmp') as tmp:
                root = Path(tmp)
                # Keep production when expressions, role calls and play order.
                # Main preflight tasks are covered elsewhere; here only its
                # branches run. Inventory aliases/privilege and leaf bodies
                # are adapted; no real deploy/API/package task can run here.
                playbook = copy.deepcopy(original)
                for play in playbook:
                    play['hosts'] = {'quory': 'fixture_controller', 'ansy': 'fixture_peer'}.get(play['hosts'], play['hosts'])
                    play['become'] = False
                    play.setdefault('vars', {}).update(quory_prepare_only=True, proceed_to_quory=False)
                guard = playbook[0]['tasks'][0]['ansible.builtin.assert']
                guard['that'] = [x.replace("'quory'", "'fixture_controller'").replace("'ansy'", "'fixture_peer'") for x in guard['that']]
                main = copy.deepcopy(branches)
                if mutation == 'discover':
                    discover = next(t for t in main if t['ansible.builtin.include_tasks'] == 'discover.yml')
                    discover['when'] = [x for x in discover['when'] if 'quory_prepare_only' not in x]
                if mutation in ('ansy', 'quory'):
                    playbook[2 if mutation == 'ansy' else 3]['tasks'][0].pop('when')
                self.write_tasks(root, 'main.yml', main)
                self.write_tasks(root, 'prepare_only.yml', [{'name': 'Observe preparation leaf',
                    'ansible.builtin.set_fact': {'fixture_prepared': True}}])
                for stage in ('discover', 'ansy', 'quory'):
                    self.write_tasks(root, stage + '.yml', [{'name': 'Forbidden leaf ' + stage,
                        'ansible.builtin.fail': {'msg': 'FORBIDDEN_' + stage}}])
                playbook[-1].setdefault('post_tasks', []).append({'name': 'Require preparation was reached',
                    'ansible.builtin.assert': {'that': "hostvars['fixture_controller'].fixture_prepared"}})
                inventory = {'all': {'hosts': {name: {'ansible_connection': 'local'}
                    for name in ('fixture_controller', 'fixture_peer')}}}
                result = self.execute(root, playbook, inventory)
                if mutation:
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn('FORBIDDEN_' + mutation, result.stdout)
                else:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertNotIn('FORBIDDEN_', result.stdout)
                    self.assertIn('skipped=1', result.stdout)

    def test_real_prepare_block_always_and_failing_helper(self):
        for fails in (False, 'cleaned', 'cleanup_failed'):
            with self.subTest(fails=fails), tempfile.TemporaryDirectory(dir='/tmp') as tmp:
                root = Path(tmp); inputs = root / 'inputs'; token = root / 'token'; cleaned = root / 'cleanup'
                secret = secrets.token_hex(32)
                helper = root / 'helper'
                helper.write_text('#!' + sys.executable + '\n' +
                    'import json, pathlib, secrets, sys\n' +
                    'assert sys.argv[1] == "prepare-only"\n' +
                    'assert pathlib.Path(sys.argv[2]).is_file()\n' +
                    f'token = pathlib.Path({str(token)!r})\n' +
                    f'token.write_text({secret!r})\n' +
                    'try:\n' +
                    (f'    print(json.dumps({{"status": "failed", "summary": "fixture failure", "stage": "key", "cleanup": {fails!r}}})); sys.exit(7)\n'
                     if fails else '    print(json.dumps({"summary": "fixture success"}))\n') +
                    'finally:\n    token.unlink()\n' +
                    f'    pathlib.Path({str(cleaned)!r}).write_text("cleaned")\n')
                helper.chmod(0o700)
                # This is the whole production block/always, including command,
                # register, debug and input-file deletion. Only setup includes
                # are stubbed to avoid installing root-owned production files.
                self.write_tasks(root, 'prepare_only.yml', yaml.safe_load((WEEKLY / 'tasks/prepare_only.yml').read_text()))
                self.write_tasks(root, 'deploy.yml', [{'name': 'Stub deployment', 'ansible.builtin.debug': {'msg': 'fixture'}}])
                self.write_tasks(root, 'provision_inputs.yml', [{'name': 'Write disposable helper input',
                    'ansible.builtin.copy': {'dest': str(inputs), 'content': '{}', 'mode': '0600'}}])
                playbook = [{'name': 'Real preparation block with a fake helper', 'hosts': 'fixture_controller',
                    'gather_facts': False, 'become': False,
                    'vars': {'semaphore_upgrade_weekly_script': str(helper), 'semaphore_upgrade_weekly_run_file': str(inputs)},
                    'tasks': [{'name': 'Run production preparation tasks', 'ansible.builtin.include_role': {
                        'name': 'semaphore_upgrade_weekly', 'tasks_from': 'prepare_only'}}]}]
                result = self.execute(root, playbook, {'all': {'hosts': {'fixture_controller': {'ansible_connection': 'local'}}}})
                self.assertEqual(result.returncode, 2 if fails else 0, result.stdout + result.stderr)
                self.assertEqual(cleaned.read_text(), 'cleaned')
                self.assertFalse(token.exists())
                self.assertFalse(inputs.exists())
                self.assertNotIn(secret, result.stdout + result.stderr)
                self.assertIn('Remove preparation inputs', result.stdout)
                if fails:
                    self.assertIn('"rc": 7', result.stdout)
                    self.assertIn('stage', result.stdout)
                    self.assertIn('key', result.stdout)
                    self.assertIn(fails, result.stdout)
                    self.assertNotIn('fixture success', result.stdout)
                else:
                    self.assertIn('fixture success', result.stdout)


if __name__ == '__main__': unittest.main()
