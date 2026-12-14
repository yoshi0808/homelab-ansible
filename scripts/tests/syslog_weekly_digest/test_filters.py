"""Behavioral tests for normalization, budgets, masking, reports and retention."""
from datetime import timedelta
import json
import random
import re
import unittest

import _path_setup  # noqa: F401
from fixtures import BUDGET, ERROR_QUERY_LIMIT, MAX_LINE_LENGTH, RETENTION, cef, data, entry, first_run_sample, sample89
from syslog_weekly_digest import (
    syslog_weekly_digest_expired as expired,
    syslog_weekly_digest_normalize as normalize,
    syslog_weekly_digest_patterns as patterns,
    syslog_weekly_digest_redact_ipv4 as mask,
    syslog_weekly_digest_render_message as render,
    syslog_weekly_digest_render_result as render_result,
    syslog_weekly_digest_report as report,
    _date,
)


def message(value, budget=BUDGET, **kwargs):
    return render(value, report(value, '/scratch/syslog-weekly-digest', RETENTION), budget, **kwargs)


class NormalizationTests(unittest.TestCase):
    def assert_group(self, lines, program):
        groups = patterns(data([entry(line) for line in lines]))
        self.assertEqual(len(groups), 1, groups)
        self.assertEqual(groups[0]['program'], program)
        self.assertEqual(groups[0]['count'], len(lines))

    def test_requirement_cef_excerpt_groups_event_time_and_ids(self):
        self.assert_group([cef(1), cef(2), cef(23)], 'UniFi Protect/smartAudioDetect')

    def test_non_cef_iso_prefix_removed_before_program_extraction(self):
        self.assert_group([
            '2026-12-01T14:20:30+09:00 usg: link down',
            '2026-12-02T15:21:31Z usg: link down',
            '2026-12-03T16:22:32.123+0900 usg: link down',
            'usg: link down',
        ], 'usg')

    def test_syslog_prefix_with_optional_host_removed_before_program_extraction(self):
        self.assert_group([
            'Dec  1 14:20:30 router usg: link down',
            'Jan 12 15:21:31 [router] usg: link down',
            'Feb 12 16:22:32 usg: link down',
            'usg: link down',
        ], 'usg')

    def test_kernel_fractional_timestamp_is_one_placeholder(self):
        self.assert_group(['kernel: [ 12345.678] device unavailable',
                           'kernel: [98765.4321] device unavailable',
                           'kernel: [ 1.234567] device unavailable'], 'kernel')
        self.assertEqual(normalize('kernel: [ 12345.678] device unavailable')[1],
                         '<kernel-time> device unavailable')

    def test_livepatch_pid_groups_per_host(self):
        line = 'canonical-livepatch.canonical-livepatchd[{}] daemon shutting down'
        self.assert_group([line.format(1074), line.format(2156)], 'canonical-livepatch.canonical-livepatchd')
        value = data([entry(line.format(1074), h) for h in ('ansy', 'monnie')])
        self.assertEqual(len(patterns(value)), 2)

    def test_urls_normalized_before_other_variable_parts_and_grouped(self):
        lines = ['livepatch: failed https://updates.example.invalid/a?time=2026-12-01T01:02:03Z',
                 'livepatch: failed http://mirror.example.invalid:8080/b?id=123456',
                 'livepatch: failed "https://updates.example.invalid/c"']
        self.assert_group(lines[:2], 'livepatch')
        for line in lines[:2]:
            self.assertEqual(normalize(line), ('livepatch', 'failed <url>'))
        self.assertEqual(normalize(lines[2]), ('livepatch', 'failed "<url>"'))
        self.assertEqual(normalize('agent: https://a.invalid http://b.invalid'),
                         ('agent', '<url> <url>'))

    def test_journal_program_from_unit_and_whole_line_as_body(self):
        unit = 'snap.canonical-livepatch.canonical-livepatchd.service'
        self.assertEqual(normalize('daemon shutting down', unit, True),
                         ('canonical-livepatch.canonical-livepatchd', 'daemon shutting down'))
        for line, expected in [('agent: failed', 'agent: failed'),
                               ('CEF:0|v|p|1|2|name|7|failure', 'CEF:<port>|v|p|1|2|name|7|failure'),
                               ('2026-12-01T01:02:03Z agent: failed', '<time> agent: failed')]:
            with self.subTest(line=line):
                self.assertEqual(normalize(line, 'worker.service', True), ('worker', expected))
        self.assertEqual(normalize('failed', 'worker.timer', True), ('worker.timer', 'failed'))
        self.assertEqual(normalize('failed', 'my.snap.worker.service', True), ('my.snap.worker', 'failed'))
        self.assertEqual(normalize('failed', 'snap.worker.service.extra', True), ('worker.service.extra', 'failed'))

    def test_journal_without_unit_uses_kernel_and_preserves_tag_in_body(self):
        self.assertEqual(normalize('shpchp: controller unavailable', journal=True),
                         ('kernel', 'shpchp: controller unavailable'))
        groups = patterns(data([dict(entry('shpchp: failed'), journal=True)]))
        self.assertEqual(groups[0]['program'], 'kernel')
        self.assertEqual(groups[0]['message'], 'shpchp: failed')

    def test_colonless_kernel_tag_and_legacy_entries(self):
        self.assert_group(['kernel shpchp controller unavailable',
                           'kernel: shpchp controller unavailable'], 'kernel')
        self.assertEqual(normalize('kernel shpchp controller unavailable'),
                         ('kernel', 'shpchp controller unavailable'))
        self.assertEqual(normalize('kernels shpchp controller unavailable')[0], '-')
        value = data([dict(entry('agent[123] failed'), unit='wrong.service'),
                      dict(entry('agent[456] failed'), unit='wrong.service', journal=False)])
        self.assertEqual(patterns(value), [dict(host='quory', program='agent', message='failed', count=2)])

    def test_sshd_bind_ipv4_ipv6_mask_and_port_group(self):
        ip = '.'.join(['198', '51', '100', '7'])
        ipv6 = ':'.join(['2001', 'db8', '', '1234'])
        self.assert_group([
            f'sshd-session[171304] error: bind [{ip}]:61655: Address already in use',
            'sshd-session[171305] error: bind [[ip-redacted]]:61656: Address already in use',
            f'sshd-session[8] error: bind [{ipv6}]:22: Address already in use',
        ], 'sshd-session')

    def test_ports_uuid_hex_pid_time_whitespace_and_long_numbers(self):
        self.assert_group([
            'agent[4] pid=193 port 61655 at 2026-12-01T01:02:03Z id=550e8400-e29b-41d4-a716-446655440000 hex=0xfeed count=123456 VM 2000',
            'agent[6] pid=195  port 61656 at 2026-12-02T03:04:05+09:00 id=660e8400-e29b-41d4-a716-446655440000 hex=0xbeef count=234567 VM 2000',
        ], 'agent')
        self.assertIn('VM 2000', normalize('agent: VM 2000')[1])
        self.assertEqual(normalize('agent: sequence 123456789')[1], 'sequence <n>')
        self.assertNotEqual(normalize('agent: VM 2000'), normalize('agent: VM 2001'))

    def test_requirement_remaining_program_types(self):
        self.assertEqual(normalize('daemon shutting down'), ('-', 'daemon shutting down'))
        self.assertEqual(normalize('systemd[1] Failed to start worktree-sync.service')[0], 'systemd')
        self.assertEqual(normalize("pvescheduler[3714602] VM 2000 qga command failed")[0], 'pvescheduler')
        self.assert_group(['sshd-session[171304] error: cannot listen to port: 61655',
                           'sshd-session[4] error: cannot listen to port: 62000'], 'sshd-session')

    def test_same_host_program_message_groups_across_jobs(self):
        self.assertEqual(len(patterns(data([entry('agent: failed', job=j) for j in ('a', 'b')]))), 1)

    def test_stable_descending_order_and_ties(self):
        value = data([entry('z: failure', 'b'), entry('z: failure', 'a'), entry('a: failure', 'a'), entry('z: failure', 'b')])
        self.assertEqual([(p['count'], p['host'], p['program']) for p in patterns(value)], [(2, 'b', 'z'), (1, 'a', 'a'), (1, 'a', 'z')])
        before = message(value)
        value['error_entries']['entries'].reverse()
        self.assertEqual(message(value), before)


