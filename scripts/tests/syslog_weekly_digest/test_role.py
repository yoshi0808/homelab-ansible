"""Local-only task execution and real-playbook smoke against a loopback Loki.

All report/capture paths are scratch paths. Slack is suppressed both by the AI
session guard and skip_notifications; no SSH or real inventory is used.
"""
from datetime import timedelta
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

import yaml
import _path_setup  # noqa: F401
from fixtures import BUDGET, DEFAULTS, RETENTION, ROOT, data, entry, first_run_sample, sample89
from syslog_weekly_digest import _date, syslog_weekly_digest_report
import test_collector as loki


class _LocalHarness(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix='syslog-digest-test-')
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        (self.root / 'playbooks').mkdir()
        (self.root / 'roles').symlink_to(ROOT / 'roles', target_is_directory=True)
        self.reports = self.root / 'reports'
        self.directory = self.reports / 'syslog-weekly-digest'
        self.inventory = self.root / 'inventory.yml'
        self.inventory.write_text(yaml.safe_dump({'all': {'children': {'monitoring_servers': {'hosts': {
            'digest-decoy': {'ansible_connection': 'local', 'ansible_python_interpreter': '/usr/bin/python3'}
        }}}}}))

    def run_play(self, value=None, check=False, real=False, extra_vars=None):
        if real:
            playbook = ROOT / 'playbooks/syslog_weekly_digest.yml'
        else:
            # Supply deterministic collector facts, then execute the actual task
            # definitions after collector invocation / empty-output guard / parse.
            tasks = yaml.safe_load((ROOT / 'roles/syslog_weekly_digest/tasks/main.yml').read_text())[3:]
            play = dict(name='Local digest fixture', hosts='monitoring_servers', gather_facts=False, become=False,
                        vars_files=[str(ROOT / 'roles/syslog_weekly_digest/defaults/main.yml')],
                        vars={'syslog_weekly_digest_data': value}, tasks=tasks,
                        post_tasks=[{'name': 'Verify native types at consumers', 'ansible.builtin.assert': {'that': [
                            'syslog_weekly_digest_storage_error is string',
                            'syslog_weekly_digest_expired is sequence',
                            'syslog_weekly_digest_message is string',
                            'syslog_weekly_digest_report.text is string',
                            'syslog_weekly_digest_message | length <= syslog_weekly_digest_error_char_budget',
                        ]}}])
            playbook = self.root / 'playbooks/fixture.yml'
            playbook.write_text(yaml.safe_dump([play], allow_unicode=True))
        variables = {
            'reports_base_dir': str(self.reports), 'skip_notifications': True,
            'capture_collector_marker': str(self.root / 'no-capture-installed'),
            'capture_spool_dir': str(self.root / 'capture'),
        }
        variables.update(extra_vars or {})
        args = ['ansible-playbook', str(playbook), '-i', str(self.inventory), '-e', json.dumps(variables)]
        if check:
            args.insert(0, str(ROOT / 'scripts/safe-ansible-check.sh'))
            args.pop(1)  # wrapper invokes ansible-playbook itself
            args.append('--check')
        env = dict(os.environ, CLAUDECODE='1', ANSIBLE_NOCOLOR='1',
                   ANSIBLE_FILTER_PLUGINS=str(ROOT / 'roles/syslog_weekly_digest/filter_plugins'),
                   ANSIBLE_ROLES_PATH=str(ROOT / 'roles'), ANSIBLE_LOCAL_TEMP=str(self.root / 'ansible-local'),
                   ANSIBLE_REMOTE_TEMP=str(self.root / 'ansible-remote'))
        result = subprocess.run(args, cwd=ROOT, env=env, text=True, capture_output=True, timeout=60)
        (self.root / 'last-run.log').write_text(result.stdout + result.stderr)
        return result

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('[suppressed]', result.stdout)
        self.assertIn('Verify native types at consumers', result.stdout)

    def seed_retention(self, value):
        self.directory.mkdir(parents=True)
        cutoff = _date(value['window']['until']) - timedelta(days=RETENTION)
        remove, keep = [], []
        for offset in (-1, 0, 1):
            for ext in ('txt', 'json'):
                path = self.directory / ((cutoff+timedelta(seconds=offset)).strftime('%Y%m%d_%H%M%S%z')+'.'+ext)
                path.write_text('sentinel')
                (remove if offset < 0 else keep).append(path)
        odd = self.directory / '20260101_090011+0900.txt.bak'
        odd.write_text('keep')
        directory = self.directory / '20260101_090011+0900.json'
        directory.mkdir()
        child = directory / '20260101_090011+0900.txt'
        child.write_text('keep nested')
        link = self.directory / '20260101_090012+0900.txt'
        link.symlink_to(odd)
        keep += [odd, directory, child, link]
        return remove, keep


