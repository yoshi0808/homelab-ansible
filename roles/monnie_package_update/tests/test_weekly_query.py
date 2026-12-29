#!/usr/bin/python3
"""Gate acceptance and closed-gate boundaries, compatible with Python 3.8+."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from io import StringIO
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'filter_plugins'))
from weekly_query import gate, parse_start

sys.dont_write_bytecode = True
LOADER = SourceFileLoader('semaphore_query', str(
    Path(__file__).resolve().parents[2] / 'recovery_exec/files/homelab-semaphore-query'))
QUERY = module_from_spec(spec_from_loader('semaphore_query', LOADER))
LOADER.exec_module(QUERY)
PATCH = 'playbooks/proxmox_patch_weekly_full.yml'


class QueryTests(unittest.TestCase):
    def check_gate(self, rows, expected=True, running=None):
        with patch('weekly_query.time.time', return_value=datetime(2026, 12, 28, tzinfo=timezone.utc).timestamp()):
            self.assertEqual(gate([{'rc': 0, 'item': 'running', 'stdout_lines': running or []},
                                   {'rc': 0, 'item': 'recent-failed', 'stdout_lines': rows}]), expected)

    def test_old_proxmox_failure(self):
        self.check_gate(['1|patch|playbooks/proxmox_patch_weekly_full.yml|error|2026-12-26T00:00:00+00:00'])

    def test_nine_digits_z(self):
        self.check_gate(['1|patch|playbooks/proxmox_patch_weekly_full.yml|stopped|2026-12-26T00:00:00.123456789Z'])
        self.assertEqual(parse_start('2026-12-26T00:00:00.123456789Z').microsecond, 123456)

    def test_199_rows(self):
        self.check_gate(['{}|other|playbooks/other.yml|error|'.format(i) for i in range(199)])

    def test_unrelated_running(self):
        self.check_gate([], running=['1|other|playbooks/other.yml|running|'])

    def test_unrelated_empty_start(self):
        self.check_gate(['1|other|playbooks/other.yml|stopped|'])

    def test_bad_target_time(self):
        self.check_gate(['1|patch|playbooks/proxmox_patch_weekly_full.yml|error|'], False)

    def test_bad_row_even_if_unrelated(self):
        for row in ['x|other|playbooks/other.yml|error|', '1|other|playbooks/other.yml|error']:
            self.check_gate([row], False)

    def test_200_rows(self):
        self.check_gate(['{}|other|playbooks/other.yml|error|'.format(i) for i in range(200)], False)

    def test_recent_proxmox(self):
        self.check_gate(['1|patch|playbooks/proxmox_patch_weekly_full.yml|error|2026-12-27T22:00:00.123456789Z'], False)

    def saturday_gate(self, *tasks):
        """Feed API tasks through the deployed query script at Saturday 09:00 JST."""
        own = {'id': 99, 'status': 'running', 'tpl_playbook': 'playbooks/monitoring_weekly_update.yml',
               'tpl_alias': 'weekly', 'start': '2027-01-02T00:00:00.5Z'}
        rows = [own] + [{'id': i, 'tpl_alias': 'patch', 'tpl_playbook': PATCH, **task} for i, task in enumerate(tasks, 1)]
        results = []
        with patch.object(QUERY, 'api_get', return_value=rows):
            for item, command in [('running', QUERY.cmd_running), ('recent-failed', QUERY.cmd_recent_failed)]:
                output = StringIO()
                with redirect_stdout(output):
                    command('', '', 1, 200)
                results.append({'rc': 0, 'item': item, 'stdout_lines': output.getvalue().splitlines()})
        with patch('weekly_query.time.time', return_value=datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp()):
            return gate(results)

    def test_saturday_schedule_after_proxmox_patch(self):
        start = '2027-01-01T21:00:01.07Z'
        self.assertTrue(self.saturday_gate({'status': 'success', 'start': start}))
        self.assertTrue(self.saturday_gate({'status': 'error', 'start': '2026-12-25T21:00:01.07Z'}))
        for status in ['running', 'waiting', 'starting', 'stopping', 'waiting_confirmation', 'error', 'stopped']:
            with self.subTest(status=status):
                self.assertFalse(self.saturday_gate({'status': status, 'start': start}))
        self.assertFalse(self.saturday_gate({'status': 'waiting', 'start': None}))
        self.assertFalse(self.saturday_gate(
            {'status': 'waiting', 'start': None, 'tpl_playbook': 'playbooks/ubuntu_vm_full_upgrade.yml'}))


if __name__ == '__main__':
    unittest.main()
