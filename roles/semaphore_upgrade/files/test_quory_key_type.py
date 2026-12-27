"""Quory provisioning and sanitized preparation diagnostics, using fake APIs only."""
import contextlib
import io
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_weekly import FakeSemaphore, w, d


class QuoryPreparation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp'); self.addCleanup(self.tmp.cleanup)
        self.token = secrets.token_hex(32)
        self.cfg = dict(host='quory', api_url='https://fake.invalid/api', project_name='homelab-ansible',
                       admin_token_file='/fake/admin', config='/fake/config', binary='/fake/bin',
                       inventory_name='homelab', environment_name='default', repository_name='homelab-ansible',
                       token_file=self.tmp.name + '/token', transaction=secrets.token_hex(16),
                       smoke_timeout=2, smoke_api_timeout=1)
        self.fake = FakeSemaphore('quory')
        self.fake.inventory[0].update(id=1, ssh_key_id=1)
        self.fake.keys = [{'id': 1, 'name': 'None', 'type': 'none'}, {'id': 3, 'type': 'ssh'}]
        self.fake.repositories = [dict(id=1, name='homelab-ansible',
            git_url='git@github.com:yoshi0808/homelab-ansible.git', git_branch='main', ssh_key_id=3)]
        self.fake.templates[0].update(id=65, inventory_id=1, repository_id=1,
                                     survey_vars=[{'name': 'smoke_nonce', 'required': True}])

    def test_provision_reuses_quory_inventory_user_and_template(self):
        for key_type in ('none', 'ssh'):
            with self.subTest(key_type=key_type):
                self.fake.keys[0]['type'] = key_type
                with patch.object(w, 'api', side_effect=self.fake), patch.object(d, 'smoke_token', return_value=self.token), \
                     patch.object(w.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, self.token, '')):
                    self.assertEqual(w.provision(self.cfg), {'project_id': 1, 'template_id': 65})
                self.assertFalse(any(method == 'POST' for method, path, body in self.fake.calls))
                Path(self.cfg['token_file']).unlink()

    def test_inventory_key_must_be_unique_and_supported(self):
        for keys in ([{'id': 1, 'type': 'login_password'}], [],
                     [{'id': 1, 'type': 'none'}, {'id': 1, 'type': 'ssh'}]):
            with self.subTest(keys=keys):
                self.fake.keys = keys
                with patch.object(w, 'api', side_effect=self.fake), patch.object(d, 'smoke_token', return_value=self.token), \
                     patch.object(w.subprocess, 'run') as mint, self.assertRaises(RuntimeError):
                    w.provision(self.cfg)
                mint.assert_not_called()

    def test_each_failure_stage_and_cleanup_are_fixed_and_secret_free(self):
        routes = {'project': '/projects', 'user': '/users', 'membership': '/project/1/users',
                  'inventory': '/project/1/inventory', 'environment': '/project/1/environment',
                  'repository': '/project/1/repositories', 'template': '/project/1/templates',
                  'key': '/project/1/keys', 'token_verify': '/user'}
        cases = [(stage, False) for stage in ['admin_token', *routes, 'token_create', 'smoke']]
        cases += [('smoke', True), ('cleanup', True)]
        config = Path(self.tmp.name) / 'inputs'; config.write_text(json.dumps(self.cfg))
        raw = 'API response ' + self.token + ' https://fake.invalid/private'
        for failed_stage, cleanup_fails in cases:
            with self.subTest(stage=failed_stage, cleanup_fails=cleanup_fails):
                def api(cfg, token, method, path, payload=None):
                    if method == 'DELETE' and cleanup_fails or path == routes.get(failed_stage):
                        raise RuntimeError(raw)
                    return self.fake(cfg, token, method, path, payload)
                def read_token(path):
                    if str(path) == self.cfg['admin_token_file'] and failed_stage == 'admin_token':
                        raise RuntimeError(raw)
                    return self.token
                def mint(*args, **kwargs):
                    if failed_stage == 'token_create': raise RuntimeError(raw)
                    return subprocess.CompletedProcess([], 0, self.token, '')
                def smoke(*args):
                    if failed_stage == 'smoke': raise RuntimeError(raw)
                out, err = io.StringIO(), io.StringIO()
                with patch.object(w, 'api', side_effect=api), patch.object(d, 'smoke_token', side_effect=read_token), \
                     patch.object(w.subprocess, 'run', side_effect=mint), patch.object(d, 'run_smoke', side_effect=smoke), \
                     patch.object(sys, 'argv', ['weekly', 'prepare-only', str(config)]), \
                     contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(w.main(), 1)
                self.assertEqual(len(out.getvalue().splitlines()), 1)
                result = json.loads(out.getvalue())
                self.assertEqual(set(result), {'status', 'summary', 'stage', 'cleanup'})
                self.assertEqual(result['stage'], failed_stage)
                self.assertEqual(result['cleanup'], 'cleanup_failed' if cleanup_fails else 'cleaned')
                self.assertNotIn(self.token, out.getvalue() + err.getvalue())
                self.assertNotIn('API response', out.getvalue() + err.getvalue())
                self.assertNotIn('https://', out.getvalue() + err.getvalue())
                self.assertFalse(Path(self.cfg['token_file']).exists())

    def test_existing_file_is_preserved_and_cleanup_not_attempted(self):
        Path(self.cfg['token_file']).write_text(self.token)
        config = Path(self.tmp.name) / 'inputs'; config.write_text(json.dumps(self.cfg))
        out = io.StringIO()
        with patch.object(sys, 'argv', ['weekly', 'prepare-only', str(config)]), \
             patch.object(w, 'cleanup') as cleanup, contextlib.redirect_stdout(out):
            self.assertEqual(w.main(), 1)
        cleanup.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())['stage'], 'input')
        self.assertEqual(json.loads(out.getvalue())['cleanup'], 'not_attempted')
        self.assertEqual(Path(self.cfg['token_file']).read_text(), self.token)
        self.assertNotIn(self.token, out.getvalue())


if __name__ == '__main__': unittest.main()
