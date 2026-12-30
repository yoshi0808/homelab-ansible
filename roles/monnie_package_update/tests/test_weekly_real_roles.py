#!/usr/bin/python3
"""Exercise the weekly plays with unmodified apt and Prometheus product tasks."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import yaml

from prometheus_fixture import install
from weekly_fixture import TESTS, assert_routing, environment, rows

REPO = TESTS.parents[2]
CUTS = ['cut_' + stage + '_' + mode for stage in ['install', 'restart', 'prom', 'acquire', 'release', 'hostname'] for mode in ['once', 'forever']]
CASES = CUTS + ['no_update', 'apply', 'prom_prepare_failure', 'prom_version_inconsistent', 'play_local', 'play_local_unguarded']
VERSIONS = {'unpoller': ('5.12.0', '5.14.0'), 'alloy': ('1.22.0-1', '1.23.0-1'),
            'loki': ('3.7.9', '3.8.0'), 'grafana': ('13.3.2', '13.3.10')}


def run(case, work):
    root = work / case
    root.mkdir()
    (root / 'playbooks').mkdir()
    for name in ['monnie_package_update', 'prometheus_update_check', 'common_grafana_log_check']:
        shutil.copytree(REPO / 'roles' / name, root / 'roles' / name,
                        ignore=shutil.ignore_patterns('tests', '__pycache__'))
    for name in ['monnie_package_update', 'prometheus_update_check']:
        assert (root / 'roles' / name / 'tasks/main.yml').read_bytes() == (REPO / 'roles' / name / 'tasks/main.yml').read_bytes()
    playbook = root / 'playbooks/monitoring_weekly_update.yml'
    source = (REPO / 'playbooks/monitoring_weekly_update.yml').read_text()
    if case.startswith('play_local'):
        # Reintroduce the inherited local connection that sends delegated work to the controller.
        plays = yaml.safe_load(source)
        plays[1]['connection'] = 'local'
        if case == 'play_local_unguarded':
            outer = plays[1]['tasks'][0]['block']
            block = next(task['block'] for task in outer if task['name'] == 'Validate target and process products only after controller approval')
            block[:] = [task for task in block if task['name'] not in [
                'Read target hostname on the product connection', 'Require monnie on the product connection']]
        source = yaml.safe_dump(plays, sort_keys=False, allow_unicode=True)
    playbook.write_text(source)
    (root / 'sensor').symlink_to(TESTS / 'weekly_commands.py')
    for product, (current, target) in VERSIONS.items():
        product_root = root / 'products' / product
        (product_root / 'bin').mkdir(parents=True)
        config = {'product': product, 'current': current,
                  'versions': [current, target] if case == 'apply' or case.startswith(('cut_install', 'cut_restart')) else [current]}
        (product_root / 'config.json').write_text(json.dumps(config))
        (product_root / 'machine.json').write_text(json.dumps({'version': current, 'active': True}))
        (product_root / 'grafana.db').write_text('db-' + current)
        for program in ['apt-get', 'apt-cache', 'apt-mark', 'dpkg', 'dpkg-query', 'dpkg-deb',
                        'systemctl', 'curl', 'journalctl', 'logger', 'ss', 'cp', 'date']:
            (product_root / 'bin' / program).symlink_to(TESTS / 'weekly_commands.py')
    # Mute keeps its real delegation and flock/write tasks, with storage confined to /tmp.
    mute = root / 'roles/recovery_mute/tasks/set.yml'
    mute.parent.mkdir(parents=True)
    mute.write_text((REPO / 'roles/recovery_mute/tasks/set.yml').read_text().replace(
        '/var/lib/homelab-recovery/mute', str(root / 'mute')))
    notify = root / 'roles/common_slack/tasks/notify.yml'
    notify.parent.mkdir(parents=True)
    notify.write_text('''---
- name: Record notification at the controller boundary
  ansible.builtin.command:
    argv: ["{{ fixture_root }}/sensor", notify]
    stdin: "{{ {'title': slack_title, 'message': slack_message, 'results': monnie_package_update_weekly_results} | to_json }}"
  delegate_to: localhost
  become: false
  changed_when: false
''')
    variables = {'fixture_root': str(root), 'ansible_become': False,
                 'ansible_remote_tmp': str(root / 'remote-tmp'),
                 'monnie_package_update_state_dir': str(root / 'state'),
                 'monnie_package_update_lock_dir': str(root / 'shared-lock'),
                 'monnie_package_update_grafana_db': str(root / 'products/grafana/grafana.db'),
                 'monnie_package_update_health_attempts': 2, 'monnie_package_update_health_delay_seconds': 1,
                 'monnie_package_update_weekly_update_query': str(root / 'sensor'),
                 'monnie_package_update_weekly_update_hostname': str(root / 'sensor'),
                 'monnie_package_update_weekly_update_prometheus_lock': str(root / 'prom-lock')}
    for program in ['apt-get', 'apt-cache', 'apt-mark', 'dpkg', 'dpkg-query', 'dpkg-deb',
                    'systemctl', 'curl', 'journalctl', 'logger', 'ss', 'cp', 'date']:
        variables['monnie_package_update_' + program.replace('-', '_')] = (
            str(root) + "/products/{{ monnie_package_update_weekly_product | default('unpoller') }}/bin/" + program)
    for key, path in [('grafana_health', 'api/health'), ('loki_buildinfo', 'buildinfo'),
                      ('loki_query', 'query_range'), ('alloy_ready', '-/ready'), ('prometheus_targets', 'targets')]:
        variables['monnie_package_update_' + key + '_url'] = 'http://fixture.invalid/' + path
    (root / 'vars.json').write_text(json.dumps(variables))
    (root / 'inventory.yml').write_text(yaml.safe_dump({'all': {'hosts': {
        'localhost': {'ansible_connection': 'local'}, 'monnie': {}}}}))
    env = {**environment(root), 'ANSIBLE_ROLES_PATH': str(root / 'roles'),
           'ANSIBLE_LIBRARY': str(install(root)),
           'ANSIBLE_FILTER_PLUGINS': str(root / 'roles/monnie_package_update/filter_plugins')}
    result = subprocess.run(['ansible-playbook', '-i', str(root / 'inventory.yml'), str(playbook),
                             '-e', '@' + str(root / 'vars.json')], env=env,
                            capture_output=True, text=True, timeout=300)
    (root / 'ansible.log').write_text(result.stdout + result.stderr)
    notices = rows(root, 'notifications.jsonl')
    summaries = [row for row in notices if row['title'].startswith('[monitoring_weekly_update]')]
    assert len(summaries) == 1, root
    calls = rows(root, 'commands.jsonl')
    trace = rows(root, 'tasks.jsonl')
    assert not any(row['host'] == 'localhost' and row['play'] == 'Process monitoring products sequentially' for row in trace), root
    queries = [call for call in calls if call['program'] == 'sensor' and call['args'][0] in ['running', 'recent-failed']]
    acquired = sum(row['task'] == 'Remember lock ownership' for row in trace)
    assert len(queries) == 2 * (1 + acquired), root
    assert all(call['side'] == 'controller' for call in queries), root

    if case.startswith('play_local'):
        try:
            assert_routing(root)
        except AssertionError:
            misrouted = any(call['program'] == 'systemctl' and call['side'] == 'controller' for call in calls)
            # Without the hostname guards the work reaches the controller; with them nothing runs.
            assert misrouted == (case == 'play_local_unguarded'), root
            if case == 'play_local':
                assert result.returncode == 2 and not (root / 'state').exists(), root
                assert not any(call['program'] != 'sensor' for call in calls), root
                assert '委譲先のホスト名をmonnieと確認できない' in summaries[0]['message'], root
            return
        raise AssertionError('inherited local connection unexpectedly passed routing checks')
    if case.startswith('cut_'):
        trace = rows(root, 'tasks.jsonl')
        assert result.returncode != 0, root
        assert (root / 'cut-triggered').exists(), root
        cut_index = next(i for i, row in enumerate(trace) if row['status'] == 'unreachable')
        assert not any(row['connection'] == 'marked_remote' for row in trace[cut_index + 1:]), root
        outcomes = [row['outcome'] for row in summaries[0]['results']]
        if case.startswith('cut_hostname'):
            assert outcomes == ['skipped'] * 5, root
            assert not (root / 'shared-lock').exists(), root
        else:
            index = 4 if case.startswith('cut_prom') else 0
            assert outcomes[index] == 'stopped' and all(value == 'skipped' for value in outcomes[index + 1:]), root
            assert (root / 'shared-lock').exists(), root
            if case.startswith('cut_prom'):
                assert (root / 'prom-lock').exists(), root
            assert ('Prometheus専用lock:' in summaries[0]['message']) == case.startswith('cut_prom'), root
            assert '残っている可能性' in summaries[0]['message'] and '調査が必要' in summaries[0]['message'], root
        return
    trace = assert_routing(root)
    assert [call['side'] for call in calls if call['program'] == 'sensor' and call['args'] == ['-s']] == [
        'controller', 'monnie'], root
    assert result.returncode == (2 if case in ['prom_prepare_failure', 'prom_version_inconsistent'] else 0), root
    results = summaries[0]['results']
    assert len(results) == 5, root
    for row in results[:4]:
        assert row['outcome'] == ('applied' if case == 'apply' else 'no_update'), (root, row)
    assert results[-1]['outcome'] == ('stopped' if case in ['prom_prepare_failure', 'prom_version_inconsistent'] else 'no_update'), root
    for call in calls:
        controller = call['program'] == 'sensor' and call['args'][0] in ['running', 'recent-failed', 'notify']
        if call['program'] == 'sensor' and call['args'] == ['-s']:
            continue
        assert call['side'] == ('controller' if controller else 'monnie'), call
    for row in trace:
        if row['task'].startswith('Recovery mute |') or row['task'] == 'Record notification at the controller boundary':
            assert row['connection'] == 'local', row
        elif row['role'] in ['monnie_package_update', 'prometheus_update_check', 'common_grafana_log_check'] and row['action'] in [
                'ansible.builtin.command', 'ansible.builtin.file', 'ansible.builtin.stat', 'ansible.builtin.copy',
                'ansible.builtin.uri', 'ansible.builtin.slurp', 'ansible.builtin.find']:
            assert row['connection'] == 'marked_remote', row
    assert not (root / 'shared-lock').exists() and not (root / 'prom-lock').exists(), root
    if case == 'apply':
        assert sum(row['task'].startswith('Recovery mute |') for row in trace) == 12, root
        assert (root / 'mute/monnie.json').exists(), root
        assert any(row['role'] == 'common_grafana_log_check' for row in trace), root
        for product, (_, target) in VERSIONS.items():
            assert json.loads((root / 'products' / product / 'machine.json').read_text())['version'] == target, root
    if case == 'prom_prepare_failure':
        assert any('- host: monnie' in notice['message'] for notice in notices if notice['title'].startswith('[prometheus_update_check]')), root
        for task in ['Acquire exclusive Prometheus transaction lock', 'Release exclusive Prometheus transaction lock']:
            assert any(row['task'] == task and row['connection'] == 'marked_remote' for row in trace), root
    if case == 'prom_version_inconsistent':
        assert '調査が必要' in summaries[0]['message'], root
        assert any('version_inconsistent' in notice['title'] and '3.13.0' in notice['message'] for notice in notices), root
        assert not any(row['task'] == 'Acquire exclusive Prometheus transaction lock' for row in trace), root


if __name__ == '__main__':
    work = Path(tempfile.mkdtemp(prefix='weekly-real-roles-'))
    print(work, flush=True)
    failures = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(run, case, work): case for case in sys.argv[1:] or CASES}
        for future in as_completed(futures):
            try:
                future.result()
                print('PASS', futures[future], flush=True)
            except Exception as error:
                failures.append(futures[future])
                print('FAIL', futures[future], repr(error), flush=True)
    raise SystemExit(bool(failures))
