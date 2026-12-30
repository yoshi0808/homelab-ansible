#!/usr/bin/python3
"""Run from the repo root: python3 -B roles/prometheus_update_check/tests/run-tests.py.

The production tasks are copied unchanged. Module boundaries map fixed install
and lock paths to /tmp, simulate service/download operations, and deny unexpected
command paths and HTTP destinations. Buildinfo is answered by a separate process
over pipes. No sockets, SSH, elevation, or external network is used.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import io
import inspect
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import yaml

from process_fixture import query

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[2]
OLD, NEW = '3.13.1', '3.13.2'
CASES = ['up_to_date', 'upgrade', 'promtool_old', 'running_old', 'no_response',
         'broken_json', 'json_list', 'missing_data', 'invalid_version', 'api_error',
         'temporary', 'pinned', 'pinned_consistent', 'inspect', 'inspect_consistent', 'check', 'check_consistent', 'rollback',
         'github_down', 'mismatch_github_down', 'file_unreadable', 'promtool_unreadable',
         'cut_promtool', 'cut_restart', 'starting_recovers', 'starting', 'default_wait', 'hung_api', 'slow_start', 'slow_recovers']


def binary(name, version):
    redirect = ' >&2' if name == 'promtool' else ''
    return f'#!/bin/sh\necho "{name}, version {version} (fixture)"{redirect}\n'.encode()


def rows(root, name):
    path = root / name
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def snapshot(root):
    return {str(path.relative_to(root)): (path.stat().st_mode, path.read_bytes() if path.is_file() else None)
            for base in ['install', 'lock', 'running'] for path in [root / base, *(root / base).rglob('*')] if path.exists()}


def setup(root, case):
    for name in ['install', 'release', 'library', 'actions', 'callbacks', 'connections', 'playbooks', 'tmp']:
        (root / name).mkdir()
    shutil.copytree(REPO / 'roles/prometheus_update_check', root / 'roles/prometheus_update_check',
                    ignore=shutil.ignore_patterns('tests', '__pycache__'))
    for path in (REPO / 'roles/prometheus_update_check').rglob('*.yml'):
        assert path.read_bytes() == (root / 'roles/prometheus_update_check' / path.relative_to(REPO / 'roles/prometheus_update_check')).read_bytes()
    notify = root / 'roles/common_slack/tasks/notify.yml'
    notify.parent.mkdir(parents=True)
    notify.write_text('''---
- name: Capture notification
  ansible.builtin.debug:
    msg:
      channel: "{{ slack_channel }}"
      status: "{{ slack_status }}"
      title: "{{ slack_title }}"
      message: "{{ slack_message }}"
''')
    for module in ['command', 'copy', 'file', 'find', 'get_url', 'slurp', 'stat', 'systemd', 'tempfile', 'unarchive', 'uri']:
        builtin = importlib.import_module('ansible.modules.' + ('systemd_service' if module == 'systemd' else module))
        source = Path(inspect.getfile(builtin)).read_text()
        # Bootstrap before the module's main() runs; its actual implementation,
        # argument validation, file copying, and check-mode behavior stay intact.
        hook = (f"import sys\nsys.path.insert(0, {str(TESTS)!r})\n"
                f"from boundary import install as fixture_install\nfixture_install({module!r})\n")
        marker = "if __name__ == '__main__':"
        assert source.count(marker) == 1, module
        (root / 'library' / f'{module}.py').write_text(source.replace(marker, hook + marker))
        if module == 'systemd':
            (root / 'library/systemd_service.py').write_text(source.replace(marker, hook + marker))
    # Modules without a dedicated action use normal. Keep the installed action,
    # selecting the local library implementation rather than the builtin FQCN.
    from ansible.plugins.action import normal
    (root / 'actions/normal.py').write_text(Path(inspect.getfile(normal)).read_text().replace('ActionModule', 'InstalledNormal') + '''
class ActionModule(InstalledNormal):
    def run(self, tmp=None, task_vars=None):
        name = self._task.action.split('.')[-1]
        if name in ['file', 'find', 'get_url', 'slurp', 'stat', 'tempfile', 'systemd', 'systemd_service']:
            self._task.action = 'ansible.legacy.' + name
        return super().run(tmp=tmp, task_vars=task_vars)
''')
    (root / 'callbacks/trace.py').symlink_to(TESTS / 'trace.py')
    (root / 'connections/transport.py').symlink_to(TESTS / 'transport.py')
    (root / 'ansible.cfg').write_text('[defaults]\nretry_files_enabled=False\ninterpreter_python=/usr/bin/python3\n')
    (root / 'inventory.yml').write_text('all:\n  hosts:\n    fixture:\n      ansible_connection: transport\n')
    settings = {'latest': OLD if case == 'up_to_date' else NEW,
                'github_down': case in ['github_down', 'mismatch_github_down']}
    (root / 'settings.json').write_text(json.dumps(settings))
    if case == 'inspect':
        (root / 'lock').mkdir()
    mismatches = ['promtool_old', 'running_old', 'pinned', 'inspect', 'check', 'rollback', 'mismatch_github_down']
    file_version = NEW if case in mismatches else OLD
    for name in ['prometheus', 'promtool']:
        version = OLD if name == 'promtool' and case == 'promtool_old' else file_version
        (root / 'install' / name).write_bytes(binary(name, version))
        (root / 'install' / name).chmod(0o755)
    for name in ['prometheus', 'promtool']:
        if case == ('file_unreadable' if name == 'prometheus' else 'promtool_unreadable'):
            (root / 'install' / name).write_text('#!/bin/sh\necho fixture-unreadable:読取エラー >&2\nexit 1\n')
    (root / 'install/prometheus.yml').write_text('fixture config\n')
    (root / 'running').write_text(OLD if case in mismatches and case != 'promtool_old' else file_version)
    archive = root / 'release' / f'prometheus-{NEW}.linux-amd64.tar.gz'
    with tarfile.open(archive, 'w:gz') as stream:
        for name in ['prometheus', 'promtool']:
            data = binary(name, NEW)
            info = tarfile.TarInfo(f'prometheus-{NEW}.linux-amd64/{name}')
            info.size, info.mode = len(data), 0o755
            stream.addfile(info, io.BytesIO(data))
    (root / 'release/sha256sums.txt').write_text(hashlib.sha256(archive.read_bytes()).hexdigest() + '  ' + archive.name + '\n')
    if case == 'rollback':
        backup = root / 'install/backups' / f'{OLD}-20000101T000000'
        backup.mkdir(parents=True)
        for name in ['prometheus', 'promtool']:
            (backup / name).write_bytes(binary(name, OLD))
            (backup / name).chmod(0o755)


def run_play(root, case, label, cut=''):
    variables = {'ansible_become': False,
                 'prometheus_update_check_operation': 'inspect' if case in ['inspect_consistent', 'slow_start', 'slow_recovers'] else case if case in ['inspect', 'rollback'] else 'update',
                 'prometheus_update_check_health_url': (root / 'http-url').read_text() + '/-/healthy',
                 'prometheus_update_check_buildinfo_timeout': 1,
                 'prometheus_update_check_buildinfo_retries': 2,
                 'prometheus_update_check_buildinfo_delay': 0}
    if case == 'hung_api':
        variables['prometheus_update_check_buildinfo_task_timeout'] = 3
    if case in ['default_wait', 'slow_start', 'slow_recovers']:
        for key in ['timeout', 'retries', 'delay']:
            variables.pop('prometheus_update_check_buildinfo_' + key)
    if case in ['pinned', 'pinned_consistent']:
        variables['prometheus_target_version'] = NEW
    play = [{'name': 'Exercise real Prometheus role', 'hosts': 'fixture', 'gather_facts': False,
             'vars': variables, 'roles': ['prometheus_update_check']}]
    path = root / 'playbooks/fixture.yml'
    path.write_text(yaml.safe_dump(play))
    env = {**os.environ, 'PROMETHEUS_FIXTURE': str(root), 'PROMETHEUS_CUT': cut,
           'ANSIBLE_CONFIG': str(root / 'ansible.cfg'), 'ANSIBLE_ROLES_PATH': str(root / 'roles'),
           'ANSIBLE_LIBRARY': str(root / 'library'), 'ANSIBLE_CONNECTION_PLUGINS': str(root / 'connections'),
           'ANSIBLE_ACTION_PLUGINS': str(root / 'actions'),
           'ANSIBLE_CALLBACK_PLUGINS': str(root / 'callbacks'), 'ANSIBLE_CALLBACKS_ENABLED': 'trace',
           'ANSIBLE_LOCAL_TEMP': str(root / 'tmp/local'), 'ANSIBLE_REMOTE_TEMP': str(root / 'tmp/remote'),
           'ANSIBLE_PIPELINING': 'true', 'ANSIBLE_NOCOLOR': '1', 'TMPDIR': str(root / 'tmp'),
           'PYTHONDONTWRITEBYTECODE': '1'}
    env['PYTHONPATH'] = str(TESTS)
    start = len(rows(root, 'events.jsonl')), len(rows(root, 'trace.jsonl'))
    command = ['ansible-playbook', '-i', str(root / 'inventory.yml'), str(path)]
    if case.startswith('check'):
        command.append('--check')
    result = subprocess.run(command, env=env, text=True, capture_output=True, timeout=90)
    (root / f'{label}.log').write_text(result.stdout + result.stderr)
    events, trace = rows(root, 'events.jsonl')[start[0]:], rows(root, 'trace.jsonl')[start[1]:]
    facts = {key: value for row in trace for key, value in row.get('facts', {}).items()}
    return result.returncode, facts, events, trace


def unchanged(root, before, events):
    assert snapshot(root) == before, root
    assert not any(event['module'] in ['copy', 'file', 'get_url', 'systemd', 'tempfile', 'unarchive'] for event in events), root
    assert not any(event['module'] == 'command' and event['args']['argv'][0] in ['/usr/bin/mkdir', '/usr/bin/rmdir'] for event in events), root


def inconsistent(root, result, before):
    code, facts, events, trace = result
    assert code == 2 and facts.get('prometheus_update_check_status') == 'version_inconsistent', root
    unchanged(root, before, events)
    notices = [row['notice'] for row in trace if 'notice' in row]
    assert len(notices) == 1 and notices[0]['channel'] == 'alerts' and notices[0]['status'] == 'error', root
    message = notices[0]['message']
    for key in ['Prometheus file:', 'promtool file:', 'running Prometheus (buildinfo API):', 'そのまま更新し直してはいけません']:
        assert key in message, (root, key)
    expected = {}
    for name, key in [('prometheus', 'current_version'), ('promtool', 'promtool_version')]:
        match = re.search(r'version ([0-9.]+)', (root / 'install' / name).read_text())
        expected[key] = match.group(1) if match else ''
    expected['running_version'] = '' if root.name in [
        'no_response', 'broken_json', 'json_list', 'missing_data', 'invalid_version', 'api_error', 'starting', 'default_wait', 'hung_api'] else (root / 'running').read_text()
    for key, value in expected.items():
        assert facts['prometheus_update_check_' + key] == value, (root, key, repr(value))
    assert '最新版: 未取得' in message, root
    unreadable = any(not value for value in expected.values())
    assert ('読取不能:' if unreadable else '版の不一致:') in message, root
    assert 'rollbackで復旧してください' not in message, root
    if root.name in ['starting', 'default_wait']:
        assert 'HTTP=503' in message and '起動中・データ読み込み中' in message and 'operation=inspect' in message, root
    if root.name in ['file_unreadable', 'promtool_unreadable']:
        assert 'rc=1' in message and 'fixture-unreadable:読取エラー' in message and r'\u8aad' not in message, root
    if root.name == 'file_unreadable':
        assert 'このroleのrollbackは実行できません' in message, root
    if root.name == 'no_response':
        assert 'HTTP=-1' in message and 'fixture connection closed' in message, root
    if root.name == 'hung_api':
        assert 'HTTP=unknown' in message and 'timed out' in message.lower(), root
        assert '接続・モジュール転送・become・Python起動・HTTP応答' in message and '再試行は続きません' in message, root
        assert '接続側の遅延' in message and 'operation=inspect' in message, root
    if root.name == 'inspect':
        assert 'lockが残っています' in message and 'updateもrollbackも拒否' in message, root
    if root.name != 'inspect':
        assert 'lockは観測時点では存在しません:' in message, root
    if not unreadable and root.name != 'inspect':
        assert '調査のうえでrollbackを復旧手段として検討できます' in message and '有効なバックアップ' in message, root
    else:
        assert 'rollbackを復旧手段として検討できます' not in message, root
    assert '実行中には消さず' in message, root
    assert trace[-1]['status'] == 'failed' and trace[-1]['task'] == 'Fail after notifying about Prometheus version inconsistency', root
    assert not any('api.github.com' in event['args'].get('url', '') for event in events), root
    for key in ['promtool_version', 'running_version']:
        value = facts['prometheus_update_check_' + key]
        assert isinstance(value, str), (root, key, repr(value))
        assert (value or 'unreadable') in message, root


def execute(case, work):
    root = work / case
    root.mkdir()
    setup(root, case)

    os.mkfifo(root / 'request')
    os.mkfifo(root / 'response')
    process = subprocess.Popen([sys.executable, '-B', str(TESTS / 'process_fixture.py'), str(root), case])
    (root / 'http-url').write_text('http://localhost:9090')
    try:
        before = snapshot(root)
        if case.startswith('cut_'):
            target = 'Install new promtool binary' if case == 'cut_promtool' else 'Restart Prometheus after binary swap'
            code, _, _, trace = run_play(root, case, 'cut', target)
            assert code == 4 and trace[-1]['status'] == 'unreachable', root
            assert (root / 'lock').is_dir(), root
            assert NEW in (root / 'install/prometheus').read_text(), root
            assert (NEW if case == 'cut_restart' else OLD) in (root / 'install/promtool').read_text(), root
            assert (root / 'running').read_text() == OLD, root
            (root / 'lock').rmdir()
            before = snapshot(root)
            # Freeze the previous behavior by removing only the new preflight.
            # This control depends on task content, never on Git history.
            main = root / 'roles/prometheus_update_check/tasks/main.yml'
            source = main.read_text()
            tasks = yaml.safe_load(source)
            old_tasks = [task for task in tasks if task.get('ansible.builtin.include_tasks') != 'version_consistency.yml']
            assert len(old_tasks) == len(tasks) - 1
            main.write_text(yaml.safe_dump(old_tasks, sort_keys=False))
            code, facts, events, _ = run_play(root, case, 'without-preflight')
            assert code == 0 and facts['prometheus_update_check_status'] == 'up_to_date', root
            unchanged(root, before, events)
            main.write_text(source)
            inconsistent(root, run_play(root, case, 'after-cut'), before)
        else:
            if case == 'slow_start':
                path = root / 'roles/prometheus_update_check/tasks/version_consistency.yml'
                source = path.read_text()
                tasks = yaml.safe_load(source)
                task = next(task for task in tasks if task['name'] == 'Collect version from the running Prometheus process')
                task['timeout'] = '{{ prometheus_update_check_buildinfo_timeout | int + 2 }}'
                path.write_text(yaml.safe_dump(tasks, sort_keys=False, allow_unicode=True))
                code, facts, events, trace = run_play(root, case, 'previous-guard')
                assert code == 2 and facts['prometheus_update_check_status'] == 'version_inconsistent', root
                unchanged(root, before, events)
                assert query(root, {'operation': 'count'})['count'] == 0, root
                assert any('保険の時間上限' in row.get('notice', {}).get('message', '') for row in trace), root
                path.write_text(source)
            result = run_play(root, case, 'result')
            code, facts, events, trace = result
            expected = {'up_to_date': 'up_to_date', 'upgrade': 'upgraded', 'temporary': 'upgraded', 'pinned_consistent': 'upgraded',
                        'slow_start': 'update_available', 'slow_recovers': 'update_available', 'starting_recovers': 'upgraded', 'inspect_consistent': 'update_available',
                        'check_consistent': 'update_available', 'rollback': 'rolled_back', 'github_down': 'collection_failed'}
            if case not in expected:
                inconsistent(root, result, before)
            else:
                assert code == 0 and facts.get('prometheus_update_check_status') == expected[case], root
                notices = [row['notice'] for row in trace if 'notice' in row]
                assert len(notices) == (0 if case == 'up_to_date' else 1), root
                for notice in notices:
                    assert notice['title'] == '[prometheus_update_check] ' + expected[case], root
                    assert notice['channel'] == ('alerts' if case == 'github_down' else 'patches'), root
                    assert notice['status'] == ('error' if case == 'github_down' else 'info'), root
                if case in ['up_to_date', 'inspect_consistent', 'check_consistent', 'github_down', 'slow_start', 'slow_recovers']:
                    unchanged(root, before, events)
                else:
                    target = OLD if case == 'rollback' else NEW
                    for name in ['prometheus', 'promtool']:
                        assert target in (root / 'install' / name).read_text(), root
                    assert (root / 'running').read_text() == target and not (root / 'lock').exists(), root
            if case in ['slow_start', 'slow_recovers']:
                startup = rows(root, 'startup.jsonl')
                assert startup == [7] * (2 if case == 'slow_start' else 3), (root, startup)
            if case == 'temporary':
                assert query(root, {'operation': 'count'})['count'] == 2, root
            if case in ['starting_recovers', 'slow_recovers']:
                assert query(root, {'operation': 'count'})['count'] == 3, root
            if case == 'default_wait':
                delays = rows(root, 'delays.jsonl')
                assert len(delays) == 6 and sum(delays) == 120, (root, delays)
                observation = next(row for row in trace if row['task'] == 'Collect version from the running Prometheus process')
                assert observation['timeout'] == 15, (root, observation)
                assert 6 * observation['timeout'] + sum(delays) + observation['timeout'] == 225, root
                assert query(root, {'operation': 'count'})['count'] == 7, root
            if case == 'no_response':
                assert query(root, {'operation': 'count'})['count'] == 3, root
            if case == 'rollback':
                assert query(root, {'operation': 'count'})['count'] == 0, root
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def main():
    started = time.monotonic()
    names = sys.argv[1:] or CASES
    with tempfile.TemporaryDirectory(prefix='prometheus-consistency-') as work:
        failures = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(execute, case, Path(work)): case for case in names}
            for future in as_completed(futures):
                case = futures[future]
                try:
                    future.result()
                    print('PASS', case, flush=True)
                except Exception as error:
                    failures.append(case)
                    print('FAIL', case, repr(error), flush=True)
                    path = Path(work) / case
                    for log in sorted(path.glob('*.log')):
                        print(log.name, log.read_text()[-7000:], flush=True)
        print(f'{len(names) - len(failures)}/{len(names)} passed in {time.monotonic() - started:.1f}s', flush=True)
        return bool(failures)


if __name__ == '__main__':
    raise SystemExit(main())
