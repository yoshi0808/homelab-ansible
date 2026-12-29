#!/usr/bin/python3
"""Run the real three-play orchestrator with local query, role and notification fixtures."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import yaml

from weekly_fixture import assert_routing, environment, rows

REPO = Path(__file__).resolve().parents[3]
CASES = ['none', 'applied', 'recovered', 'restore_failed', 'timeout', 'old_state', 'prom_collection',
         'prom_recovered', 'prom_lock_left', 'prom_upgraded', 'prom_track', 'prom_mismatch', 'prom_unknown', 'lock_busy', 'proxmox', 'failed24h', 'monthly', 'query_failure', 'full200', 'malformed',
         'before_stop', 'before_continue', 'monthly_after_lock', 'release_failure', 'unreachable', 'acquisition_unreachable', 'monthly_release_failure', 'check', 'grafana_recovered', 'grafana_zero',
         'wrong_target', 'hostname_failure', 'role_wrong_target', 'role_hostname_failure', 'role_unreachable',
         'check_wrong_target', 'check_unreachable', 'service_failure', 'controller_wrong']


def run(case, work):
    root = work / case
    root.mkdir()
    (root / 'playbooks').mkdir()
    role = root / 'roles/monnie_package_update'
    shutil.copytree(REPO / 'roles/monnie_package_update', role, ignore=shutil.ignore_patterns('tests', '__pycache__'))
    shutil.copyfile(REPO / 'playbooks/monitoring_weekly_update.yml', root / 'playbooks/monitoring_weekly_update.yml')
    # Stubs replace only the external product engine; the orchestrator task graph is unchanged.
    (role / 'tasks/main.yml').write_text('''---
- name: Execute apt role fixture through the applied transport
  ansible.builtin.command:
    argv: ["{{ monnie_package_update_systemctl }}", is-active, fixture-apt]
  changed_when: false
- name: Assert weekly apt individual notifications are disabled
  ansible.builtin.assert:
    that: not monnie_package_update_notify
- name: Produce fixture product result
  ansible.builtin.set_fact:
    monnie_package_update_run_result:
      transaction_id: "{{ 'old-id' if fixture_case == 'old_state' else monnie_package_update_run_id }}"
      outcome: "{{ 'rolled_back_verified' if fixture_case == 'grafana_recovered' and monnie_package_update_weekly_product == 'grafana' else 'failed_before_apply' if fixture_case in ['before_stop', 'before_continue'] and monnie_package_update_weekly_product == 'unpoller' else 'applied' if fixture_case == 'applied' and monnie_package_update_weekly_product == 'unpoller' else 'rolled_back_verified' if fixture_case == 'recovered' and monnie_package_update_weekly_product == 'unpoller' else 'stopped' if fixture_case in ['restore_failed', 'timeout'] else 'no_update' }}"
      phase: "{{ 'aborted' if fixture_case in ['before_stop', 'before_continue'] and monnie_package_update_weekly_product == 'unpoller' else 'apply_started' if fixture_case in ['timeout', 'restore_failed'] else 'rolled_back' if fixture_case in ['recovered', 'grafana_recovered'] else 'verified' }}"
      grafana_log_checks: "{{ [{'verification': 'update', 'summary': {'count': 1, 'groups': [{'logger': ['provisioning.dashboard'], 'level': ['error'], 'count': 1}]}}, {'verification': 'rollback', 'summary': {'count': 0, 'groups': []}}] if fixture_case == 'grafana_recovered' and monnie_package_update_weekly_product == 'grafana' else [{'verification': 'update', 'summary': {'count': 0, 'groups': []}}] if fixture_case == 'grafana_zero' and monnie_package_update_weekly_product == 'grafana' else [] }}"
      outside_series: ["99.99.0"]
      keep_lock: "{{ fixture_case in ['restore_failed', 'timeout'] }}"
- name: Make shared lock release fail at the filesystem boundary
  ansible.builtin.command:
    argv: [chmod, '0555', "{{ fixture_root }}/locks"]
  changed_when: true
  when: fixture_case == 'release_failure'
- name: Fail after a verified automatic rollback as the real role does
  ansible.builtin.fail:
    msg: fixture recovery
  when: (fixture_case == 'recovered' and monnie_package_update_weekly_product == 'unpoller') or (fixture_case == 'grafana_recovered' and monnie_package_update_weekly_product == 'grafana')
''')
    prom = root / 'roles/prometheus_update_check/tasks'
    prom.mkdir(parents=True)
    (prom / 'main.yml').write_text('''---
- name: Execute Prometheus role fixture through the applied transport
  ansible.builtin.command:
    argv: ["{{ monnie_package_update_systemctl }}", is-active, fixture-prometheus]
  changed_when: false
- name: Produce fixture Prometheus status
  ansible.builtin.set_fact:
    prometheus_update_check_status: "{{ {'prom_collection': 'collection_failed', 'prom_recovered': 'upgrade_failed', 'prom_lock_left': 'upgrade_failed', 'prom_upgraded': 'upgraded', 'prom_track': 'track_not_found', 'prom_mismatch': 'track_installed_mismatch', 'prom_unknown': 'unexpected'}.get(fixture_case, 'up_to_date') }}"
    prometheus_update_check_automatic_rollback_state: "{{ 'succeeded' if fixture_case in ['prom_recovered', 'prom_lock_left'] else 'unknown' }}"
- name: Keep fixture Prometheus lock after incomplete recovery
  ansible.builtin.file:
    path: "{{ monnie_package_update_weekly_update_prometheus_lock }}"
    state: directory
    mode: '0700'
  when: fixture_case == 'prom_lock_left'
- name: Preserve original role failure behavior on automatic recovery
  ansible.builtin.fail:
    msg: fixture Prometheus recovery
  when: fixture_case in ['prom_recovered', 'prom_lock_left', 'prom_track', 'prom_mismatch']
''')
    notify = root / 'notify.yml'
    notify.write_text('''---
- name: Save fixture summary without contacting Slack
  ansible.builtin.copy:
    dest: "{{ fixture_root }}/summary.json"
    content: "{{ monnie_package_update_weekly_results | to_json }}"
    mode: '0600'
  when: not ansible_check_mode
- name: Save rendered summary
  ansible.builtin.copy:
    dest: "{{ fixture_root }}/summary.txt"
    content: "{{ slack_message }}"
    mode: '0600'
  when: not ansible_check_mode
- name: Show fixture check summary
  ansible.builtin.debug:
    msg: "{{ slack_message }}"
''')
    sensor = root / 'sensor'
    sensor.write_text('''#!/usr/bin/python3
import json, os, sys
from pathlib import Path
from datetime import datetime, timezone
root = Path(os.environ['WEEKLY_FIXTURE'])
case = root.name
args = sys.argv[1:]
side = os.environ.get('MONNIE_FIXTURE_SIDE', 'controller')
with (root / 'commands.jsonl').open('a') as stream:
 stream.write(json.dumps({'side': side, 'args': args}) + '\\n')
if args == ['-s']:
 if side == 'controller': print('wrong-fixture' if case == 'controller_wrong' else 'quory')
 else:
  counter = root / 'hostname-count'
  n = int(counter.read_text()) + 1 if counter.exists() else 1
  counter.write_text(str(n))
  if case in ['hostname_failure', 'role_hostname_failure']: sys.exit(1)
  print('other-fixture' if case in ['wrong_target', 'check_wrong_target'] or case == 'role_wrong_target' else 'monnie')
elif args[0] == 'is-active':
 print('inactive' if case == 'service_failure' else 'active')
 if case == 'service_failure': sys.exit(3)
else:
 counter = root / 'query-count'
 n = int(counter.read_text()) + 1 if counter.exists() else 1
 counter.write_text(str(n))
 if case == 'query_failure': sys.exit(1)
 if case == 'full200':
  print('\\n'.join(f'{i}|other|playbooks/other.yml|running|' for i in range(200)))
 elif case == 'malformed': print('unreadable row')
 elif args[0] == 'running' and (case in ['proxmox','monthly'] or case in ['monthly_after_lock', 'monthly_release_failure'] and n > 2):
  play = 'proxmox_patch_weekly_full' if case == 'proxmox' else 'ubuntu_vm_full_upgrade'
  if case == 'monthly_release_failure': (root / 'locks').chmod(0o555)
  print(f'1|patch|playbooks/{play}.yml|waiting|')
 elif case == 'failed24h' and args[0] == 'recent-failed':
  print('1|patch|playbooks/proxmox_patch_weekly_full.yml|error|' + datetime.now(timezone.utc).isoformat())
''')
    sensor.chmod(0o755)
    (root / 'locks').mkdir()
    if case == 'lock_busy':
        (root / 'locks/shared').mkdir()
    variables = {'fixture_case': case, 'fixture_root': str(root), 'ansible_become': False,
                 'monnie_package_update_weekly_update_query': str(sensor), 'monnie_package_update_weekly_update_hostname': str(sensor),
                 'monnie_package_update_systemctl': str(sensor), 'monnie_package_update_lock_dir': str(root / 'locks/shared'),
                 'monnie_package_update_weekly_update_prometheus_lock': str(root / 'prom-lock'),
                 'monnie_package_update_weekly_update_notify_tasks': str(notify)}
    if case == 'before_stop':
        variables['monnie_package_update_weekly_update_continue_before_apply'] = False
    (root / 'vars.json').write_text(json.dumps(variables))
    inventory = {'all': {'hosts': {'localhost': {'ansible_connection': 'local'}, 'monnie': {}}}}
    if case == 'acquisition_unreachable':
        inventory['all']['hosts']['unreachable-fixture'] = {}
    (root / 'inventory.yml').write_text(yaml.safe_dump(inventory))
    env = {**environment(root), 'ANSIBLE_FILTER_PLUGINS': str(role / 'filter_plugins'),
           'ANSIBLE_ROLES_PATH': str(root / 'roles'), 'ANSIBLE_PIPELINING': 'true'}
    args = ['ansible-playbook', '-i', str(root / 'inventory.yml'), str(root / 'playbooks/monitoring_weekly_update.yml'),
            '-e', '@' + str(root / 'vars.json')]
    if case.startswith('check'): args.append('--check')
    try:
        result = subprocess.run(args, env=env, text=True, capture_output=True, timeout=150)
    finally:
        (root / 'locks').chmod(0o755)
    (root / 'ansible.log').write_text(result.stdout + result.stderr)
    trace = assert_routing(root)
    for call in rows(root, 'commands.jsonl'):
        expected = 'monnie' if call['args'][0] == 'is-active' else 'controller' if call['args'][0] != '-s' else call['side']
        assert call['side'] == expected, call
    preflight_failure = case in ['wrong_target', 'hostname_failure', 'role_wrong_target', 'role_hostname_failure', 'role_unreachable', 'unreachable']
    if preflight_failure:
        assert not (root / 'locks/shared').exists() and not (root / 'prom-lock').exists(), root
        assert not any(row['task'].startswith(('Produce fixture', 'Acquire shared')) for row in trace), root
        assert sum(row['task'] == 'Save fixture summary without contacting Slack' for row in trace) == 1, root
        assert trace[-1]['status'] == 'failed' and trace[-1]['task'].startswith('Fail after summary'), root
        assert ('接続が切れ' if case in ['unreachable', 'role_unreachable'] else '委譲先のホスト名をmonnieと確認できない') in (root / 'summary.txt').read_text(), root
    if case.startswith('check'):
        assert result.returncode == (0 if case == 'check' else 4 if case == 'check_unreachable' else 2) and not (root / 'summary.json').exists(), root
        assert not (root / 'locks/shared').exists() and not (root / 'prom-lock').exists(), root
        if case != 'check':
            assert not any(row['task'].startswith(('Produce fixture', 'Acquire shared')) for row in trace), root
            assert sum(row['task'] == 'Show fixture check summary' for row in trace) == 1, root
            assert trace[-1]['status'] == 'failed' and trace[-1]['task'].startswith('Fail after summary'), root
            assert ('接続が切れ' if case == 'check_unreachable' else '委譲先のホスト名をmonnieと確認できない') in result.stdout, root
        return
    results = json.loads((root / 'summary.json').read_text())
    assert len(results) == 5, root
    assert result.returncode == (0 if case in ['none', 'applied', 'prom_upgraded', 'grafana_zero'] else 4 if case in ['unreachable', 'role_unreachable', 'acquisition_unreachable'] else 2), root
    if case == 'none': assert all(r['outcome'] == 'no_update' for r in results), root
    if case == 'applied': assert results[0]['outcome'] == 'applied', root
    if case in ['before_stop', 'before_continue']:
        assert results[0]['outcome'] == 'failed_before_apply', root
        assert results[1]['outcome'] == ('no_update' if case == 'before_continue' else 'skipped'), root
    if case == 'recovered': assert results[0]['outcome'] == 'rolled_back_verified' and results[1]['outcome'] == 'no_update', root
    if case == 'grafana_recovered':
        grafana = next(row for row in results if row['product'] == 'grafana')
        assert grafana['outcome'] == 'rolled_back_verified', root
        assert all('Grafana provisioning:' not in row['reason'] for row in results if row['product'] != 'grafana'), root
        assert 'provisioning.dashboard' in grafana['reason'] and 'rollback' in grafana['reason'], root
        assert results[-1]['outcome'] == 'no_update', root
    if case in ['restore_failed', 'timeout', 'release_failure', 'monthly_release_failure', 'old_state']:
        assert results[0]['outcome'] == 'stopped' and all(r['outcome'] == 'skipped' for r in results[1:]), root
    if case in ['prom_collection', 'prom_lock_left', 'prom_track', 'prom_mismatch', 'prom_unknown']: assert results[-1]['outcome'] == 'stopped', root
    if case == 'prom_recovered': assert results[-1]['outcome'] == 'rolled_back_verified', root
    if case in ['proxmox', 'monthly', 'failed24h', 'query_failure', 'full200', 'malformed', 'service_failure', 'controller_wrong'] or preflight_failure:
        assert all(r['outcome'] == 'skipped' for r in results), root
    if case == 'prom_upgraded': assert results[-1]['outcome'] == 'applied', root
    if case == 'prom_lock_left': assert (root / 'prom-lock').exists() and (root / 'locks/shared').exists(), root
    if case == 'lock_busy':
        assert results[0]['outcome'] == 'skipped' and all(r['outcome'] == 'skipped' for r in results), root
    text = (root / 'summary.txt').read_text()
    if case == 'grafana_zero':
        assert 'Grafana provisioning:' not in text, root
        assert all('Grafana provisioning:' not in row['reason'] for row in results), root
    if case == 'grafana_recovered':
        assert 'provisioning.dashboard' in text and 'error' in text and 'rollback' in text, root
    assert '系列外' not in text and 'outside_series' not in text and '99.99.0' not in text
    if case in ['service_failure', 'controller_wrong', 'query_failure']:
        assert ('サービス' if case == 'service_failure' else '制御側') in text, root
        assert 'ホスト名をmonnie' not in text, root
        assert not (root / 'locks/shared').exists(), root
    if case == 'controller_wrong':
        assert not rows(root, 'transport.jsonl'), root
        assert all(call['side'] == 'controller' for call in rows(root, 'commands.jsonl')), root
    expected_notice = case in ['restore_failed', 'timeout', 'release_failure', 'monthly_release_failure', 'prom_lock_left', 'acquisition_unreachable']
    assert ('共有lock:' in text) == expected_notice, root
    assert ('Prometheus専用lock:' in text) == (case == 'prom_lock_left'), root
    if case == 'acquisition_unreachable':
        assert results[0]['outcome'] == 'stopped' and not results[0]['lock_released'], root
        assert '残っている可能性' in text, root
    if case == 'lock_busy':
        assert not results[0]['lock_acquired'] and results[0]['lock_released'], root
        assert all(row['outcome'] == 'skipped' for row in results), root
    if case in ['release_failure', 'monthly_release_failure']:
        assert results[0]['lock_acquired'] and not results[0]['lock_released'], root
        assert results[0]['reason'] == '取得した共有lockを解放できないため停止しました。状態の調査が必要です。', root
        assert '見送り' not in results[0]['reason'], root
    for index, row in enumerate(results):
        if row['outcome'] == 'skipped':
            assert row['reason'] and '失敗' not in row['reason'] and 'Require' not in row['reason'], row
            if index > 0:
                assert row['reason'] == '先行製品または前提確認の結果により見送りました。', row
    if case in ['restore_failed', 'timeout', 'release_failure', 'monthly_release_failure']:
        assert (root / 'locks/shared').exists(), root
    if case == 'lock_busy':
        assert results[0]['reason'] == '共有lockを取得できないため見送りました。', root
    if case == 'monthly_after_lock':
        assert results[0]['reason'] == 'lock取得後の前提再確認が通らないため見送りました。', root
        assert results[0]['outcome'] == 'skipped' and not (root / 'locks/shared').exists(), root


if __name__ == '__main__':
    work = Path(tempfile.mkdtemp(prefix='monitoring-weekly-'))
    print(work, flush=True)
    cases = sys.argv[1:] or CASES
    errors = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(run, case, work): case for case in cases}
        for f in as_completed(futures):
            try:
                f.result()
                print('PASS', futures[f], flush=True)
            except Exception as e:
                errors.append(futures[f])
                print('FAIL', futures[f], repr(e), flush=True)
    print(len(cases)-len(errors), '/', len(cases), flush=True)
    raise SystemExit(bool(errors))