class RenderingTests(unittest.TestCase):
    def assert_conservation(self, value, budget=BUDGET):
        msg = message(value, budget)
        self.assertIsInstance(msg, str)
        self.assertLessEqual(len(msg), budget)
        body = msg.split('--- error パターン(件数の多い順) ---\n')[1].split('--- job×host×level')[0]
        counts = [int(n) for n in re.findall(r'^ +(\d+)  ', body, re.M)]
        rest = re.search(r'残り (\d+) パターン\((\d+) 件\)', body)
        self.assertEqual(sum(counts) + (int(rest[2]) if rest else 0), len(value['error_entries']['entries']))
        self.assertEqual(len(counts) + (int(rest[1]) if rest else 0), len(patterns(value)))
        # Only displayed pattern rows belong inside the code block.
        if counts:
            self.assertEqual(body.count('```'), 2)
            before, fenced, after = body.split('```')
            self.assertFalse(re.search(r'^ +\d+  ', before + after, re.M))
            self.assertEqual(len(re.findall(r'^ +\d+  ', fenced, re.M)), len(counts))
            self.assertNotIn('残り ', fenced)
        else:
            self.assertNotIn('```', body)
        return msg

    def test_89_rows_14_patterns_no_full_error_lines_and_compact_table(self):
        value = sample89()
        self.assertEqual(len(value['error_entries']['entries']), 89)
        self.assertEqual(sum(p['count'] for p in patterns(value)), 89)
        self.assertEqual(len(patterns(value)), 14)
        msg = self.assert_conservation(value)
        self.assertIn('総数 89 行(Loki集計) / パターン 14', msg)
        self.assertIn('pve-nodes/pve2: error 11 / info 114355 / warning 4', msg)
        self.assertIn('(no level) 28340', msg)
        self.assertNotIn('[ubuntu-nodes/', msg)
        self.assertNotIn('eventId=0000', msg)
        self.assertNotIn('levelラベルを持たない系統', msg)

    def test_500_patterns_long_hosts_and_500_table_rows(self):
        value = data([entry('agent: unique message ' + chr(0x4e00+i), 'host-'+'x'*500+str(i)) for i in range(500)])
        value['series']['rows'] = [dict(job='job', host='host-'+'x'*500+str(i), level='info', count=i) for i in range(500)]
        msg = self.assert_conservation(value)
        self.assertIn('残り ', msg)
        self.assertIn('[TRUNCATED] job/host表', msg)
        for line in msg.splitlines():
            if re.match(r'^ +\d+  ', line):
                self.assertLessEqual(len(line), MAX_LINE_LENGTH)
                self.assertIn('  agent  ', line)
                self.assertIn('unique message', line)

    def test_budget_boundary_sweep_never_loses_omission_counts(self):
        value = sample89()
        for budget in range(850, BUDGET, 53):
            with self.subTest(budget=budget):
                self.assert_conservation(value, budget)

    def test_fuzz_budgets_and_conservation(self):
        rng = random.Random(19)
        for _ in range(80):
            value = data([entry('agent: event '+chr(0x4e00+rng.randrange(80)), 'h'*rng.randrange(1, 600)) for _ in range(rng.randrange(1, 501))])
            self.assert_conservation(value)
            self.assertEqual(sum(p['count'] for p in patterns(value)), len(value['error_entries']['entries']))

    def test_zero_week_still_has_summary_and_report_path(self):
        msg = message(data())
        self.assertIn('総数 0 行', msg)
        self.assertIn('0件', msg)
        self.assertIn('/scratch/syslog-weekly-digest/20261207_090011+0900.txt', msg)
        self.assertNotIn('```', msg)

    def test_code_fences_budgeted_at_boundary_and_omission_outside(self):
        value = data([entry('agent: '+chr(0x4e00+i)+'x'*90) for i in range(4)])
        full = message(value)
        self.assertEqual(full.count('\n```\n'), 2)
        for budget in range(len(full) - 40, len(full) + 2):
            with self.subTest(budget=budget):
                self.assert_conservation(value, budget)
        partial = self.assert_conservation(value, len(full) - 1)
        self.assertIn('残り ', partial.split('```')[-1])
        omitted = self.assert_conservation(value, 400)
        self.assertIn('残り 4 パターン(4 件)', omitted)
        self.assertNotIn('```', omitted)

    def test_first_run_sample_url_journal_kernel_and_raw_file_lines(self):
        value = first_run_sample()
        msg = self.assert_conservation(value)
        self.assertIn(' 2  ansy  canonical-livepatch.canonical-livepatchd  failed to refresh <url>', msg)
        self.assertIn('monnie  canonical-livepatch.canonical-livepatchd  daemon shutting down', msg)
        self.assertIn('ansy  kernel  shpchp controller unavailable', msg)
        self.assertIn('monnie  kernel  shpchp: controller unavailable', msg)
        self.assertNotIn('https://', msg)
        self.assertNotIn('http://', msg)
        artifact = report(value, '/scratch', RETENTION)
        document = json.loads(artifact['json'])
        for item in value['error_entries']['entries']:
            self.assertIn(item['line'], artifact['text'])
            self.assertTrue(any(item['line'] in line for line in document['lines']))
        self.assertEqual(document['patterns'], patterns(value))
        self.assertEqual(document['text'], artifact['text'])
        self.assertNotIn('```', artifact['text'])

    def test_table_all_rows_reserved_before_patterns_but_displayed_after(self):
        value = data([entry('agent: '+chr(0x4e00+i)+'x'*200) for i in range(100)])
        value['series']['rows'] = [dict(job='job', host='host-'+str(i), level='info', count=i) for i in range(10)]
        msg = self.assert_conservation(value)
        for i in range(10):
            self.assertIn(f'job/host-{i}: info {i}', msg)
        self.assertNotIn('[TRUNCATED] job/host表', msg)
        self.assertIn('残り ', msg)
        self.assertLess(msg.index('--- error パターン'), msg.index('--- job×host×level'))

    def test_oversized_table_gets_budget_first_and_exact_omission_note(self):
        value = data([entry('agent: failure') for _ in range(2)])
        value['series']['rows'] = [dict(job='job', host=f'{i:03}-'+'h'*300, level='info', count=i) for i in range(100)]
        msg = self.assert_conservation(value)
        table = msg.split('--- job×host×level 件数 ---\n')[1]
        shown = len(re.findall(r'^job/', table, re.M))
        self.assertGreater(shown, 0)
        self.assertIn(f'job/host表は100行中{shown}行を表示', table)
        # The remaining capacity cannot fit one more table row plus its note.
        self.assertLess(BUDGET - len(msg), len('job/000-'+'h'*300+': info 0'))

    def test_counts_right_aligned_to_maximum_count_width(self):
        msg = message(sample89())
        rows = re.findall(r'^( +)(\d+)  ', msg, re.M)
        self.assertEqual(len(rows), 14)
        self.assertTrue(all(len(padding) + len(count) == 3 for padding, count in rows))
        self.assertIn('\n 38  uckg2', msg)
        self.assertIn('\n  8  quory', msg)

    def test_minimal_body_when_fixed_header_exceeds_budget(self):
        value = sample89()
        artifact = report(value, '/scratch/'+'x'*20000, RETENTION)
        result = render_result(value, artifact, BUDGET)
        self.assertTrue(result['error'])
        self.assertLessEqual(len(result['text']), BUDGET)
        for expected in ('対象期間:', '2026-11-30', 'error: 総数 89', '全文: localhost:/scratch/', '本文を組めなかった'):
            self.assertIn(expected, result['text'])
        self.assertTrue(result['text'].splitlines()[2].endswith('...'))

    def test_minimal_body_for_tiny_budget_and_bad_input_is_never_an_exception(self):
        value = data()
        artifact = report(value, '/scratch', RETENTION)
        for budget in (1, 100, 200, 'bad-budget'):
            result = render_result(value, artifact, budget)
            self.assertIn('本文を組めなかった', result['text'])
            self.assertTrue(result['error'])
        result = render_result({'window': None}, {}, BUDGET)
        self.assertIn('本文を組めなかった', result['text'])
        self.assertLessEqual(len(result['text']), BUDGET)

    def test_collector_line_length_controls_both_patterns_and_file_lines(self):
        value = data([entry('agent: '+'x'*500, host='h'*80)])
        value['max_line_length'] = 120
        artifact = report(value, '/scratch', RETENTION)
        line = json.loads(artifact['json'])['lines'][0]
        self.assertEqual(len(line), value['max_line_length'])
        pattern = next(line for line in message(value).splitlines() if re.match(r'^ +\d+  ', line))
        self.assertEqual(len(pattern), value['max_line_length'])
        self.assertTrue(line.endswith('...'))
        self.assertTrue(pattern.endswith('...'))

    def test_structured_json_all_fields_masked_and_counted(self):
        ip = '.'.join(['198', '51', '100', '7'])
        value = data([entry(ip+': body '+ip, host=ip, job=ip)])
        value['window']['since'] = 'since '+ip
        value['series']['rows'] = [dict(job=ip, host=ip, level=ip, count=5)]
        value['ok'] = False
        value['series'].update(ok=False, error='query error '+ip)
        document = json.loads(report(value, '/scratch', RETENTION)['json'])
        self.assertNotIn(ip, json.dumps(document))
        self.assertIn('[ip-redacted]', document['window']['since'])
        self.assertEqual(document['patterns'][0]['host'], '[ip-redacted]')
        self.assertEqual(document['patterns'][0]['program'], '[ip-redacted]')
        self.assertEqual(document['series']['rows'][0]['job'], '[ip-redacted]')
        self.assertIn('[ip-redacted]', document['errors']['series'])
        self.assertEqual(document['error_total'], 1)
        self.assertEqual(document['fetched'], sum(p['count'] for p in document['patterns']))
        self.assertEqual(len(document['lines']), document['fetched'])
        self.assertEqual(document['query_limit'], value['error_entries']['query_limit'])
        self.assertIs(document['hit_query_limit'], False)

    def test_actual_query_limit_and_missing_count_in_slack_and_file(self):
        value = data([entry('agent: failure') for _ in range(ERROR_QUERY_LIMIT)])
        value['error_total']['count'] = ERROR_QUERY_LIMIT + 89
        value['error_entries']['hit_query_limit'] = True
        for text in (message(value), report(value, '/scratch', RETENTION)['text']):
            self.assertIn(f'新しい側から{ERROR_QUERY_LIMIT}件', text)
            self.assertNotIn('古い側から', text)
            self.assertIn('残り89件は未取得', text)
            self.assertIn(f'その{ERROR_QUERY_LIMIT}件だけが対象', text)
        value['error_entries']['query_limit'] = 123
        self.assertIn('取得上限123件', message(value))

    def test_failures_mask_reasons_keep_partial_data_and_bound_budget(self):
        ip = '.'.join(['198', '51', '100', '7'])
        for section in ('series', 'error_total', 'error_entries'):
            value = sample89()
            value['ok'] = False
            value[section]['ok'] = False
            value[section]['error'] = ('bad '+ip+' ')*200
            msg = message(value)
            text = report(value, '/scratch', RETENTION)['text']
            for out in (msg, text):
                self.assertIn('[取得失敗] '+section, out)
                self.assertNotIn(ip, out)
            self.assertLessEqual(len(msg), BUDGET)
            self.assertIn('daemon shutting down', text)

    def test_all_query_failures_long_reasons_stay_under_budget(self):
        value = data()
        value['ok'] = False
        for section in ('series', 'error_total', 'error_entries'):
            value[section].update(ok=False, error='x'*5000)
        self.assertLessEqual(len(message(value, storage_error='y'*5000)), BUDGET)

    def test_storage_failure_is_visible_masked_and_budgeted(self):
        ip = '.'.join(['198', '51', '100', '7'])
        msg = message(sample89(), storage_error='permission denied '+ip)
        self.assertIn('全文: [保存失敗] permission denied [ip-redacted]', msg)
        self.assertNotIn(ip, msg)

    def test_ipv4_mask_all_fields_after_formatting_and_before_final_length_cap(self):
        ip = '.'.join(['1', '2', '3', '4'])
        value = data([entry('agent: destination '+ip+' '+'x'*300, ip, ip)])
        value['series']['rows'] = [dict(job=ip, host=ip, level='info', count=1)]
        artifact = report(value, '/scratch', RETENTION)
        for out in (message(value), artifact['text'], artifact['json']):
            self.assertNotIn(ip, out)
            self.assertIn('[ip-redacted]', out)
        error_lines = [line for line in artifact['text'].splitlines() if re.match(r'^2026-', line)]
        self.assertEqual(len(error_lines), 1)
        self.assertLessEqual(len(error_lines[0]), MAX_LINE_LENGTH)
        self.assertIsNone(mask(None))
        self.assertEqual(mask('v1.2'), 'v1.2')
        self.assertEqual(mask(ip), '[ip-redacted]')  # version-like tuples intentionally overmask

    def test_report_json_exact_text_jst_filename_and_chronology(self):
        value = data([entry('agent: late', ts='2026-12-01T22:00:00+09:00'), entry('agent: early', ts='2026-12-01T20:00:00+09:00')])
        value['window']['until'] = '2026-12-07T00:00:11Z'
        artifact = report(value, '/scratch', RETENTION)
        self.assertEqual(artifact['txt_path'], '/scratch/20261207_090011+0900.txt')
        document = json.loads(artifact['json'])
        self.assertEqual(document['text'], artifact['text'])
        self.assertEqual(document['window'], value['window'])
        self.assertEqual(document['lines'], sorted(document['lines']))
        self.assertLess(artifact['text'].index('agent: early'), artifact['text'].index('agent: late'))
        self.assertIn('localhost:'+artifact['txt_path'], render(value, artifact, BUDGET))
        self.assertIn('取得上限: 未到達', artifact['text'])

    def test_series_collector_limit_annotation_uses_output_value(self):
        value = data()
        value['series'].update(truncated=True, limit=123, total_count=130)
        for text in (message(value), report(value, '/scratch', RETENTION)['text']):
            self.assertIn('collectorの上限123件', text)
            self.assertIn('全130系列', text)