class LocalRoleTests(_LocalHarness):
    def test_first_run_formats_reach_slack_and_saved_reports(self):
        value = first_run_sample()
        result = self.run_play(value)
        self.assert_success(result)
        self.assertIn(' 2  ansy  canonical-livepatch.canonical-livepatchd  failed to refresh <url>', result.stdout)
        self.assertIn('monnie  canonical-livepatch.canonical-livepatchd  daemon shutting down', result.stdout)
        self.assertIn('ansy  kernel  shpchp controller unavailable', result.stdout)
        self.assertIn('monnie  kernel  shpchp: controller unavailable', result.stdout)
        self.assertIn('```', result.stdout)
        artifact = syslog_weekly_digest_report(value, str(self.directory), RETENTION)
        text = Path(artifact['txt_path']).read_text()
        document = json.loads(Path(artifact['json_path']).read_text())
        self.assertEqual(document['text'], text)
        for item in value['error_entries']['entries']:
            self.assertIn(item['line'], text)
        self.assertEqual(len(document['patterns']), 4)
        self.assertEqual(sum(p['count'] for p in document['patterns']), 5)

    def test_write_modes_json_path_chronology_and_exact_retention_boundary(self):
        value = sample89()
        remove, keep = self.seed_retention(value)
        result = self.run_play(value)
        self.assert_success(result)
        artifact = syslog_weekly_digest_report(value, str(self.directory), RETENTION)
        txt, js = Path(artifact['txt_path']), Path(artifact['json_path'])
        self.assertEqual(txt.read_text(), artifact['text'])
        document = json.loads(js.read_text())
        self.assertEqual(document['text'], txt.read_text())
        self.assertEqual(document['window'], value['window'])
        self.assertEqual(document['error_total'], 89)
        self.assertEqual(document['fetched'], 89)
        self.assertEqual(len(document['patterns']), 14)
        self.assertEqual(len(document['lines']), 89)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o755)
        self.assertEqual(txt.stat().st_mode & 0o777, 0o644)
        self.assertEqual(js.stat().st_mode & 0o777, 0o644)
        self.assertIn(str(txt), result.stdout)
        self.assertTrue(all(not p.exists() for p in remove))
        self.assertTrue(all(p.exists() for p in keep))

    def test_check_does_not_write_delete_or_modify_existing_reports(self):
        value = sample89()
        remove, keep = self.seed_retention(value)
        paths = remove + keep + [self.directory]
        before = {p: (p.lstat(), p.read_bytes() if p.is_file() else None) for p in paths}
        result = self.run_play(value, check=True)
        self.assert_success(result)
        after = {p: (p.lstat(), p.read_bytes() if p.is_file() else None) for p in paths}
        # Access time can change due to our own reads; mode/mtime/size and bytes
        # must not. Directory mtime also detects create-then-remove behavior.
        self.assertEqual({p: (v[0].st_mode, v[0].st_mtime_ns, v[0].st_size, v[1]) for p,v in before.items()},
                         {p: (v[0].st_mode, v[0].st_mtime_ns, v[0].st_size, v[1]) for p,v in after.items()})
        self.assertEqual(len(list(self.directory.glob('20261207*'))), 0)
        self.assertIn('Would delete: 2 files', result.stdout)
        self.assertIn('Would write:', result.stdout)

    def test_check_first_run_does_not_create_report_directory(self):
        result = self.run_play(data(), check=True)
        self.assert_success(result)
        self.assertFalse(self.reports.exists())
        self.assertIn('Would delete: 0 files', result.stdout)

    def test_directory_creation_failure_still_notifies_then_fails(self):
        value = sample89()
        artifact = syslog_weekly_digest_report(value, str(self.directory), RETENTION)
        # A file blocks report directory creation deterministically.
        self.reports.mkdir()
        self.directory.write_text('blocked')
        result = self.run_play(value)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('全文: [保存失敗]', result.stdout)
        self.assertIn('[suppressed]', result.stdout)
        self.assertLess(result.stdout.index('[suppressed]'), result.stdout.index('Fail after notification if controller report storage failed'))
        self.assertEqual(self.directory.read_text(), 'blocked')
        self.assertFalse(Path(artifact['txt_path']).exists())

    def test_directory_at_exact_file_destination_is_rejected_and_preserved(self):
        value = sample89()
        artifact = syslog_weekly_digest_report(value, str(self.directory), RETENTION)
        destination = Path(artifact['json_path'])
        destination.mkdir(parents=True)
        result = self.run_play(value)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('全文: [保存失敗]', result.stdout)
        self.assertIn('[suppressed]', result.stdout)
        self.assertTrue(destination.is_dir())
        self.assertEqual(list(destination.iterdir()), [])
        self.assertFalse(Path(artifact['txt_path']).exists())

    def test_query_failure_saves_partial_report_notifies_then_fails(self):
        value = data([entry('agent: partial observation')])
        value['ok'] = False
        value['series'].update(ok=False, error='synthetic query failure')
        result = self.run_play(value)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('[取得失敗]', result.stdout)
        self.assertIn('[suppressed]', result.stdout)
        artifact = syslog_weekly_digest_report(value, str(self.directory), RETENTION)
        self.assertIn('agent: partial observation', Path(artifact['txt_path']).read_text())
        self.assertIn('[取得失敗]', Path(artifact['txt_path']).read_text())

    def test_inspection_failure_prevents_all_writes_and_deletions(self):
        value = sample89()
        remove, keep = self.seed_retention(value)
        paths = remove + keep + [self.directory]
        before = {p: (p.lstat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in paths}
        # Model an incomplete find response through Ansible extra-var precedence;
        # the real read-only tasks and production rescue/gate still execute.
        result = self.run_play(value, extra_vars={'syslog_weekly_digest_existing': {
            'files': [dict(path=str(remove[0]), isreg=True)],
            'skipped_paths': {str(self.directory): 'synthetic inspection failure'},
        }})
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('全文: [保存失敗]', result.stdout)
        self.assertIn('could not be fully inspected', result.stdout)
        self.assertIn('[suppressed]', result.stdout)
        after = {p: (p.lstat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in paths}
        self.assertEqual(before, after)
        self.assertEqual(len(list(self.directory.glob('20261207*'))), 0)

    def test_rendering_failure_notifies_with_minimal_body_then_fails(self):
        value = sample89()
        result = self.run_play(value, extra_vars={'syslog_weekly_digest_error_char_budget': 200})
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        for expected in ('[suppressed]', '対象期間:', 'error: 総数 89', '全文:', '本文を組めなかった'):
            self.assertIn(expected, result.stdout)
        self.assertLess(result.stdout.index('[suppressed]'), result.stdout.index('Fail after notification if the digest body could not be rendered'))
        artifact = syslog_weekly_digest_report(value, str(self.directory), RETENTION)
        self.assertEqual(Path(artifact['txt_path']).read_text(), artifact['text'])

    def test_unrenderable_report_never_writes_but_notifies_then_fails(self):
        value = sample89()
        value['window']['until'] = '2026-12-07T09:00:11'  # missing timezone
        result = self.run_play(value)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        for expected in ('[suppressed]', '[保存失敗]', '本文を組めなかった'):
            self.assertIn(expected, result.stdout)
        self.assertFalse(self.reports.exists())


class RealPlaybookTests(_LocalHarness):
    def test_real_playbook_and_collector_under_check_against_loopback_loki(self):
        if loki._port_in_use():
            self.skipTest('loopback port 3100 already occupied; never contact the occupant')
        loki.SCENARIO = {
            'series_response': loki._series_response(),
            'error_total_response': loki._error_total_response(2),
            'query_range_response': loki._query_range_response([
                (loki._recent_ts_ns(), 'demo', 'digest-decoy', 'agent[100] synthetic failure'),
                (loki._recent_ts_ns(3500), 'demo', 'digest-decoy', 'agent[101] synthetic failure'),
            ]),
        }
        server = http.server.HTTPServer((loki.HOST, loki.PORT), loki._ScenarioHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = self.run_play(check=True, real=True)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('総数 2 行(Loki集計) / パターン 1', result.stdout)
        self.assertIn('[suppressed]', result.stdout)
        self.assertNotIn('agent[100]', result.stdout)  # collector/raw facts stay no_log
        self.assertFalse(self.reports.exists())


if __name__ == '__main__':
    unittest.main()
