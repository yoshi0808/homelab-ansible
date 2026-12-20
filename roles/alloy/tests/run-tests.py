#!/usr/bin/env python3
"""Local HTTP and task-flow regressions. No production service is operated.

Run from repository root: python3 roles/alloy/tests/run-tests.py
Generated playbooks have safe-readonly headers and use localhost exclusively.
Only temporary copies replace logger/service/copy/commands; production has no
operation override or test escape hatch. HTTP polling and recovery logic are real.
"""
import copy
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import urllib.parse

import yaml

ROOT = Path(__file__).resolve().parents[3]
ROLE = ROOT / 'roles/alloy'
TASKS = ROLE / 'tasks'
DEFAULTS = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
HEADER = '# tester-gate: safe-readonly -- localhost fixtures and temporary files only.\n'
ENV = dict(os.environ, ANSIBLE_FILTER_PLUGINS=str(ROLE / 'filter_plugins'),
           ANSIBLE_NOCOLOR='1', ANSIBLE_LOCAL_TEMP='/tmp/alloy-test-ansible')


def read(name):
    return yaml.safe_load((TASKS / name).read_text())


def write(path, data):
    path.write_text(HEADER + yaml.safe_dump(data, sort_keys=False))


def run(folder, name, tasks, variables=None, failed=False, check=False, contains=()):
    path = folder / f'{name}.yml'
    write(path, [dict(name=name, hosts='localhost', connection='local',
                     gather_facts=False, vars=DEFAULTS | (variables or {}), tasks=tasks)])
    command = ['ansible-playbook', '-i', 'localhost,', str(path)]
    if check:
        command.append('--check')
    result = subprocess.run(command, cwd=ROOT, env=ENV, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
    (folder / f'{name}.log').write_text(result.stdout)
    assert result.returncode == (2 if failed else 0), result.stdout
    for message in contains:
        assert message in result.stdout, result.stdout
    print(f'PASS {name}: rc={result.returncode}', flush=True)
    return result.stdout


class Handler(http.server.BaseHTTPRequestHandler):
    mode = 'success'
    count = 0

    def log_message(self, *_):
        pass

    def do_GET(self):
        cls = type(self)
        cls.count += 1
        status, body = 200, b'ready'
        if self.path.startswith('/ready'):
            pass  # Alloy recovery readiness fixture; Loki preflight uses query_range.
        # The preflight asks with limit=1 and the arrival poll with a larger limit;
        # this branch relies on that difference to tell the two requests apart.
        elif urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get('limit') == ['1']:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            assert urllib.parse.urlparse(self.path).path == '/loki/api/v1/query_range'
            assert query['query'] == ['{job="ubuntu-nodes", host="monnie"}']
            assert int(query['end'][0]) - int(query['start'][0]) == DEFAULTS['alloy_loki_preflight_window_seconds'] * 10**9
            assert abs(int(query['end'][0]) // 10**9 - int(time.time())) < 10
            body = json.dumps({'status': 'success', 'data': {'resultType': 'streams', 'result': []}}).encode()
            if cls.mode == 'preflight-503':
                status = 503
            elif cls.mode == 'preflight-error':
                body = b'{"status":"error"}'
            elif cls.mode == 'preflight-bad-json':
                body = b'not-json'
        else:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            assert query['start'][0].endswith('000000000')
            assert query['query'][0].startswith('{job="ubuntu-nodes", host="monnie"} |= ')
            marker = json.loads(query['query'][0].split(' |= ')[1])
            rows = []
            if cls.mode == 'success' or (cls.mode == 'delayed' and cls.count >= 2):
                rows = [{'stream': {'job': 'ubuntu-nodes', 'host': 'monnie'},
                         'values': [['1234567890', marker]]}]
            if cls.mode == 'invoked':
                rows = [{'stream': {'job': 'ubuntu-nodes', 'host': 'monnie'},
                         'values': [['1234567890', 'Invoked with _raw_params=logger ' + marker]]}]
            if cls.mode == 'metadata':
                rows = [{'stream': {'job': 'ubuntu-nodes', 'host': 'monnie', 'extra': marker},
                         'values': [['1234567890', 'unrelated']]}]
            body = json.dumps({'status': 'success', 'data': {'resultType': 'streams', 'result': rows}}).encode()
            if cls.mode == 'bad-json':
                body = b'not-json'
            if cls.mode == 'bad-shape':
                body = b'{"status":"success","data":{"resultType":"streams","result":[null, {"values":"bad"}]}}'
            if cls.mode == 'http500':
                status = 500
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(body)


def command(task, argv):
    for key in list(task):
        if key.startswith('ansible.builtin.'):
            del task[key]
    task['ansible.builtin.command'] = {'argv': argv}
    return task


def static_contracts():
    main = read('main.yml')
    cut = next(t for t in main if t['name'] == 'Start and verify Alloy')
    assert cut['block'][-1]['ansible.builtin.import_tasks'] == 'loki_arrival.yml'
    assert cut['rescue'][0]['ansible.builtin.import_tasks'] == 'recover.yml'
    assert main.index(next(t for t in main if t.get('ansible.builtin.import_tasks') == 'loki_preflight.yml')) < next(i for i,t in enumerate(main) if 'ansible.builtin.apt' in t)
    assert main.index(next(t for t in main if t.get('ansible.builtin.import_tasks') == 'remove_promtail.yml')) > main.index(cut)
    recovery = (TASKS / 'recover.yml').read_text() + (TASKS / 'restore_previous.yml').read_text()
    assert 'state: stopped' not in recovery and 'enabled: false' not in recovery
    assert 'promtail' not in recovery.lower()
    assert 'ansible.builtin.fail' in read('recover.yml')[-1]
    removal = read('remove_promtail.yml')
    assert next(t for t in removal if 'ansible.builtin.apt' in t)['ansible.builtin.apt'] == {'name': 'promtail', 'state': 'absent', 'purge': True}
    assert '/var/lib/promtail' not in str(removal) and '/tmp/positions.yaml' not in str(removal)
    assert next(t for t in removal if 'ansible.builtin.systemd_service' in t)['when'][0] == 'not ansible_check_mode'
    print('PASS static placement, final failure, no fallback service, purge/check contracts')


def main():
    static_contracts()
    with tempfile.TemporaryDirectory(prefix='alloy-tests-') as tmp:
        folder = Path(tmp)
        server = http.server.ThreadingHTTPServer(('localhost', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://localhost:{server.server_port}'
        variables = dict(alloy_ready_url=base + '/ready',
                         alloy_loki_query_url=base + '/loki/api/v1/query_range',
                         alloy_loki_query_attempts=2, alloy_loki_query_interval_seconds=1,
                         alloy_runtime_started_epoch={'stdout': str(int(time.time()))})
        try:
            for mode, failed, check in [('preflight-success', False, False), ('preflight-503', True, False),
                                        ('preflight-error', True, False), ('preflight-bad-json', True, False),
                                        ('preflight-success', False, True)]:
                Handler.mode = mode
                run(folder, f'preflight-{mode}-{check}', read('loki_preflight.yml'), variables, failed, check)
            # Reserve and close an ephemeral localhost port for connection refusal.
            closed = http.server.HTTPServer(('localhost', 0), Handler)
            port = closed.server_port
            closed.server_close()
            run(folder, 'preflight-refused', read('loki_preflight.yml'), variables | {'alloy_loki_query_url': f'http://localhost:{port}/loki/api/v1/query_range'}, True)
            arrival = read('loki_arrival.yml')
            logger = next(t for t in arrival if t['name'].startswith('Write the deployment'))
            assert logger['ansible.builtin.command']['argv'][1:6] == ['--priority', 'user.warning', '--tag', 'alloy-loki-arrival', '--']
            command(logger, ['/usr/bin/true'])  # Never write a marker to the development journal.
            for mode in ['success', 'delayed', 'empty', 'metadata', 'invoked', 'http500', 'bad-json', 'bad-shape']:
                Handler.mode, Handler.count = mode, 0
                failed = mode not in ['success', 'delayed']
                tasks = [{'name': 'Arrival within the deployment block', 'block': copy.deepcopy(arrival),
                          'rescue': [{'name': 'Prove arrival failure reaches rescue', 'ansible.builtin.fail': {'msg': 'arrival reached rescue'}}]}]
                run(folder, f'arrival-{mode}', tasks, variables, failed, contains=['arrival reached rescue'] if failed else [])
                assert Handler.count == (1 if mode == 'success' else 2)
            Handler.mode = 'success'
            # Use production recovery branches with isolated temporary operation replacements.
            for fault in ['no-backup', 'success', 'copy', 'validate', 'restart', 'health']:
                restore = read('restore_previous.yml')
                expected = ''
                for task in restore:
                    name = task['name']
                    kind = ('copy' if name.startswith('Restore the previous') else
                            'validate' if name.startswith('Validate the restored') else
                            'restart' if name.startswith('Restart Alloy') else '')
                    if kind:
                        command(task, ['/usr/bin/false' if fault == kind else '/usr/bin/true'])
                        if fault == kind:
                            expected = name
                    elif 'ansible.builtin.command' in task:
                        argv = ['/usr/bin/printf', 'active' if 'active state' in name else '123' if 'epoch' in name else '']
                        command(task, argv)
                    elif 'ansible.builtin.pause' in task:
                        del task['ansible.builtin.pause']
                        task['ansible.builtin.debug'] = {'msg': 'fixture settle'}
                    elif 'ansible.builtin.assert' in task and fault == 'health':
                        task['ansible.builtin.assert']['that'] = [False]
                        expected = name
                write(folder / 'restore_previous.yml', restore)
                recover = read('recover.yml')
                for task in recover:
                    if 'ansible.builtin.command' in task:
                        command(task, ['/usr/bin/printf', 'active'])
                backup = folder / 'backup'
                backup.write_text('fixture')
                write(folder / 'recover.yml', recover)
                tasks = [{'name': 'Deployment simulation', 'block': [{'name': 'New arrival failed', 'ansible.builtin.fail': {'msg': 'fixture'}}],
                          'rescue': [{'name': 'Production recovery', 'ansible.builtin.import_tasks': str(folder / 'recover.yml')}]}]
                outcome = ('no template backup available' if fault == 'no-backup' else 'previous Alloy configuration restored' if fault == 'success' else 'recovery failed at ' + expected)
                run(folder, 'recovery-' + fault, tasks, variables | {'alloy_config_result': {} if fault == 'no-backup' else {'backup_file': str(backup)}}, True,
                    contains=[outcome, 'Observed active=active', 'ready=200', 'New arrival failed'])
            discovery = read('discover_promtail_positions.yml')
            next(t for t in discovery if 'ansible.builtin.slurp' in t)['ansible.builtin.slurp']['src'] = str(folder / 'config.yml')
            for mode, content in [('found', 'positions:\n  filename: /fixture/positions\n'), ('missing-key', '{}'), ('null', 'positions: null'), ('malformed', '['), ('absent', None)]:
                config = folder / 'config.yml'
                config.unlink(missing_ok=True)
                if content is not None:
                    config.write_text(content)
                expected = '/fixture/positions' if mode == 'found' else ''
                tasks = copy.deepcopy(discovery) + [{'name': 'Assert downstream type and value', 'ansible.builtin.assert': {'that': ['alloy_retired_positions_path is string', f'alloy_retired_positions_path == "{expected}"']}}]
                run(folder, 'positions-' + mode, tasks)
        finally:
            server.shutdown()
            server.server_close()
    print('All localhost task regressions passed.')


if __name__ == '__main__':
    main()
