import secrets
"""Smoke unit tests without HTTP transport; complement test_smoke.py, not a replacement."""
from contextlib import contextmanager, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'detached', Path(__file__).with_name('semaphore-upgrade-detached.py'))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
FIXTURE_TOKEN = secrets.token_hex(32)


class Response(io.BytesIO):
    status = 200

    def __init__(self, value):
        super().__init__(json.dumps(value).encode())


class SmokeUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='semaphore-smoke-unit-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.token = self.root / 'token'
        self.token.write_text(FIXTURE_TOKEN)
        self.token.chmod(0o600)
        self.smoke = dict(template_id=11, project_name='fixture', token_file=str(self.token),
                          api_url='http://127.0.0.1/api', timeout=2, api_timeout=1)
        self.calls = []
        self.states = ['success']
        self.phase_fault = None
        self.fault = None
        self.nonce = None

    def open(self, request, *, timeout):
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, self.smoke['api_timeout'])
        self.assertEqual(request.get_header('Authorization'), 'Bearer ' + FIXTURE_TOKEN)
        self.calls.append((request.method, request.full_url))
        path = request.full_url.removeprefix(self.smoke['api_url'])
        if path == '/projects':
            phase, value = 'projects', [{'id': 7, 'name': 'fixture'}]
        elif path == '/project/7/tasks':
            body = json.loads(request.data)
            self.assertEqual(body['template_id'], 11)
            self.assertIsInstance(body['environment'], str)
            self.nonce = json.loads(body['environment'])['smoke_nonce']
            phase, value = 'launch', {'id': 23, 'template_id': 11}
        elif path == '/project/7/tasks/23':
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            phase, value = 'status', {'id': 23, 'template_id': 11, 'status': state}
        elif path == '/project/7/tasks/23/output':
            phase, value = 'output', [{'output': self.nonce + ' ' + FIXTURE_TOKEN}]
        else:
            raise OSError('unrecognized path')
        if phase == self.phase_fault:
            if self.fault == 'exception':
                raise OSError(FIXTURE_TOKEN)
            if self.fault == 'json':
                return io.BytesIO(FIXTURE_TOKEN.encode())
            if self.fault == 'shape':
                value = None
            if self.fault == 'nonce':
                value = [{'output': FIXTURE_TOKEN}]
            if self.fault == 'output_type':
                value = [{'output': None}]
            if self.fault == 'wrong_template':
                value['template_id'] = 99
            if self.fault == 'wrong_id':
                value['id'] = 24
            if self.fault == 'slow':
                time.sleep(1.2)
            if self.fault == 'empty':
                value = []
            if self.fault == 'duplicate':
                value *= 2
            if self.fault == 'http':
                response = Response({'error': FIXTURE_TOKEN})
                response.status = 500
                return response
        return Response(value)

    @contextmanager
    def mocks(self):
        fstat = os.fstat

        def root_metadata(fd):
            value = fstat(fd)
            return SimpleNamespace(st_mode=value.st_mode, st_uid=0)

        with patch.object(mod.os, 'fstat', side_effect=root_metadata), \
             patch.object(mod.urllib.request, 'build_opener', return_value=SimpleNamespace(open=self.open)):
            yield

    def run_smoke(self):
        result = {}
        with self.mocks():
            mod.run_smoke({'smoke': self.smoke}, result)
        return result

    def test_success_pending_nonce_and_no_alarm_left(self):
        self.states = ['waiting', 'starting', 'running', 'success']
        handler = signal.getsignal(signal.SIGALRM)
        with patch.object(mod.time, 'sleep'):
            result = self.run_smoke()
        self.assertEqual(result['smoke'], {'status': 'success', 'task_id': 23})
        self.assertEqual(len(self.nonce), 64)
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(signal.getsignal(signal.SIGALRM), handler)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))

    def test_missing_config_has_no_new_result_or_api_calls(self):
        with self.mocks(), patch.object(mod, 'smoke_token', side_effect=AssertionError('read')):
            result = {}
            mod.run_smoke({}, result)
        self.assertEqual((result, self.calls), ({}, []))

    def test_errors_are_fixed_diagnostics_at_every_phase(self):
        for phase in ('projects', 'launch', 'status', 'output'):
            for fault in ('exception', 'json', 'shape', 'http'):
                with self.subTest(phase=phase, fault=fault):
                    self.phase_fault, self.fault = phase, fault
                    result, output = {}, io.StringIO()
                    with self.mocks(), redirect_stdout(output):
                        with self.assertRaises(mod.SmokeFailure) as error:
                            mod.run_smoke({'smoke': self.smoke}, result)
                    self.assertEqual(result['smoke']['status'], 'failed')
                    self.assertNotIn(FIXTURE_TOKEN, str(error.exception) + output.getvalue() + json.dumps(result))

    def test_output_ids_templates_and_project_ambiguity_fail(self):
        for phase, fault in [('projects', 'duplicate'), ('launch', 'wrong_template'),
                            ('status', 'wrong_template'), ('status', 'wrong_id'),
                            ('output', 'empty'), ('output', 'output_type'), ('output', 'nonce')]:
            with self.subTest(phase=phase, fault=fault):
                self.phase_fault, self.fault = phase, fault
                with self.assertRaises(mod.SmokeFailure):
                    self.run_smoke()

    def test_terminal_failure_and_unknown_status(self):
        for status in ('error', 'stopped', 'unknown', None, 123, {}):
            with self.subTest(status=status):
                self.states = [status]
                with self.assertRaises(mod.SmokeFailure):
                    self.run_smoke()

    def test_deadline_bounds_each_complete_api_call(self):
        for phase in ('projects', 'launch', 'status', 'output'):
            with self.subTest(phase=phase):
                self.phase_fault, self.fault = phase, 'slow'
                started = time.monotonic()
                with self.assertRaisesRegex(mod.SmokeFailure, 'deadline'):
                    self.run_smoke()
                self.assertLess(time.monotonic() - started, 1.5)

    def test_total_deadline_includes_several_calls(self):
        self.smoke.update(timeout=1, api_timeout=1)
        original_open = self.open

        def delayed(*args, **kwargs):
            time.sleep(0.3)
            return original_open(*args, **kwargs)

        self.open = delayed
        started = time.monotonic()
        with self.assertRaisesRegex(mod.SmokeFailure, 'deadline'):
            self.run_smoke()
        self.assertLess(time.monotonic() - started, 1.5)

    def test_total_timeout_while_pending(self):
        self.smoke['timeout'] = 1
        self.states = ['running']
        with self.assertRaisesRegex(mod.SmokeFailure, 'deadline'):
            self.run_smoke()

    def test_invalid_config_token_permissions_and_content(self):
        for value in (0, 601, True, '600', None):
            self.smoke['timeout'] = value
            with self.subTest(timeout=value), self.assertRaises(mod.SmokeFailure):
                self.run_smoke()
        self.smoke['timeout'] = 2
        self.token.chmod(0o644)
        with self.assertRaisesRegex(mod.SmokeFailure, '0600'):
            self.run_smoke()
        self.token.chmod(0o600)
        for content in ('', secrets.token_hex(8) + '\n' + secrets.token_hex(8), secrets.token_hex(8193)):
            self.token.write_text(content)
            with self.subTest(size=len(content)), self.assertRaises(mod.SmokeFailure):
                self.run_smoke()
        self.assertEqual(self.calls, [])

    def test_nonroot_and_symlink_token_fail(self):
        with patch.object(mod.os, 'fstat', return_value=SimpleNamespace(st_mode=0o100600, st_uid=1000)):
            with self.assertRaises(mod.SmokeFailure):
                mod.smoke_token(self.token)
        link = self.root / 'link'
        link.symlink_to(self.token)
        with self.assertRaises(OSError):
            mod.smoke_token(link)

    def main_config(self, mode='upgrade'):
        return dict(mode=mode, backup_dir=str(self.root), pre_rollback_dir=str(self.root),
                    service='fixture', db=str(self.root / 'db'), binary=str(self.root / 'binary'),
                    current_version='2.19.12', current_edition='community',
                    current_binary_sha256='old', target_version='2.20.23', target_edition='community',
                    target_binary_sha256='new', baseline={}, smoke=self.smoke,
                    query_baseline_keys=['old'], pre_rollback_query_baseline_keys=['old', 'new'],
                    skip_notifications=True, skip_reading_path_check=True,
                    result_file=str(self.root / 'result.json'),
                    webhook_file=str(self.root / 'webhook'),
                    notification_suppress_marker=str(self.root / 'marker'))

    def execute_main(self, cfg, verify, restore):
        config = self.root / 'config.json'
        config.write_text(json.dumps(cfg))
        stdout = io.StringIO()
        with self.mocks(), redirect_stdout(stdout), \
             patch.object(sys, 'argv', ['detached', str(config)]), \
             patch.object(mod, 'wait_for_jobs'), patch.object(mod, 'stop'), \
             patch.object(mod, 'sqlite_backup'), patch.object(mod, 'start_and_verify', side_effect=verify), \
             patch.object(mod, 'restore', side_effect=restore), \
             patch.object(mod.shutil, 'copy2'), patch.object(mod, 'restore_database'), \
             patch.object(mod, 'version', return_value='2.20.23'), patch.object(mod, 'sha256', return_value='new'), \
             patch.object(mod, 'counts', return_value={}), \
             patch.object(mod, 'notify', side_effect=AssertionError('notification')), \
             patch.object(mod, 'run', side_effect=AssertionError('host command')):
            code = mod.main()
        text = (self.root / 'result.json').read_text()
        self.assertNotIn(FIXTURE_TOKEN, text + stdout.getvalue())
        return code, json.loads(text)

    def test_smoke_failures_trigger_automatic_restore_once_without_repeating_smoke(self):
        cases = [('success', None, None), ('error', None, None), ('stopped', None, None),
                 ('unknown', None, None), ('success', 'output', 'nonce'),
                 ('success', 'launch', 'exception'), ('success', 'status', 'shape')]
        for status, phase, fault in cases:
            with self.subTest(status=status, phase=phase, fault=fault):
                self.states, self.calls = [status], []
                self.phase_fault, self.fault = phase, fault
                events = []
                code, result = self.execute_main(
                    self.main_config(), lambda *_: events.append('verify'), lambda *_: events.append('restore'))
                success = status == 'success' and phase is None
                self.assertEqual((code, result['status']), (0, 'success') if success else (1, 'failed'))
                self.assertEqual(events, ['verify'] if success else ['verify', 'restore'])
                self.assertEqual(sum(method == 'POST' for method, _ in self.calls), 1)
                if not success:
                    self.assertEqual(result['rollback'], 'success')
                    self.assertEqual(result['rollback_verification']['job_execution'], 'not_verified')

    def test_failed_start_does_not_run_smoke(self):
        def failed(*_):
            raise RuntimeError('health failed')
        code, result = self.execute_main(self.main_config(), failed, lambda *_: None)
        self.assertEqual((code, result['rollback']), (1, 'success'))
        self.assertEqual(self.calls, [])

    def test_explicit_restore_never_runs_smoke_and_recovery_uses_newer_baseline(self):
        events = []
        code, result = self.execute_main(self.main_config('rollback'), lambda *_: None, lambda *_: events.append('restore'))
        self.assertEqual((code, result['status'], events, self.calls), (0, 'success', ['restore'], []))
        self.assertEqual(result['rollback_verification']['job_execution'], 'not_verified')

        def failed(*_):
            raise RuntimeError('old restore failed')

        def recovered(cfg, *_):
            self.assertEqual(cfg['query_baseline_keys'], ['old', 'new'])

        code, result = self.execute_main(self.main_config('rollback'), recovered, failed)
        self.assertEqual((code, result['pre_rollback_recovery']), (1, 'success'))
        self.assertEqual(self.calls, [])

    def test_query_observations_survive_successful_main_result(self):
        cfg = self.main_config()
        del cfg['smoke']

        def verify(cfg, *_):
            cfg['_reading_path_observations'] = [{'version': '2.20.23', 'additional_keys': ['new']}]

        code, result = self.execute_main(cfg, verify, lambda *_: None)
        self.assertEqual((code, result['reading_path_observations'][0]['additional_keys']), (0, ['new']))
        self.assertNotIn('smoke', result)

    def test_no_redirect_handler(self):
        self.assertIsNone(mod.NoSmokeRedirect().redirect_request(None, None, 302, '', {}, 'http://127.0.0.1/leak'))


if __name__ == '__main__':
    unittest.main()
