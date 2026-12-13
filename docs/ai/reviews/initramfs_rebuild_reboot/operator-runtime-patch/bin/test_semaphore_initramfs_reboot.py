"""Wrapper contract tests; all files under /tmp and no network or real token."""
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).with_name('semaphore-initramfs-reboot')
loader = importlib.machinery.SourceFileLoader('wrapper', str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
wrapper = importlib.util.module_from_spec(spec)
loader.exec_module(wrapper)


class WrapperTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='initramfs-wrapper-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.token = self.root / 'fixture-token'
        self.token.write_text('inert-test-value')
        self.token.chmod(0o600)
        self.audit = self.root / 'audit/events.jsonl'
        for name, value in (('TOKEN_FILE', self.token), ('AUDIT_FILE', self.audit)):
            active = patch.object(wrapper, name, value)
            active.start()
            self.addCleanup(active.stop)
        hostname = patch.object(wrapper.socket, 'gethostname', return_value='quory')
        hostname.start()
        self.addCleanup(hostname.stop)
        self.templates = [dict(id=2, name=wrapper.TEMPLATE_NAME, playbook=wrapper.PLAYBOOK)]
        self.projects = [dict(id=1, name=wrapper.PROJECT_NAME)]
        self.tasks = []
        self.response = dict(id=3, template_id=2)
        self.calls = []
        self.fail_api = False

    def api(self, method, path, token, payload=None):
        self.assertEqual(token, 'inert-test-value')
        self.calls.append((method, path, payload))
        if self.fail_api:
            raise wrapper.Refused('API request failed; verify task list before retrying')
        if method == 'POST':
            return self.response
        return {'/projects': self.projects, '/project/1/templates': self.templates,
                '/project/1/tasks': self.tasks}[path]

    def execute(self, argv):
        output = io.StringIO()
        with patch.object(wrapper, 'api', side_effect=self.api), contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = wrapper.main(argv)
        self.assertNotIn('inert-test-value', output.getvalue())
        self.assertNotIn('inert-test-value', self.audit.read_text() if self.audit.exists() else '')
        return result

    def events(self):
        return [json.loads(line) for line in self.audit.read_text().splitlines()]

    def test_launch_exact_template_and_node_with_automatic_confirmation(self):
        self.assertEqual(self.execute(['authy']), 0)
        payload = self.calls[-1][2]
        self.assertEqual(set(payload), {'template_id', 'environment'})
        self.assertEqual(payload['template_id'], 2)
        self.assertEqual(json.loads(payload['environment']), dict(target_host='authy',
            initramfs_rebuild_reboot_confirm='authy', initramfs_rebuild_reboot_phase='rebuild'))
        self.assertEqual([e['result'] for e in self.events()], ['requested', 'started'])
        self.assertEqual(set(self.events()[-1]), {'time', 'node', 'result', 'task_id', 'detail'})
        self.assertTrue(self.events()[-1]['time'].endswith('+09:00'))
        self.assertEqual(self.audit.stat().st_mode & 0o777, 0o600)

    def test_post_only_quory(self):
        self.assertEqual(self.execute(['quory', '--post']), 0)
        self.assertEqual(json.loads(self.calls[-1][2]['environment'])['initramfs_rebuild_reboot_phase'], 'post')
        self.calls.clear()
        self.assertNotEqual(self.execute(['ansy', '--post']), 0)
        self.assertEqual(self.calls, [])

    def test_argument_surface_rejects_extra_options_and_multiple_nodes(self):
        for argv in (['sandbox'], ['ansy', 'authy'], ['ansy', '--template', '3'], ['ansy', '--phase', 'post']):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                wrapper.main(argv)
        self.assertEqual(self.calls, [])

    def test_wrong_host_or_insecure_missing_token_prevents_api(self):
        with patch.object(wrapper.socket, 'gethostname', return_value='decoy'):
            self.assertNotEqual(self.execute(['ansy']), 0)
        self.token.chmod(0o644)
        self.assertNotEqual(self.execute(['ansy']), 0)
        self.token.unlink()
        self.assertNotEqual(self.execute(['ansy']), 0)
        self.assertEqual(self.calls, [])

    def test_template_name_path_uniqueness_and_project_resolution(self):
        original = copy.deepcopy(self.templates)
        for templates in ([], original * 2, [dict(original[0], playbook='wrong.yml')],
                          [dict(original[0], name='wrong')], [dict(original[0], id=True)]):
            self.templates = templates
            self.assertNotEqual(self.execute(['ansy']), 0)
            self.assertFalse(any(c[0] == 'POST' for c in self.calls))
        self.templates = original
        self.projects *= 2
        self.assertNotEqual(self.execute(['ansy']), 0)

    def test_active_and_unknown_status_same_template_refuse(self):
        for status in ('waiting', 'starting', 'running', 'stopping', '', None, 'unknown'):
            self.tasks = [dict(template_id=2, status=status)]
            self.assertNotEqual(self.execute(['ansy']), 0)
        self.assertFalse(any(c[0] == 'POST' for c in self.calls))

    def test_terminal_and_other_template_jobs_allow_launch(self):
        self.tasks = [dict(template_id=2, status=s) for s in ('success', 'error', 'stopped')]
        self.tasks.append(dict(template_id=9, status='running'))
        self.assertEqual(self.execute(['ansy']), 0)

    def test_bad_task_list_and_api_failure_refuse(self):
        for tasks in (None, {}, ['bad'], [dict(template_id='2', status='running')]):
            self.tasks = tasks
            self.assertNotEqual(self.execute(['ansy']), 0)
        self.fail_api = True
        self.assertNotEqual(self.execute(['ansy']), 0)
        self.assertFalse(any(c[0] == 'POST' for c in self.calls))

    def test_unexpected_response_has_audit_and_never_retries(self):
        self.response = dict(id=4, template_id=9)
        self.assertNotEqual(self.execute(['ansy']), 0)
        self.assertEqual(len([c for c in self.calls if c[0] == 'POST']), 1)
        self.assertIn('started_unexpected_template', [e['result'] for e in self.events()])

    def test_redirect_rejected(self):
        with self.assertRaises(wrapper.Refused):
            wrapper.NoRedirect().redirect_request(None, None, 302, '', {}, 'https://example.invalid')

    def test_audit_directory_permissions_refuse_before_api(self):
        self.audit.parent.mkdir(mode=0o755)
        self.assertNotEqual(self.execute(['ansy']), 0)
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