class RetentionTests(unittest.TestCase):
    def test_strict_filename_time_boundary_not_mtime_regular_files_only(self):
        until = data()['window']['until']
        cutoff = _date(until) - timedelta(days=RETENTION)
        files = []
        expected = []
        for seconds in (-1, 0, 1):
            for ext in ('txt', 'json'):
                path = '/scratch/'+(cutoff+timedelta(seconds=seconds)).strftime('%Y%m%d_%H%M%S%z')+'.'+ext
                files.append(dict(path=path, isreg=True, mtime=0))
                if seconds < 0:
                    expected.append(path)
        for name in ('notes.txt', '20260230_090011+0900.txt', '20260101_090011+0000.txt', 'x20260101_090011+0900.txt', '20260101_090011+0900.json.bak'):
            files.append(dict(path='/scratch/'+name, isreg=True))
        files += [dict(path='/scratch/20260101_090011+0900.txt', isreg=False),
                  dict(path='/scratch/20260101_090012+0900.txt', isreg=True, islnk=True)]
        self.assertEqual(expired(files, until, RETENTION), sorted(expected))

    def test_naive_window_marks_report_unwritable_and_still_renders_notice(self):
        value = data()
        value['window']['until'] = '2026-12-07T09:00:11'
        artifact = report(value, '/scratch', RETENTION)
        self.assertIn('本文を組めなかった', artifact['error'])
        msg = render(value, artifact, BUDGET, artifact['error'])
        self.assertIn('[保存失敗]', msg)
        self.assertIn('本文を組めなかった', msg)


if __name__ == '__main__':
    unittest.main()
