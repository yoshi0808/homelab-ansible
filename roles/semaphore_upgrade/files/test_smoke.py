import secrets
"""Loopback-only Semaphore API fixtures; all host/service actions are mocked."""
from contextlib import contextmanager, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'detached', Path(__file__).with_name('semaphore-upgrade-detached.py'))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# Synthetic, never an authentication credential for a real service.
FIXTURE_TOKEN = secrets.token_hex(32)


class FakeAPI(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), Handler)
        self.calls = []
        self.nonce = None
        self.states = ['waiting', 'starting', 'running', 'success']
        self.break_phase = None
        self.fault = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        self.respond()

    def do_GET(self):
        self.respond()

    def respond(self):
        server = self.server
        server.calls.append((self.command, self.path))
        if self.headers.get('Authorization') != 'Bearer ' + FIXTURE_TOKEN:
            self.send_error(401)
            return
        if self.path == '/api/projects':
            phase = 'projects'
            data = [{'id': 7, 'name': 'fixture'}]
        elif self.path == '/api/project/7/tasks' and self.command == 'POST':
            phase = 'launch'
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            server.nonce = json.loads(payload['environment'])['smoke_nonce']
            data = {'id': 23, 'template_id': payload['template_id']}
        elif self.path == '/api/project/7/tasks/23':
            phase = 'status'
            status = server.states.pop(0) if len(server.states) > 1 else server.states[0]
            data = {'id': 23, 'template_id': 11, 'status': status}
        elif self.path == '/api/project/7/tasks/23/output':
            phase = 'output'
            data = [{'output': 'echo: ' + server.nonce}]
        else:
            self.send_error(404)
            return
        status = 201 if phase == 'launch' else 200
        raw = None
        if phase == server.break_phase:
            fault = server.fault
            if fault == 'disconnect':
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            if fault == 'http':
                status, data = 500, {'error': FIXTURE_TOKEN}
            elif fault == 'redirect':
                self.send_response(302)
                self.send_header('Location', '/credential-leak')
                self.end_headers()
                return
            elif fault == 'json':
                raw = FIXTURE_TOKEN.encode()
            elif fault == 'shape':
                data = {'output': FIXTURE_TOKEN} if phase == 'output' else []
            elif fault == 'missing_nonce':
                data = [{'output': FIXTURE_TOKEN}]
            elif fault == 'wrong_id':
                data['id'] = 24
            elif fault == 'wrong_template':
                data['template_id'] = 12
            elif fault == 'wrong_output_type':
                data = [{'output': None}]
            elif fault == 'empty':
                data = []
            elif fault == 'duplicate_project':
                data = data * 2
            elif fault in ('delay', 'trickle'):
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.end_headers()
                try:
                    if fault == 'delay':
                        time.sleep(1.2)
                        self.wfile.write(raw)
                    else:
                        for byte in raw:
                            self.wfile.write(bytes([byte]))
                            self.wfile.flush()
                            time.sleep(0.1)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
        raw = json.dumps(data).encode() if raw is None else raw
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class SmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='semaphore-smoke-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.token = self.root / 'token'
        self.token.write_text(FIXTURE_TOKEN)
        self.token.chmod(0o600)
        self.server = FakeAPI()
        thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.smoke = dict(template_id=11, project_name='fixture', token_file=str(self.token),
                          api_url=f'http://127.0.0.1:{self.server.server_port}/api',
                          timeout=2, api_timeout=1)

    @contextmanager
    def root_file_metadata(self):
        # Fixture runs unprivileged. Only ownership metadata is simulated;
        # real file reading, HTTP requests and deadline timers are exercised.
        original = os.fstat

        def metadata(fd):
            value = original(fd)
            return SimpleNamespace(st_mode=value.st_mode, st_uid=0)

        with patch.object(mod.os, 'fstat', side_effect=metadata):
            yield

    def exercise(self):
        result = {}
        with self.root_file_metadata():
            mod.run_smoke({'smoke': self.smoke}, result)
        return result

    def test_success_includes_nonce_and_all_known_pending_states(self):
        # Real poll loop, accelerated without changing its clock/deadline.
        original_sleep = time.sleep
        with patch.object(mod.time, 'sleep', side_effect=lambda _: original_sleep(0.001)):
            result = self.exercise()
        self.assertEqual(result, {'smoke': {'status': 'success', 'task_id': 23}})
        self.assertEqual(len(self.server.nonce), 64)
        self.assertEqual(self.server.calls[1], ('POST', '/api/project/7/tasks'))
        self.assertEqual(len(self.server.calls), 7)

    def test_omitted_smoke_never_reads_token_or_calls_api(self):
        with patch.object(mod, 'smoke_token', side_effect=AssertionError('token read')):
            result = {}
            mod.run_smoke({}, result)
        self.assertEqual(result, {})
        self.assertEqual(self.server.calls, [])

    def test_all_failure_responses_fail_closed_without_credential_output(self):
        for phase in ('projects', 'launch', 'status', 'output'):
            for fault in ('disconnect', 'http', 'redirect', 'json', 'shape'):
                with self.subTest(phase=phase, fault=fault):
                    self.server.states = ['success']
                    self.server.break_phase, self.server.fault = phase, fault
                    result, stdout = {}, io.StringIO()
                    with self.root_file_metadata(), redirect_stdout(stdout):
                        with self.assertRaises(mod.SmokeFailure) as error:
                            mod.run_smoke({'smoke': self.smoke}, result)
                    self.assertEqual(result['smoke']['status'], 'failed')
                    self.assertNotIn(FIXTURE_TOKEN, str(error.exception) + stdout.getvalue() + json.dumps(result))
                    self.assertFalse(any(path == '/credential-leak' for _, path in self.server.calls))

    def test_malformed_ids_output_and_nonce_fail(self):
        for phase, fault in [('projects', 'duplicate_project'), ('launch', 'wrong_id'),
                            ('launch', 'wrong_template'), ('status', 'wrong_id'),
                            ('status', 'wrong_template'), ('output', 'empty'),
                            ('output', 'wrong_output_type'), ('output', 'missing_nonce')]:
            with self.subTest(phase=phase, fault=fault):
                self.server.states = ['success']
                self.server.break_phase, self.server.fault = phase, fault
                # A positive launch id is accepted, but the next mismatched
                # task endpoint must still fail before success is reported.
                with self.assertRaises(mod.SmokeFailure):
                    self.exercise()

    def test_error_stopped_unknown_and_missing_status_fail(self):
        for state in ('error', 'stopped', 'new-unknown-state', None, '', 123):
            with self.subTest(state=state):
                self.server.states = [state]
                with self.assertRaises(mod.SmokeFailure):
                    self.exercise()

    def test_pending_status_exhausts_total_deadline(self):
        self.server.states = ['running']
        self.smoke['timeout'] = 1
        started = time.monotonic()
        with self.assertRaisesRegex(mod.SmokeFailure, 'deadline'):
            self.exercise()
        self.assertLess(time.monotonic() - started, 1.5)

    def test_each_api_phase_is_bounded_even_for_trickling_body(self):
        for phase in ('projects', 'launch', 'status', 'output'):
            for fault in ('delay', 'trickle'):
                with self.subTest(phase=phase, fault=fault):
                    self.server.states = ['success']
                    self.server.break_phase, self.server.fault = phase, fault
                    started = time.monotonic()
                    with self.assertRaises(mod.SmokeFailure):
                        self.exercise()
                    self.assertLess(time.monotonic() - started, 1.5)

    def test_api_connection_refused(self):
        # A bound but non-listening socket reserves an unused loopback port.
        with socket.socket() as unavailable:
            unavailable.bind(('127.0.0.1', 0))
            self.smoke['api_url'] = f'http://127.0.0.1:{unavailable.getsockname()[1]}/api'
            with self.assertRaises(mod.SmokeFailure):
                self.exercise()

    def test_invalid_configuration_and_token_never_succeeds(self):
        for value in (0, 601, True, '600', None):
            with self.subTest(timeout=value):
                self.smoke['timeout'] = value
                with self.assertRaises(mod.SmokeFailure):
                    self.exercise()
        self.smoke['timeout'] = 2
        self.token.chmod(0o644)
        with self.assertRaisesRegex(mod.SmokeFailure, '0600'):
            self.exercise()
        self.assertEqual(self.server.calls, [])

    def test_token_reader_rejects_nonroot_symlink_and_invalid_content(self):
        with patch.object(mod.os, 'fstat', return_value=SimpleNamespace(st_mode=0o100600, st_uid=1000)):
            with self.assertRaises(mod.SmokeFailure):
                mod.smoke_token(self.token)
        link = self.root / 'link'
        link.symlink_to(self.token)
        with self.assertRaises(OSError):
            mod.smoke_token(link)
        for content in ('', secrets.token_hex(8) + '\n' + secrets.token_hex(8), secrets.token_hex(8193)):
            self.token.write_text(content)
            with self.root_file_metadata(), self.assertRaises(mod.SmokeFailure):
                mod.smoke_token(self.token)

    def test_alarms_restore_existing_handler_and_timer(self):
        handler = signal.getsignal(signal.SIGALRM)
        self.server.states = ['success']
        self.exercise()
        self.assertEqual(signal.getsignal(signal.SIGALRM), handler)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))

    def test_main_smoke_failure_rolls_back_once_and_never_repeats_smoke(self):
        for state in ('success', 'error', 'stopped', 'unknown'):
            with self.subTest(state=state):
                self.server.states = [state]
                self.server.calls = []
                cfg = dict(mode='upgrade', backup_dir=str(self.root), service='fixture',
                           db=str(self.root / 'db'), binary=str(self.root / 'binary'),
                           current_version='2.19.12', current_edition='community',
                           current_binary_sha256='old', target_version='2.20.23',
                           target_binary_sha256='new', baseline={}, smoke=self.smoke,
                           skip_notifications=True, skip_reading_path_check=True,
                           result_file=str(self.root / 'result.json'),
                           webhook_file=str(self.root / 'webhook'),
                           notification_suppress_marker=str(self.root / 'marker'))
                config = self.root / 'config.json'
                config.write_text(json.dumps(cfg))
                stdout = io.StringIO()
                with self.root_file_metadata(), redirect_stdout(stdout), \
                     patch.object(sys, 'argv', ['detached', str(config)]), \
                     patch.object(mod, 'wait_for_jobs'), patch.object(mod, 'stop'), \
                     patch.object(mod, 'sqlite_backup'), patch.object(mod, 'start_and_verify') as verify, \
                     patch.object(mod, 'restore') as restore, patch.object(mod, 'notify') as notify, \
                     patch.object(mod, 'run', side_effect=AssertionError('host command')):
                    code = mod.main()
                result_text = (self.root / 'result.json').read_text()
                result = json.loads(result_text)
                self.assertEqual((code, result['status']), (0, 'success') if state == 'success' else (1, 'failed'))
                self.assertEqual(restore.call_count, 0 if state == 'success' else 1)
                verify.assert_called_once()
                notify.assert_not_called()
                self.assertEqual(sum(method == 'POST' for method, _ in self.server.calls), 1)
                if state != 'success':
                    self.assertEqual(result['rollback'], 'success')
                    self.assertEqual(result['rollback_verification']['job_execution'], 'not_verified')
                self.assertNotIn(FIXTURE_TOKEN, result_text + stdout.getvalue())


