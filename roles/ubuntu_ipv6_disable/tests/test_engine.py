"""Execute engine mutations and CLI/flock under /tmp with process effects mocked."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import yaml

from test_guard import module, ROOT, raw, socket_line


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.state = module('engine_under_test', ROOT / 'files/state.py')
        self.temp = tempfile.TemporaryDirectory(prefix='ipv6-engine-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        s = self.state
        s.STATE = self.root / 'state'
        s.RUNTIME = self.root / 'run'
        s.BOOT_ID_FILE = self.root / 'boot-id'
        s.BOOT_ID_FILE.write_text('11111111-1111-1111-1111-111111111111')
        s.NETPLAN = self.root / 'etc/netplan'
        s.NETPLAN.mkdir(parents=True)
        s.SYSCTL = self.root / 'etc/sysctl.d/guard.conf'
        s.CLOUD = self.root / 'etc/cloud/cloud.cfg.d/guard.cfg'
        s.MANAGED = s.NETPLAN / 'managed.yaml'
        s.PROC_CONF = self.root / 'proc'
        s.EXTRA_NETPLAN_DIRS = ()
        self.before = dict(network=dict(version=2, ethernets=dict(fixture0=dict(dhcp4=True))))
        self.source = s.NETPLAN / '50-cloud-init.yaml'
        self.source.write_text(yaml.safe_dump(self.before))
        self.original = dict(all=0, default=0, lo=0, fixture0=0, docker0=1, veth_old=0)
        for name, value in self.original.items():
            self.add_link(name, value)
        self.calls = []
        self.failures = 0
        self.clock = 1700000000.0
        clock_patch = mock.patch.object(s, 'recovery_now', side_effect=lambda: self.clock)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)

        def effective(root=None):
            directory = Path(root) / 'etc/netplan' if root else s.NETPLAN
            entries = list(directory.glob('*.yaml'))
            self.assertEqual(len(entries), 1)
            return yaml.safe_load(entries[0].read_text())

        self.effective_patch = mock.patch.object(s, 'effective', side_effect=effective)
        self.effective_patch.start()
        self.addCleanup(self.effective_patch.stop)

        def run(argv, timeout=30):
            self.calls.append(argv)
            if argv[:2] == ['netplan', 'apply'] and self.failures:
                self.failures -= 1
                return raw('injected netplan failure', 1)
            if argv[:2] == ['systemctl', 'show']:
                return raw('not-found', 1)
            if argv[0] not in ('systemd-run', 'systemctl', 'netplan', 'ip', 'ss'):
                self.fail('Unexpected process invocation: ' + repr(argv))
            return raw('active' if 'is-active' in argv else '')

        patch = mock.patch.object(s, 'run', side_effect=run)
        patch.start()
        self.addCleanup(patch.stop)
        self.token = 'a' * 32

    def add_link(self, name, value):
        path = self.state.PROC_CONF / name / 'disable_ipv6'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(value))

    def cli(self, action, data=None, token=None, advance=True):
        s = self.state
        if action == 'recover' and advance:
            self.clock += 900
        argv = ['state.py', action, '--token', token or self.token]
        with mock.patch.object(sys, 'argv', argv), mock.patch.object(sys, 'stdin', io.StringIO(json.dumps(data))), \
                contextlib.redirect_stdout(io.StringIO()) as output, \
                mock.patch.object(s.fcntl, 'flock', wraps=s.fcntl.flock) as flock:
            s.main()
        if action in ('arm', 'apply', 'recover', 'resume', 'pause', 'retry', 'cancel'):
            self.assertEqual(flock.call_count, 1)
        return json.loads(output.getvalue())

    def arm(self, rollback=False, token=None):
        return self.cli('arm', dict(seconds=600, rollback=rollback, selected='original', expected=self.state.files()), token)

    def test_apply_and_rollback_cli_with_disappeared_and_added_interfaces(self):
        s = self.state
        self.arm()
        self.cli('apply')
        self.assertTrue((s.STATE / ('completed-' + self.token)).exists())
        self.assertEqual(s.sysctls(), {k: 0 if k == 'lo' else 1 for k in self.original})
        self.assertEqual(s.effective(), s.candidate(self.before))
        self.cli('cancel')
        (s.PROC_CONF / 'veth_old/disable_ipv6').unlink()
        (s.PROC_CONF / 'veth_old').rmdir()
        self.add_link('veth_new', 1)
        token = 'b' * 32
        self.arm(rollback=True, token=token)
        self.cli('apply', token=token)
        result = self.cli('compare', dict(selected='original'))
        self.assertTrue(result['ok'])
        self.assertEqual(result['disappeared'], ['veth_old'])
        self.assertEqual(result['added'], ['veth_new'])
        self.assertEqual(s.sysctls()['docker0'], 1)
        self.assertEqual(s.sysctls()['veth_new'], self.original['default'])
        self.cli('cancel', token=token)
        self.assertFalse((s.STATE / 'pending.json').exists())

    def test_recovery_failure_keeps_pending_then_retry_succeeds(self):
        s = self.state
        self.arm()
        self.cli('apply')
        self.failures = 1
        with self.assertRaises(RuntimeError):
            self.cli('recover')
        self.assertTrue((s.STATE / 'pending.json').exists())
        timer = next(c for c in self.calls if c[0] == 'systemd-run')
        self.assertTrue(set(s.RETRY_PROPERTIES) <= set(timer))
        self.cli('recover')
        self.assertFalse((s.STATE / 'pending.json').exists())
        self.assertTrue((s.STATE / ('recovered-' + self.token)).exists())
        self.assertEqual(s.sysctls(), self.original)
        self.assertTrue(any(c[:2] == ['systemctl', 'reset-failed'] for c in self.calls))
        # Same inspect implementation excludes the recovered completion token.
        self.assertIsNone(s.latest_completed())
        (s.STATE / ('completed-' + 'b' * 32)).write_text('fixture newer completion')
        self.assertEqual(s.latest_completed(), 'fixture newer completion')

    def test_resume_after_lost_timer_and_retry_success(self):
        self.arm()
        result = self.cli('resume')
        self.assertTrue(result['recovery_scheduled'])
        resume = [c for c in self.calls if c[0] == 'systemd-run'][-1]
        self.assertIn('--unit=ubuntu-ipv6-retry-' + self.token, resume)
        self.assertTrue(set(self.state.RETRY_PROPERTIES) <= set(resume))
        self.cli('recover')
        self.assertFalse((self.state.STATE / 'pending.json').exists())

    def test_timer_creation_failure_leaves_no_pending_or_setting_change(self):
        s = self.state
        before = s.files()
        original_run = s.run

        def failure(argv, timeout=30):
            if argv[0] == 'systemd-run':
                self.assertFalse((s.STATE / 'pending.json').exists())
                return raw('', 1)
            return original_run(argv, timeout)

        with mock.patch.object(s, 'run', side_effect=failure):
            with self.assertRaises(RuntimeError):
                self.arm()
        self.assertFalse((s.STATE / 'pending.json').exists())
        self.assertEqual(s.files(), before)

    def test_snapshot_rejects_bad_interface_before_creating_immutable_backup(self):
        s = self.state
        with mock.patch.object(s, 'sysctls', return_value={**self.original, 'bad/name': 0}):
            with self.assertRaises(ValueError):
                s.snapshot('original')
        self.assertFalse((s.STATE / 'backups/original.json').exists())
        s.snapshot('original')
        self.assertEqual(s.load_backup('original')['sysctls'], self.original)

    def test_pending_is_committed_only_after_timer_active_acknowledgement(self):
        s = self.state
        original_run = s.run
        observed = []

        def reservation(argv, timeout=30):
            if argv[0] == 'systemd-run' or argv[:2] == ['systemctl', 'is-active']:
                observed.append(argv[0])
                self.assertFalse((s.STATE / 'pending.json').exists())
            return original_run(argv, timeout)

        with mock.patch.object(s, 'run', side_effect=reservation):
            self.assertTrue(self.arm()['armed'])
        self.assertEqual(observed, ['systemd-run', 'systemctl'])
        self.assertTrue((s.STATE / 'pending.json').exists())

    def test_existing_interface_mismatch_fails_but_missing_ephemeral_link_does_not(self):
        s = self.state
        current = dict(self.original)
        current.pop('veth_old')
        self.assertTrue(s.restore_comparison(self.original, current)['ok'])
        current['fixture0'] = 1
        self.assertFalse(s.restore_comparison(self.original, current)['ok'])
        current = {k: v for k, v in self.original.items() if k != 'lo'}
        self.assertFalse(s.restore_comparison(self.original, current)['ok'])

    def test_permanent_failure_exhausts_shared_budget_and_requires_explicit_retry(self):
        s = self.state
        self.arm()
        self.cli('apply')
        self.failures = 100
        for _ in range(s.MAX_RECOVERY_ATTEMPTS - 1):
            with self.assertRaises(RuntimeError):
                self.cli('recover')
        with self.assertRaises(s.RecoveryHalted):
            self.cli('recover')
        count = len([c for c in self.calls if c == ['netplan', 'apply']])
        self.assertEqual(count, 1 + s.MAX_RECOVERY_ATTEMPTS)
        progress = s.recovery_state(self.token)
        self.assertEqual(progress['status'], 'exhausted')
        self.assertEqual(progress['attempts'], s.MAX_RECOVERY_ATTEMPTS)
        self.assertTrue((s.STATE / 'pending.json').exists())
        self.assertFalse((s.STATE / ('recovered-' + self.token)).exists())
        for action in ('resume', 'recover', 'recover'):
            with self.assertRaises(s.RecoveryHalted):
                self.cli(action)
        self.assertEqual(len([c for c in self.calls if c == ['netplan', 'apply']]), count)
        self.failures = 0
        self.cli('retry')
        self.assertTrue(list(s.STATE.glob('recovery-history-*.json')))
        self.assertEqual(s.recovery_state(self.token)['attempts'], 0)
        self.cli('recover')
        self.assertEqual(s.recovery_state(self.token)['status'], 'succeeded')
        self.assertFalse((s.STATE / 'pending.json').exists())

    def test_pause_stops_all_workers_and_blocks_queued_recovery(self):
        s = self.state
        self.arm()
        self.cli('pause')
        stopped = {c[-1] for c in self.calls if c[:2] == ['systemctl', 'stop']}
        self.assertTrue({'ubuntu-ipv6-deadman-' + self.token + '.timer',
                         'ubuntu-ipv6-deadman-' + self.token + '.service',
                         'ubuntu-ipv6-retry-' + self.token + '.service'} <= stopped)
        with mock.patch.object(s, 'restore') as restore:
            for action in ('recover', 'resume'):
                with self.assertRaises(s.RecoveryHalted):
                    self.cli(action)
            restore.assert_not_called()
        self.assertEqual(s.recovery_state(self.token)['status'], 'paused')
        self.assertTrue((s.STATE / 'pending.json').exists())

    def test_counter_write_failure_restores_once_then_halts(self):
        s = self.state
        self.arm()
        with mock.patch.object(s, 'save_recovery', side_effect=OSError('fixture read-only')), \
                mock.patch.object(s, 'restore') as restore:
            with self.assertRaises(s.RecoveryHalted):
                self.cli('recover')
            restore.assert_called_once_with('original')
            for _ in range(2):
                with self.assertRaises(s.RecoveryHalted):
                    self.cli('recover')
            restore.assert_called_once_with('original')
        self.assertEqual(s.emergency_observation(self.token)['status'], 'succeeded')
        self.assertTrue((s.STATE / 'pending.json').exists())

    def test_failed_emergency_is_not_repeated_after_process_or_os_restart(self):
        s = self.state
        self.arm()
        with mock.patch.object(s, 'save_recovery', side_effect=OSError('fixture read-only')), \
                mock.patch.object(s, 'restore', side_effect=RuntimeError('fixture restore failure')) as restore:
            with self.assertRaises(s.RecoveryHalted):
                self.cli('recover')
            self.assertEqual(s.emergency_observation(self.token)['status'], 'failed')
            with self.assertRaises(s.RecoveryHalted):
                self.cli('resume')
            with self.assertRaises(s.RecoveryHalted):
                self.cli('recover')
            # Model /run loss across a boot. The persistent origin boot still
            # fences recovery even though the emergency marker disappeared.
            s.emergency_path(self.token).unlink()
            s.BOOT_ID_FILE.write_text('22222222-2222-2222-2222-222222222222')
            for action in ('resume', 'recover'):
                with self.assertRaises(s.RecoveryHalted):
                    self.cli(action)
            restore.assert_called_once_with('original')
        self.cli('retry')  # Filesystem repaired; explicit operator authorization.
        pending = json.loads((s.STATE / 'pending.json').read_text())
        self.assertEqual(pending['boot_id'], s.current_boot_id())
        self.cli('recover')
        self.assertFalse((s.STATE / 'pending.json').exists())

    def test_interrupted_emergency_claim_requires_explicit_retry(self):
        s = self.state
        self.arm()
        # A worker killed after O_EXCL may leave partial bytes. Existence is
        # sufficient to prohibit a second attempt, regardless of JSON validity.
        s.emergency_path(self.token).write_bytes(b'{partial')
        with mock.patch.object(s, 'restore') as restore:
            with self.assertRaises(s.RecoveryHalted):
                self.cli('recover')
            restore.assert_not_called()
        self.cli('retry')
        archived = list(s.STATE.glob('recovery-emergency-*.json'))
        self.assertTrue(any(p.read_bytes() == b'{partial' for p in archived))
        self.assertFalse(s.emergency_path(self.token).exists())
        self.cli('recover')

    def test_existing_lock_is_read_only_for_emergency_path(self):
        s = self.state
        self.arm()
        real_open = Path.open
        lock_modes = []

        def guarded_open(path, mode='r', *args, **kwargs):
            if path == s.STATE / 'lock':
                lock_modes.append(mode)
                if mode != 'rb':
                    raise OSError('fixture read-only lock filesystem')
            return real_open(path, mode, *args, **kwargs)

        with mock.patch.object(Path, 'open', guarded_open), \
                mock.patch.object(s, 'save_recovery', side_effect=OSError('fixture read-only')), \
                mock.patch.object(s, 'restore') as restore:
            with self.assertRaises(s.RecoveryHalted):
                self.cli('recover')
            restore.assert_called_once_with('original')
        self.assertEqual(lock_modes, ['rb'])

    def test_runtime_preparation_failure_stops_before_timer_or_settings(self):
        s = self.state
        before = s.files()
        with mock.patch.object(s, 'prepare_runtime', side_effect=OSError('fixture runtime unavailable')):
            with self.assertRaises(OSError):
                self.arm()
        self.assertEqual(s.files(), before)
        self.assertFalse(any(c[0] == 'systemd-run' for c in self.calls))

    def test_backoff_preserves_twenty_minute_window_and_does_not_spend_early_attempts(self):
        s = self.state
        self.arm()
        self.failures = s.MAX_RECOVERY_ATTEMPTS - 1
        start = self.clock
        observed = []
        for attempt in range(s.MAX_RECOVERY_ATTEMPTS):
            observed.append(self.clock - start)
            if attempt < s.MAX_RECOVERY_ATTEMPTS - 1:
                with self.assertRaises(RuntimeError):
                    self.cli('recover', advance=False)
                saved = s.recovery_state(self.token)
                self.cli('resume')  # Another service must use the same due time.
                for _ in range(3):
                    with self.assertRaises(s.RecoveryDeferred):
                        self.cli('recover', advance=False)
                    self.assertEqual(s.recovery_state(self.token), saved)
                self.clock += s.RECOVERY_DELAYS[attempt]
            else:
                self.cli('recover', advance=False)
        self.assertEqual(observed, [0, 15, 75, 375, 1275])
        self.assertGreaterEqual(observed[-1], 20 * 60)
        self.assertFalse((s.STATE / 'pending.json').exists())

    def test_explicit_retry_archives_corrupt_record_bytes_and_recovers(self):
        s = self.state
        self.arm()
        for contents in (b'{broken', b'[]', b'\xffinvalid utf-8', b'{"attempts":"bad"}'):
            path = s.STATE / ('recovery-' + self.token + '.json')
            path.write_bytes(contents)
            with self.assertRaises(s.RecoveryHalted):
                self.cli('resume')
            with self.assertRaises(s.RecoveryHalted):
                self.cli('recover')
            self.cli('retry')
            self.assertTrue(any(p.read_bytes() == contents for p in s.STATE.glob('recovery-corrupt-*.json')))
            self.assertEqual(s.recovery_state(self.token)['attempts'], 0)
        self.cli('recover')
        self.assertFalse((s.STATE / 'pending.json').exists())

    def test_clock_rollback_makes_overlong_wait_due_now(self):
        s = self.state
        self.arm()
        self.failures = 1
        with self.assertRaises(RuntimeError):
            self.cli('recover', advance=False)
        self.assertEqual(s.recovery_state(self.token)['attempts'], 1)
        self.clock -= 3600
        with contextlib.redirect_stderr(io.StringIO()) as journal:
            self.cli('recover', advance=False)
        self.assertIn('clock rollback detected', journal.getvalue())
        self.assertEqual(s.recovery_state(self.token)['attempts'], 2)
        self.assertFalse((s.STATE / 'pending.json').exists())
        self.assertEqual(len([c for c in self.calls if c == ['netplan', 'apply']]), 2)

    def test_maximum_wait_is_preserved_but_huge_finite_due_is_clamped(self):
        s = self.state
        self.arm()
        progress = s.recovery_state(self.token)
        progress.update(attempts=1, next_attempt_at=self.clock + max(s.RECOVERY_DELAYS))
        s.save_recovery(self.token, progress, 'retrying')
        with mock.patch.object(s, 'restore') as restore, contextlib.redirect_stderr(io.StringIO()) as journal:
            with self.assertRaises(s.RecoveryDeferred):
                self.cli('recover', advance=False)
            restore.assert_not_called()
        self.assertEqual(journal.getvalue(), '')
        self.assertEqual(s.recovery_state(self.token)['attempts'], 1)
        progress['next_attempt_at'] = 1e300
        s.save_recovery(self.token, progress, 'retrying')
        with contextlib.redirect_stderr(io.StringIO()) as journal:
            self.cli('recover', advance=False)
        self.assertIn('clock rollback detected', journal.getvalue())
        self.assertEqual(s.recovery_state(self.token)['attempts'], 2)
        self.assertFalse((s.STATE / 'pending.json').exists())


if __name__ == '__main__':
    unittest.main()
