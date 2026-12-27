"""Offline GitHub pagination, release selection and failure diagnostics."""
import contextlib
import copy
import io
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import yaml
from test_weekly import w, d, host, release, ROOT

BASE = 'https://api.github.com/repos/semaphoreui/semaphore/releases'
NUMERIC = 'https://api.github.com/repositories/23267883/releases'


class Discovery(unittest.TestCase):
    def pages(self):
        rows = [release(), release('2.0')] + [release('2.1.' + str(i)) for i in range(273)]
        return [(json.dumps(rows[:100]).encode(), f'<{NUMERIC}?per_page=100&page=2>; rel="next", <{NUMERIC}?per_page=100&page=3>; rel="last"'),
                (json.dumps(rows[100:200]).encode(), f'<{NUMERIC}?per_page=100&page=3>; rel="next"'),
                (json.dumps(rows[200:]).encode(), '')]

    def test_three_pages_and_two_part_history_select_latest(self):
        with patch.object(w, 'public_request', side_effect=self.pages()) as request:
            rows = w.all_releases(BASE)
        self.assertEqual(len(rows), 275)
        self.assertEqual(request.call_args_list[-1].args[0], NUMERIC + '?per_page=100&page=3')
        self.assertEqual(w.select_release(rows, host('ansy'), host('quory'))['version'], '2.20.26')
        self.assertEqual(self.run_discover()['version'], '2.20.26')

    def test_foreign_pagination_and_rows_stop(self):
        bad = [NUMERIC.replace('23267883', '2') + '?per_page=100&page=3',
               NUMERIC.replace('api.github.com', 'foreign.invalid') + '?per_page=100&page=3',
               NUMERIC + '?per_page=100&page=3&extra=1', NUMERIC + '?per_page=100&page=4',
               NUMERIC + '?per_page=100&page=2', NUMERIC + '?per_page=100&page=3#fragment',
               NUMERIC.replace('api.github.com', 'user@api.github.com') + '?per_page=100&page=3',
               NUMERIC.replace('https:', 'http:') + '?per_page=100&page=3',
               NUMERIC + '?per_page=100&page=3&page=3']
        for url in bad:
            pages = self.pages(); pages[1] = (pages[1][0], f'<{url}>; rel="next"')
            with self.subTest(url=url), patch.object(w, 'public_request', side_effect=pages), self.assertRaises(RuntimeError):
                w.all_releases(BASE)
        row = release(); row['url'] = 'https://api.github.com/repos/foreign/repo/releases/1'
        with patch.object(w, 'public_request', return_value=(json.dumps([row]).encode(), '')), self.assertRaises(RuntimeError):
            w.all_releases(BASE)
        def forever(url):
            page = int(url.rsplit('=', 1)[1])
            return b'[]', f'<{NUMERIC}?per_page=100&page={page+1}>; rel="next"'
        with patch.object(w, 'public_request', side_effect=forever) as request, self.assertRaises(RuntimeError):
            w.all_releases(BASE)
        self.assertEqual(request.call_count, 100)

    def test_two_part_tags_never_selected(self):
        for rows in ([release('2.21')], [release(), release('2.21')], [release('2.21'), release('2.21.0')]):
            with self.subTest(rows=rows), self.assertRaises(RuntimeError):
                w.select_release(rows, host('ansy'), host('quory'))
        self.assertEqual(w.select_release([release('2.0'), release('2.0.0'), release()], host('ansy'), host('quory'))['version'], '2.20.26')
        for tag in ('2.0.0', 'v2', 'v' + '.'.join(['2', '0', '0', '1']), 'v2.0-beta'):
            row = release(); row['tag_name'] = tag
            with self.subTest(tag=tag), self.assertRaises(RuntimeError): w.select_release([row], host('ansy'), host('quory'))

    def run_discover(self, failure=None):
        cfg = {'releases_url': BASE, 'ansy': host('ansy'), 'quory': host('quory')}
        pages = self.pages(); body = b'package'
        rows = json.loads(pages[0][0]); rows[0]['assets'][0]['digest'] = 'sha256:' + d.hashlib.sha256(body).hexdigest()
        if failure == 'select': rows[0]['tag_name'] = 'bad'
        if failure == 'asset_url': rows[0]['assets'][0]['browser_download_url'] = 'https://foreign.invalid/package'
        if failure == 'digest': rows[0]['assets'][0]['digest'] = 'sha256:' + '0' * 64
        pages[0] = (json.dumps(rows).encode(), pages[0][1])
        secret = secrets.token_hex(32)
        if failure == 'input': cfg = {}
        if failure == 'release_page': pages = [RuntimeError(secret)]
        if failure == 'release_parse': pages[0] = (secret.encode(), '')
        if failure == 'release_pagination': pages[0] = (b'[]', secret)
        if failure == 'ledger_reuse': cfg['ansy']['version'] = '2.20.26'
        class Response(io.BytesIO):
            status = 200
            url = 'https://release-assets.githubusercontent.com/fake/package'
        def extract(argv, **kwargs):
            if failure == 'extract': raise RuntimeError(secret)
            if failure != 'binary':
                dest = Path(argv[-1]) / 'usr/bin/semaphore'; dest.parent.mkdir(parents=True); dest.write_bytes(b'binary')
            return subprocess.CompletedProcess(argv, 0)
        with patch.object(w, 'public_request', side_effect=pages), patch.object(w.urllib.request, 'build_opener') as opener, \
             patch.object(w.subprocess, 'run', side_effect=extract):
            if failure == 'download': opener.return_value.open.side_effect = RuntimeError(secret)
            else: opener.return_value.open.return_value = Response(body)
            if failure is None: return w.discover(cfg)
            with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
                config = Path(tmp) / 'inputs'; config.write_text(json.dumps(cfg))
                out, err = io.StringIO(), io.StringIO()
                with patch.object(sys, 'argv', ['weekly', 'discover', str(config)]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(w.main(), 1)
                self.assertEqual(json.loads(out.getvalue()), {'status': 'failed', 'summary': 'weekly discovery failed', 'stage': failure})
                self.assertEqual(len(out.getvalue().splitlines()), 1)
                self.assertNotIn(secret, out.getvalue() + err.getvalue())
                self.assertNotIn('https://', out.getvalue() + err.getvalue())

    def test_failure_stages_without_raw_data(self):
        for stage in ('input', 'release_page', 'release_parse', 'release_pagination', 'select', 'asset_url',
                      'download', 'digest', 'extract', 'binary', 'ledger_reuse'):
            with self.subTest(stage=stage): self.run_discover(stage)

    def test_ansible_rescue_displays_only_fixed_stage(self):
        tasks = yaml.safe_load((ROOT / 'roles/semaphore_upgrade_weekly/tasks/discover.yml').read_text())
        block = next(t for t in tasks if 'rescue' in t)
        diagnostic = block['rescue'][0]
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            play = Path(tmp) / 'play.yml'
            secret = secrets.token_hex(32)
            play.write_text(yaml.safe_dump([{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                'vars': {'semaphore_upgrade_weekly_discovery': {'stdout': json.dumps({'stage': 'release_pagination', 'raw': secret})}},
                'tasks': [{'name': 'Exercise rescue', 'block': [{'name': 'Fail locally', 'ansible.builtin.fail': {'msg': 'fixture'}}],
                           'rescue': [diagnostic, {'name': 'Remain failed', 'ansible.builtin.fail': {'msg': 'fixture stopped'}}]}]}]))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], cwd=ROOT, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('discovery stage=release_pagination', result.stdout)
            self.assertNotIn(secret, result.stdout + result.stderr)


if __name__ == '__main__': unittest.main()
