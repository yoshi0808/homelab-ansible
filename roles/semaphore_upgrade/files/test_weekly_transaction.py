"""Run detached's production main with fake service, jobs, and credential I/O."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('weekly_transaction_detached', Path(__file__).with_name('semaphore-upgrade-detached.py'))
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)


class Transactions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp'); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = {'mode': 'upgrade', 'weekly': True, 'host': 'quory', 'transaction': 'b' * 32,
                    'origin_job_id': '9', 'job_wait_timeout': 1, 'service': 'fake.service',
                    'binary': str(self.root / 'binary'), 'db': str(self.root / 'db'),
                    'backup_dir': str(self.root), 'current_version': '2.20.23', 'target_version': '2.20.26',
                    'current_edition': 'community', 'target_edition': 'community',
                    'target_binary_sha256': 'a' * 64, 'current_binary_sha256': 'c' * 64,
                    'baseline': {}, 'skip_reading_path_check': True, 'skip_notifications': True,
                    'result_file': str(self.root / 'result'), 'webhook_file': str(self.root / 'webhook'),
                    'notification_suppress_marker': str(self.root / 'marker'), 'weekly_state_root': str(self.root / 'state')}
        self.config = self.root / 'config'; self.events = []

    def execute(self, smoke=None, exclusion=None, wait_error=None, restore_error=None, revoke_error=None, notification_error=None):
        self.config.write_text(json.dumps(self.cfg))
        def check(_cfg, _result, before_stop=False):
            self.events.append('precheck' if before_stop else 'postcheck')
            if smoke: smoke(before_stop)
        def exclude(_cfg, value):
            self.events.append(('exclude', value))
            if exclusion: raise exclusion
        def notifications(_cfg):
            if notification_error: raise notification_error
        def wait(_cfg):
            self.events.append('wait')
            if wait_error: raise wait_error
        def restore(_cfg):
            self.events.append('restore')
            if restore_error: raise restore_error
        def revoke(_cfg):
            self.events.append('revoke')
            if revoke_error: raise revoke_error
        with contextlib.ExitStack() as stack:
            for name, effect in [('assert_notifications_disabled', notifications), ('wait_for_jobs', wait),
                                 ('stop', lambda _svc: self.events.append('stop')),
                                 ('sqlite_backup', lambda *_a: self.events.append('backup')),
                                 ('start_and_verify', lambda *_a: self.events.append('verify')),
                                 ('checked_smoke', check), ('record_success', lambda _cfg: self.events.append('pass')),
                                 ('exclude_version', exclude), ('restore', restore),
                                 ('undo_install_without_stop', lambda _cfg: self.events.append('undo')),
                                 ('revoke_smoke', revoke),
                                 ('prune_generations', lambda _cfg: self.events.append('prune'))]:
                stack.enter_context(patch.object(d, name, side_effect=effect))
            stack.enter_context(patch.object(sys, 'argv', ['detached', str(self.config)]))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            code = d.main()
        return code, json.loads((self.root / 'result').read_text())

    def test_precheck_unknown_aborts_before_stop_does_not_exclude(self):
        def fail(before):
            if before: raise d.SmokeFailure('unknown launch')
        code, result = self.execute(fail)
        self.assertEqual(code, 0); self.assertEqual(result['status'], 'aborted')
        self.assertEqual(self.events, ['wait', 'precheck', 'undo', 'revoke'])
        self.assertFalse(result['service_stop_attempted'])
        self.assertEqual(json.loads((self.root / 'outcome.json').read_text())['status'], 'aborted')

    def test_two_terminal_errors_and_indeterminate_postcheck_rollback(self):
        for error in (d.SmokeTerminalFailure('two errors'), d.SmokeFailure('timeout'), d.SmokeFailure('unknown start')):
            self.events.clear()
            def fail(before):
                if not before: raise error
            code, result = self.execute(fail)
            self.assertEqual(code, 1); self.assertEqual(result['rollback'], 'success')
            self.assertLess(self.events.index(('exclude', '2.20.26')), self.events.index('restore'))
            self.assertEqual(result['transaction'], 'b' * 32)
            self.assertNotIn('pass', self.events)
            self.assertEqual(json.loads((self.root / 'outcome.json').read_text())['status'], 'failed')

    def test_exclusion_write_failure_still_restores(self):
        def fail(before):
            if not before: raise d.SmokeFailure('bad')
        code, result = self.execute(fail, OSError('state write failed'))
        self.assertEqual(code, 1); self.assertEqual(result['rollback'], 'success')
        self.assertIn('restore', self.events)
        self.assertIn('exclusion_error', result)

    def test_success_pass_precedes_cleanup_and_result_is_correlated(self):
        code, result = self.execute()
        self.assertEqual(code, 0)
        self.assertEqual(self.events, ['wait', 'precheck', 'wait', 'stop', 'backup', 'verify', 'postcheck', 'pass', 'revoke', 'prune'])
        self.assertEqual((result['host'], result['version'], result['binary_sha256'], result['transaction']),
                         ('quory', '2.20.26', 'a' * 64, 'b' * 32))

    def test_manual_rollback_excludes_live_version_not_saved_target(self):
        self.cfg.update(mode='rollback', weekly=False, pre_rollback_dir=str(self.root), host='ansy')
        (self.root / 'binary').write_bytes(b'new')
        with patch.object(d, 'version', return_value='2.20.27'), patch.object(d, 'counts', return_value={}):
            code, result = self.execute()
        self.assertEqual(code, 0)
        self.assertFalse((self.root / 'outcome.json').exists())
        self.assertIn(('exclude', '2.20.27'), self.events)
        self.assertNotIn(('exclude', '2.20.26'), self.events)
        self.assertLess(self.events.index(('exclude', '2.20.27')), self.events.index('restore'))

    def test_manual_rollback_record_failure_still_restores(self):
        self.cfg.update(mode='rollback', weekly=False, pre_rollback_dir=str(self.root), host='ansy')
        (self.root / 'binary').write_bytes(b'new')
        with patch.object(d, 'version', return_value='2.20.27'), patch.object(d, 'counts', return_value={}):
            code, result = self.execute(exclusion=OSError('ledger unavailable'))
        self.assertEqual(code, 1)
        self.assertNotIn('stop', self.events)
        self.assertIn('restore', self.events)
        self.assertIn('exclusion_error', result)

    def test_final_outcome_success_and_manual_upgrade_omission(self):
        code, result = self.execute()
        outcome = json.loads((self.root / 'outcome.json').read_text())
        self.assertEqual(code, 0)
        self.assertEqual(outcome, {k: result[k] for k in ('status', 'host', 'version', 'binary_sha256', 'transaction')})
        (self.root / 'outcome.json').unlink()
        self.cfg['weekly'] = False
        self.execute()
        self.assertFalse((self.root / 'outcome.json').exists())

    def test_boundary_timeout_records_aborted_without_exclusion(self):
        code, result = self.execute(wait_error=d.BoundaryTimeout('other jobs'))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads((self.root / 'outcome.json').read_text())['status'], 'aborted')
        self.assertFalse(any(isinstance(e, tuple) and e[0] == 'exclude' for e in self.events))
        self.assertNotIn('prune', self.events)

    def test_failed_restore_still_records_failed_outcome(self):
        def fail(before):
            if not before: raise d.SmokeFailure('bad')
        code, result = self.execute(fail, restore_error=RuntimeError('restore failed'))
        self.assertEqual(code, 1)
        self.assertEqual(result['rollback'], 'failed')
        self.assertEqual(json.loads((self.root / 'outcome.json').read_text())['status'], 'failed')
        self.assertNotIn('prune', self.events)

    def test_token_cleanup_failure_is_recorded_before_any_pruning(self):
        code, result = self.execute(revoke_error=d.SmokeFailure('cannot revoke'))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads((self.root / 'outcome.json').read_text())['status'], 'failed')
        self.assertNotIn('prune', self.events)

    def test_outcome_write_error_is_a_failed_result(self):
        original = d.write_result
        def write(path, result):
            if Path(path).name == 'outcome.json': raise OSError('disk full')
            return original(path, result)
        with patch.object(d, 'write_result', side_effect=write):
            code, result = self.execute()
        self.assertEqual(code, 1)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('outcome_error', result)
        self.assertNotIn('prune', self.events)

    def test_notification_mismatch_stops_before_service_boundary(self):
        self.cfg['host'] = 'ansy'
        code, result = self.execute(notification_error=RuntimeError('alerts enabled'))
        self.assertEqual(code, 1)
        self.assertNotIn('stop', self.events)
        self.assertNotIn('restore', self.events)
        self.assertIn('undo', self.events)
        self.assertFalse(result['service_stop_attempted'])


if __name__ == '__main__': unittest.main()