class QueryTests(unittest.TestCase):
    def test_added_keys_pass_missing_keys_are_named(self):
        with patch.object(mod.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=123)), \
             patch.object(mod, 'run', return_value=subprocess.CompletedProcess([], 0, '{"id":1,"name":"test","new":true}\n', '')):
            result = mod.consumer_query_ok('/fixture', 'consumer', 'owner', ['id', 'name'])
            self.assertEqual(result['additional_keys'], ['new'])
            with self.assertRaisesRegex(RuntimeError, 'missing keys: absent, other'):
                mod.consumer_query_ok('/fixture', 'consumer', 'owner', ['id', 'absent', 'other'])
        for keys in (None, [], {}, 'id', [1], ['']):
            with self.subTest(keys=keys), self.assertRaises(RuntimeError):
                mod.require_query_baseline(keys)

    def test_query_growth_is_written_to_result_and_restore_uses_saved_keys(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            root = Path(tmp)
            (root / 'semaphore.bin').write_text('old')
            (root / 'semaphore-final.db').write_text('snapshot')
            cfg = dict(mode='rollback', backup_dir=tmp, binary=str(root / 'binary'),
                       current_version='2.19.12', current_binary_sha256='old',
                       target_version='2.20.23', target_binary_sha256='new', baseline={},
                       service='fixture', db='unused', query_baseline_keys=['id', 'name'],
                       query_command='/fixture', query_user='consumer', service_owner='owner',
                       health_timeout=10, stability_seconds=0, http_url='unused',
                       skip_notifications=True, result_file=str(root / 'result.json'),
                       notification_suppress_marker=str(root / 'marker'), webhook_file=str(root / 'webhook'))
            with patch.object(mod, 'stop'), patch.object(mod, 'restore_database'), \
                 patch.object(mod, 'run', return_value=subprocess.CompletedProcess([], 0, 'active', '')), \
                 patch.object(mod, 'http_ok', return_value=True), patch.object(mod, 'version', return_value='2.19.12'), \
                 patch.object(mod, 'sha256', return_value='old'), patch.object(mod, 'counts', return_value={}), \
                 patch.object(mod, 'journal_markers_ok', return_value=True), \
                 patch.object(mod, 'consumer_query_ok', return_value={'additional_keys': ['extra']}) as query:
                mod.restore(cfg)
            self.assertEqual(query.call_args.args[-1], ['id', 'name'])
            self.assertEqual(cfg['_reading_path_observations'], [{'version': '2.19.12', 'additional_keys': ['extra']}])
            del cfg['query_baseline_keys']
            with patch.object(mod, 'stop') as stop:
                with self.assertRaisesRegex(RuntimeError, 'baseline'):
                    mod.restore(cfg)
                stop.assert_not_called()


if __name__ == '__main__':
    unittest.main()
