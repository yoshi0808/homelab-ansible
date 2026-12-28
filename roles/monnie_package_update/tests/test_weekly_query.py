#!/usr/bin/python3
"""Gate acceptance and closed-gate boundaries, compatible with Python 3.8+."""
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'filter_plugins'))
from weekly_query import gate, parse_start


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


if __name__ == '__main__':
    unittest.main()
