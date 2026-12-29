#!/usr/bin/python3
"""Execute actual Ansible paths using only local fixture commands and /tmp.

Usage: python3 roles/monnie_package_update/tests/run-tests.py [scenario ...]
Logs and generated decoy projects stay in the printed /tmp directory.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import yaml

from grafana_logs import PRIVATE_BODY

REPO = Path(__file__).resolve().parents[3]
TESTS = Path(__file__).resolve().parent
SCENARIOS = {
    'success': {},
    'before_restore_safe': {'copy_failure': True, 'capture_failure': True},
    'before_restore_unsafe': {'copy_failure': True, 'start_failure': True, 'capture_failure': True},
    'copy_failure': {'copy_failure': True},
    'stop_failure': {'stop_failure': True},
    'download_failure': {'download_failure': True},
    'apt_timeout': {'apt_timeout': 124},
    'apt_sigkill': {'apt_timeout': 137},
    'apt_failure': {'apt_rc': 100},
    'audit_dirty': {'audit_dirty': True},
    'auto_rollback': {'health_new_fail': True},
    'restart_rollback': {'restart_failure': True},
    'provision_rollback': {'provision_failure': True},
    'journal_recovery': {'provision_failure': True, 'provision_old_failure': True, 'journal_recovery': True},
    'journal_next_product': {'provision_failure': True, 'next_product': True},
    'rollback_failure': {'health_new_fail': True, 'rollback_fail': True},
    'rollback_timeout': {'health_new_fail': True, 'rollback_timeout': 124},
    'rollback_health_failure': {'health_new_fail': True, 'health_old_fail': True},
    'interrupted': {'phase': 'apply_started'},
    'inspect_interrupted': {'phase': 'apply_started', 'operation': 'inspect'},
    'lock_busy': {'lock_busy': True},
    'inspect_lock_busy': {'lock_busy': True, 'operation': 'inspect'},
    'inspect_latest': {'current': '13.3.10', 'operation': 'inspect'},
    'cross_series': {'version': '13.4.1'},
    'not_available': {'version': '99.0.0'},
    'downgrade': {'version': '13.3.2', 'current': '13.3.10'},
    'held': {'held': True},
    'collateral': {'collateral': True},
    'removal': {'removal': True},
    'empty_index': {'versions': []},
    'alloy_redirect': {'product': 'alloy', 'current': '1.22.0-1', 'versions': ['1.22.1-1', '1.22.0-1'], 'http_status': 301},
    'zero_timeout': {'timeout': 0},
    'short_mute': {'mute': 1},
    'check': {'check': True},
    'check_inspect': {'check': True, 'operation': 'inspect'},
    'loki': {'product': 'loki', 'current': '3.7.9', 'versions': ['3.7.10', '3.7.9', '3.8.0', '4.0.0']},
    'alloy': {'product': 'alloy', 'current': '1.22.0-1', 'versions': ['1.22.1-1', '1.23.0-1', '1.22.0-2', '2.0.0-1']},
    'debian_revision': {'product': 'alloy', 'current': '1.22.1-1', 'versions': ['1.22.1-2', '1.22.1-10', '2.0.0-1']},
    'epoch': {'product': 'alloy', 'current': '1:1.22.1-1', 'versions': ['1:1.22.1-2', '2:1.22.1-1', '3:2.0.0-1']},
    'prerelease': {'product': 'alloy', 'current': '1.22.1~rc1-1', 'versions': ['1.22.1-1', '1.22.2~rc1-1', '2.0.0-1']},
    'unpoller': {'product': 'unpoller', 'current': '5.12.0', 'versions': ['5.14.0', '6.0.0', '5.12.0']},
    'loki_missing_marker': {'product': 'loki', 'current': '3.7.9', 'versions': ['3.7.10', '3.7.9'], 'missing_marker': True},
    'unpoller_target_missing': {'product': 'unpoller', 'current': '5.12.0', 'versions': ['5.14.0', '5.12.0'], 'missing_target': True},
    'second_update': {'second_update': True},
    'manual_rollback': {'manual': True},
    'manual_check': {'manual': True, 'rollback_check': True},
    'wrong_db_generation': {'manual': True, 'wrong_generation': True},
}
for phase in ['verified', 'applied', 'apply_started', 'rollback_started', 'aborted', 'rolled_back', 'started', 'backed_up', 'service_stopped', 'absent']:
    SCENARIOS['rollback_from_' + phase] = {'manual': True, 'restore_phase': phase}
for phase in ['applied', 'apply_started', 'rollback_started']:
    SCENARIOS['rollback_interrupted_old_' + phase] = {'manual': True, 'restore_phase': phase, 'old_current': True}
SCENARIOS.update({
    'rollback_stale_target': {'manual': True, 'stale_target': True},
    'rollback_version_rejected': {'manual': True, 'rollback_version': '13.3.2'},
    'reverse_download_missing': {'manual': True, 'reverse_download_failure': True},
    'excessive_health': {'attempts': 12},
    'excessive_budget': {'timeout': 4000},
    'excessive_mute': {'mute': 121},
    'minor_started': {'phase': 'started'},
    'minor_interrupted_third_version': {'manual': True, 'restore_phase': 'apply_started', 'stale_target': True},
    'weekly_none': {'current': '13.3.10', 'if_available': True},
    'weekly_apply': {'if_available': True, 'caller_lock': True},
    'default_mute': {'default_mute': True},
})
for product, current, target in [('loki', '3.7.11', '3.8.2'), ('alloy', '1.22.1-1', '1.23.0-1'), ('unpoller', '5.12.0', '5.14.0')]:
    SCENARIOS['manual_' + product] = {'manual': True, 'product': product, 'current': current, 'versions': [current, target]}

# The real role's weekly inputs share the same selector and health/recovery tasks.
for product, current, target, major in [('loki', '3.7.11', '3.8.2', '4.0.0'),
                                         ('alloy', '1.22.1-1', '1.23.0-1', '2.0.0-1'),
                                         ('grafana', '13.3.2', '13.3.4', '13.4.1')]:
    SCENARIOS['weekly_series_' + product] = {
        'product': product, 'current': current, 'versions': [major, target, current],
        'expected_version': target, 'if_available': True, 'caller_lock': True}
    if product != 'grafana':
        SCENARIOS['major_only_' + product] = {
            'product': product, 'current': current, 'versions': [major, current],
            'if_available': True, 'no_update': True}
        SCENARIOS['minor_recovery_' + product] = {
            'product': product, 'current': current, 'versions': [major, target, current],
            'health_new_fail': True, 'auto_minor': True}



def execute(name, settings, workspace):
    root = workspace / name
    root.mkdir()
    (root / 'bin').mkdir()
    (root / 'playbooks').mkdir()
    (root / 'roles').symlink_to(REPO / 'roles')
    product = settings.get('product', 'grafana')
    config = {'product': product, 'current': '13.3.2',
              'versions': ['13.4.1', '13.3.4', '13.3.10', '13.3.2'], **settings}
    (root / 'config.json').write_text(json.dumps(config))
    (root / 'machine.json').write_text(json.dumps({'version': config['current'], 'active': True}))
    (root / 'grafana.db').write_text('db-' + config['current'])
    commands = ['apt-get', 'apt-cache', 'apt-mark', 'dpkg', 'dpkg-query', 'dpkg-deb',
                'systemctl', 'curl', 'logger', 'journalctl', 'cp', 'ss', 'date']
    for command in commands:
        (root / 'bin' / command).symlink_to(TESTS / 'stub.py')
    variables = {
        'monnie_package_update_product': product,
        'monnie_package_update_operation': settings.get('operation', 'update'),
        'monnie_package_update_version': settings.get('version', ''),
        'monnie_package_update_state_dir': str(root / 'state'),
        'monnie_package_update_lock_dir': str(root / 'lock'),
        'monnie_package_update_grafana_db': str(root / 'grafana.db'),
        'monnie_package_update_health_attempts': settings.get('attempts', 2),
        'monnie_package_update_health_delay_seconds': 1,
        'monnie_package_update_mute_tasks': str(TESTS / 'mute.yml'),
        'skip_notifications': True,
        'monnie_package_update_if_available': settings.get('if_available', False),
        'monnie_package_update_notify': not settings.get('if_available', False),
        'monnie_package_update_lock_held_by_caller': settings.get('caller_lock', False),
        'ansible_become': False,
    }
    for command in commands:
        variables['monnie_package_update_' + command.replace('-', '_')] = str(root / 'bin' / command)
    for key, path in [('grafana_health', 'api/health'), ('loki_buildinfo', 'buildinfo'),
                      ('loki_query', 'query_range'), ('alloy_ready', '-/ready'),
                      ('prometheus_targets', 'targets')]:
        variables[f'monnie_package_update_{key}_url'] = 'http://fixture.invalid/' + path
    if settings.get('default_mute'):
        variables.pop('monnie_package_update_health_attempts')
        variables.pop('monnie_package_update_health_delay_seconds')
    if 'timeout' in settings:
        variables['monnie_package_update_apply_timeout_seconds'] = settings['timeout']
    if 'mute' in settings:
        variables['monnie_package_update_mute_minutes'] = settings['mute']
    if settings.get('phase'):
        (root / 'state').mkdir()
        (root / 'state' / f'{product}.json').write_text(json.dumps({
            'product': product, 'phase': settings['phase'],
            'transaction_id': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'}))
    if settings.get('caller_lock'):
        (root / 'lock').mkdir()
    if settings.get('lock_busy'):
        (root / 'lock').mkdir()
    inventory = root / 'inventory.yml'
    inventory.write_text(yaml.safe_dump({'all': {'hosts': {'fixture': {
        'ansible_connection': 'local', 'ansible_python_interpreter': '/usr/bin/python3'}}}}))
    playbook = root / 'playbooks' / 'fixture.yml'
    playbook.write_text(yaml.safe_dump([{'name': 'Local package fixture', 'hosts': 'fixture',
                                       'gather_facts': False, 'vars': variables,
                                       'roles': ['monnie_package_update'],
                                       'tasks': ([{'name': 'Save actual invocation contract', 'ansible.builtin.copy': {
                                           'content': '{{ monnie_package_update_run_result | to_json }}',
                                           'dest': str(root / 'run-result.json'), 'mode': '0600'}}] if settings.get('if_available') else [])}], sort_keys=False))
    if settings.get('capture_failure'):
        data = yaml.safe_load(playbook.read_text())
        data[0]['roles'] = []
        data[0]['tasks'] = [{'name': 'Exercise failure contract', 'block': [
            {'name': 'Run real role', 'ansible.builtin.include_role': {'name': 'monnie_package_update'}}],
            'always': [{'name': 'Save failure contract', 'ansible.builtin.copy': {
                'content': '{{ monnie_package_update_run_result | to_json }}',
                'dest': str(root / 'failure-contract.json'), 'mode': '0600'}}]}]
        playbook.write_text(yaml.safe_dump(data, sort_keys=False))
    if settings.get('next_product'):
        # Two invocations on the same host/play exercise set_fact lifetime, as
        # the weekly engine does. Use real roles and only local fixture commands.
        next_config = {'product': 'alloy', 'current': '1.0.0', 'versions': ['1.0.1', '1.0.0']}
        data = yaml.safe_load(playbook.read_text())
        data[0]['roles'] = []
        data[0]['tasks'] = [
            {'name': 'Recover first product', 'block': [
                {'name': 'Run Grafana engine', 'ansible.builtin.include_role': {'name': 'monnie_package_update'}}],
             'rescue': [{'name': 'Require verified recovery', 'ansible.builtin.assert': {
                 'that': 'monnie_package_update_run_result.outcome == "rolled_back_verified"'}}]},
            {'name': 'Save first result', 'ansible.builtin.copy': {
                'content': '{{ monnie_package_update_run_result | to_json }}',
                'dest': str(root / 'first-result.json'), 'mode': '0600'}},
            {'name': 'Select next fixture product', 'ansible.builtin.copy': {
                'content': json.dumps(next_config), 'dest': str(root / 'config.json'), 'mode': '0600'}},
            {'name': 'Select next fixture machine', 'ansible.builtin.copy': {
                'content': json.dumps({'version': '1.0.0', 'active': True}),
                'dest': str(root / 'machine.json'), 'mode': '0600'}},
            {'name': 'Run next product engine', 'ansible.builtin.include_role': {'name': 'monnie_package_update'},
             'vars': {'monnie_package_update_product': 'alloy'}},
            {'name': 'Save next result', 'ansible.builtin.copy': {
                'content': '{{ monnie_package_update_run_result | to_json }}',
                'dest': str(root / 'next-result.json'), 'mode': '0600'}},
        ]
        playbook.write_text(yaml.safe_dump(data, sort_keys=False))
    env = {**os.environ, 'MONNIE_FIXTURE_ROOT': str(root), 'ANSIBLE_NOCOLOR': '1',
           'ANSIBLE_LOCAL_TEMP': str(root / 'ansible-local'),
           'ANSIBLE_REMOTE_TEMP': str(root / 'ansible-remote'), 'ANSIBLE_PIPELINING': 'true'}
    command = ['ansible-playbook', '-i', str(inventory), str(playbook)]
    if settings.get('check'):
        command.append('--check')
    proc = subprocess.run(command, env=env, capture_output=True, text=True, timeout=240)
    (root / 'ansible.log').write_text(proc.stdout + proc.stderr)
    assert PRIVATE_BODY not in proc.stdout + proc.stderr, root / 'ansible.log'
    if settings.get('next_product'):
        assert proc.returncode == 0, root / 'ansible.log'
        first = json.loads((root / 'first-result.json').read_text())
        following = json.loads((root / 'next-result.json').read_text())
        assert first['grafana_log_checks'][0]['summary']['count'] == 1
        assert following['grafana_log_checks'] == [] and following['phase'] == 'verified', following
        following_output = proc.stdout.split('TASK [Run next product engine]')[1]
        assert 'Grafana provisioning:' not in following_output and 'provisioning.dashboard' not in following_output
        return name
    calls = [json.loads(line) for line in (root / 'calls.jsonl').read_text().splitlines()] if (root / 'calls.jsonl').exists() else []
    installed = json.loads((root / 'machine.json').read_text())
    state_path = root / 'state' / f'{product}.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    installs = [call for call in calls if call['program'] == 'apt-get' and 'install' in call['args'] and '-s' not in call['args']]
    service_calls = [call['args'][0] for call in calls if call['program'] == 'systemctl']
    snapshot = lambda: {str(p.relative_to(root / 'state')): p.read_bytes()
                        for p in (root / 'state').rglob('*') if p.is_file()}
    expected_phase = None
    expected_rc = 2
    if name in ['success', 'cross_series', 'loki', 'alloy', 'unpoller', 'debian_revision', 'epoch', 'prerelease'] or settings.get('manual') or settings.get('second_update') or settings.get('default_mute') or name == 'weekly_apply' or settings.get('expected_version'):
        expected_phase, expected_rc = 'verified', 0
    elif name in ['copy_failure', 'stop_failure', 'download_failure']:
        expected_phase = 'aborted'
        assert not installs
        assert installed['active'], service_calls
        if name != 'download_failure':
            assert service_calls[-3:] == ['start', 'is-active', 'is-active'], service_calls
    elif name in ['apt_timeout', 'apt_sigkill', 'apt_failure', 'audit_dirty']:
        expected_phase = 'apply_started'
        assert len(installs) == 1
        assert installed['active'] == (name == 'apt_failure')
        if name != 'apt_failure':
            assert 'grafana-serverは停止中' in proc.stdout
            assert str(root / 'lock') in proc.stdout and '状態を確かめてから人が消す' in proc.stdout
    elif name in ['auto_rollback', 'restart_rollback', 'provision_rollback'] or settings.get('auto_minor'):
        expected_phase = 'rolled_back'
        assert len(installs) == 2
        assert installed['version'] == config['current'] and installed['active']
        assert (root / 'grafana.db').read_text() == 'db-' + config['current']
    elif name in ['journal_recovery', 'rollback_failure', 'rollback_timeout', 'rollback_health_failure', 'loki_missing_marker', 'unpoller_target_missing', 'alloy_redirect']:
        expected_phase = 'rollback_started'
        assert len(installs) == 2
        if name == 'rollback_failure':
            assert installed['active'] and service_calls[-2:] == ['start', 'is-active']
    elif settings.get('no_update') or settings.get('check') or name in ['inspect_latest', 'inspect_interrupted', 'weekly_none']:
        expected_rc = 0
        assert not installs
        assert not service_calls
        assert not (root / 'mute').exists()
        if settings.get('check'):
            assert not state_path.exists()
            assert not any(c['program'] == 'apt-get' and c['args'][0] == 'update' for c in calls)
    if name in ['zero_timeout', 'short_mute', 'excessive_budget', 'excessive_health', 'excessive_mute']:
        assert not calls and not state_path.exists() and not (root / 'mute').exists()
    if settings.get('capture_failure'):
        contract = json.loads((root / 'failure-contract.json').read_text())
        assert state['phase'] == 'aborted' and not installs
        assert contract['outcome'] == ('stopped' if settings.get('start_failure') else 'failed_before_apply'), contract
        assert installed['active'] == (not settings.get('start_failure'))
    if name == 'minor_started':
        assert not calls and '人が調べる' in proc.stdout and 'サービスが起動しているか' in proc.stdout
    if name == 'interrupted':
        assert not calls, calls
        expected_phase = 'apply_started'
    if name in ['lock_busy', 'inspect_lock_busy']:
        assert str(root / 'lock') in proc.stdout and '状態を確かめてから人が消す' in proc.stdout
        assert not calls, calls
    if expected_phase:
        assert state.get('phase') == expected_phase, (state, root)
    assert proc.returncode == expected_rc, (proc.returncode, root / 'ansible.log')
    keep_lock = settings.get('caller_lock') or name in ['apt_timeout', 'apt_sigkill', 'audit_dirty', 'rollback_timeout', 'lock_busy', 'inspect_lock_busy']
    assert (root / 'lock').exists() == keep_lock, (name, root)
    if expected_phase == 'verified':
        assert installs and installed['active']
        expected_version = {'cross_series': '13.4.1', 'alloy': '1.23.0-1', 'loki': '3.8.0',
                            'unpoller': '5.14.0', 'debian_revision': '1.22.1-10',
                            'epoch': '2:1.22.1-1', 'prerelease': '1.22.2~rc1-1'}.get(name, settings['versions'][1] if name.startswith('manual_') and 'versions' in settings else '13.3.10')
        expected_version = settings.get('expected_version', expected_version)
        assert installed['version'] == expected_version, installed
    if name == 'inspect_latest':
        assert '13.4.1' in proc.stdout and 'no_update_in_series' in proc.stdout
    if not settings.get('provision_failure'):
        assert 'Grafana provisioning:' not in proc.stdout, root / 'ansible.log'
    if settings.get('provision_failure'):
        # Check the failing assertion, notification body, and final failure
        # separately. The new-version summary must survive a successful restore.
        markers = ['TASK [monnie_package_update : Require no provisioning errors in the post-restart journal]',
                   'TASK [monnie_package_update : [suppressed] Show notification instead of sending]',
                   'TASK [monnie_package_update : Preserve unsuccessful result after notification]']
        for marker in markers:
            section = proc.stdout.split(marker)[1].split('\nTASK [')[0]
            assert 'provisioning.dashboard' in section and 'error' in section and 'count' in section, (marker, root)
        assert '"verification": "update"' in proc.stdout.replace('\\"', '"'), root
        if settings.get('journal_recovery'):
            assert 'provisioning.stub' in proc.stdout and 'warn' in proc.stdout, root
        else:
            assert '"verification": "rollback"' in proc.stdout.replace('\\"', '"'), root
    if settings.get('auto_minor'):
        assert state['phase'] == 'rolled_back' and installed['version'] == config['current'] and installed['active']
        assert len(installs) == 2 and '--allow-downgrades' in installs[1]['args']
        assert installs[1]['args'][-1] == state['deb_path']
        assert any(c['program'] == 'curl' and ('/buildinfo' in c['args'][-1] if product == 'loki' else '/-/ready' in c['args'][-1]) for c in calls)
    if installs:
        for call in installs:
            assert 'Dpkg::Options::=--force-confold' in call['args']
            assert call['frontend'] == 'noninteractive' and call['needrestart'] == 'l'
            assert ('--only-upgrade' in call['args']) == ('--allow-downgrades' not in call['args'])
            assert '--no-install-recommends' in call['args']
        if product == 'grafana':
            first_stop = next(i for i, c in enumerate(calls) if c['program'] == 'systemctl' and c['args'][0] == 'stop')
            first_copy = next(i for i, c in enumerate(calls) if c['program'] == 'cp')
            first_install = next(i for i, c in enumerate(calls) if c in installs)
            assert first_stop < first_copy < first_install
        if state.get('phase') == 'rolled_back' and product == 'grafana':
            restore_db = next(i for i, c in enumerate(calls) if c['program'] == 'cp' and c['args'][-1] == str(root / 'grafana.db'))
            last_install = max(i for i, c in enumerate(calls) if c in installs)
            assert last_install < restore_db
            assert any(c['program'] == 'systemctl' and c['args'][0] == 'stop' for c in calls[last_install:restore_db])
    if settings.get('manual'):
        assert state['phase'] == 'verified', root
        prior_state = snapshot()
        prior_calls = len(calls)
        variables['monnie_package_update_operation'] = 'rollback'
        restore_phase = settings.get('restore_phase')
        if restore_phase == 'absent':
            state_path.unlink()
        elif restore_phase:
            state['phase'] = restore_phase
            state_path.write_text(json.dumps(state))
        if settings.get('stale_target') or settings.get('old_current'):
            installed['version'] = config['current'] if settings.get('old_current') else '99.0.0'
            (root / 'machine.json').write_text(json.dumps(installed))
        if settings.get('rollback_version'):
            variables['monnie_package_update_version'] = settings['rollback_version']
        if settings.get('wrong_generation'):
            state['db_transaction_id'] = 'ffffffff-bbbb-cccc-dddd-eeeeeeeeeeee'
            state_path.write_text(json.dumps(state))
        playbook.write_text(yaml.safe_dump([{'name': 'Local rollback fixture', 'hosts': 'fixture',
                                           'gather_facts': False, 'vars': variables,
                                           'roles': ['monnie_package_update']}], sort_keys=False))
        before_restore_snapshot = snapshot()
        second = subprocess.run(command + (['--check'] if settings.get('rollback_check') else []),
                                env=env, capture_output=True, text=True, timeout=240)
        (root / 'rollback.log').write_text(second.stdout + second.stderr)
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
        installed = json.loads((root / 'machine.json').read_text())
        new_calls = [json.loads(line) for line in (root / 'calls.jsonl').read_text().splitlines()][prior_calls:]
        rejected_phase = restore_phase in ['aborted', 'rolled_back', 'started', 'backed_up', 'service_stopped', 'absent']
        if rejected_phase or settings.get('stale_target') or settings.get('rollback_version'):
            assert snapshot() == before_restore_snapshot
            assert second.returncode != 0, root / 'rollback.log'
            assert not any(c['program'] in ['systemctl', 'cp', 'apt-get'] for c in new_calls), new_calls
        elif settings.get('wrong_generation'):
            assert second.returncode != 0
            assert not new_calls, new_calls
        elif settings.get('rollback_check'):
            assert second.returncode == 0, root / 'rollback.log'
            assert snapshot() == prior_state
            assert all(c['program'] == 'dpkg-query' for c in new_calls), new_calls
        else:
            assert second.returncode == 0, root / 'rollback.log'
            restore_calls = [c for c in new_calls if c['program'] == 'apt-get' and 'install' in c['args']]
            assert restore_calls and all('--allow-downgrades' in c['args'] and '--only-upgrade' not in c['args'] for c in restore_calls)
            assert state['phase'] == 'rolled_back'
            assert installed['version'] == config['current']
            if product == 'grafana':
                assert (root / 'grafana.db').read_text() == 'db-' + config['current']
            if settings.get('reverse_download_failure'):
                assert 'Warning: current deb download failed' in second.stdout
        assert not (root / 'lock').exists()
    if settings.get('second_update'):
        original_transaction = state['transaction_id']
        config['versions'].append('13.3.11')
        (root / 'config.json').write_text(json.dumps(config))
        second = subprocess.run(command, env=env, capture_output=True, text=True, timeout=240)
        (root / 'second-update.log').write_text(second.stdout + second.stderr)
        assert second.returncode == 0, root / 'second-update.log'
        state = json.loads(state_path.read_text())
        assert state['previous_version'] == '13.3.10' and state['target_version'] == '13.3.11'
        assert state['phase'] == 'verified' and state['transaction_id'] != original_transaction
        generations = list((root / 'state' / product).iterdir())
        assert len(generations) == 1 and generations[0].name == state['transaction_id'], generations
        assert not (root / 'lock').exists()
    if settings.get('journal_recovery'):
        assert state['phase'] == 'rollback_started'
        assert installed['version'] == config['current'] and installed['active']
        assert (root / 'grafana.db').read_text() == 'db-' + config['current']
        original_backup = Path(state['db_path'])
        assert original_backup.read_text() == 'db-' + config['current']
        assert [p.read_text() for p in Path(state['backup_dir']).glob('before-rollback-*/grafana.db')] == ['db-13.3.10']
        (root / 'grafana.db').write_text('db-after-failed-rollback')
        config['provision_failure'] = config['provision_old_failure'] = False
        (root / 'config.json').write_text(json.dumps(config))
        variables['monnie_package_update_operation'] = 'rollback'
        playbook.write_text(yaml.safe_dump([{'name': 'Recover failed journal verification', 'hosts': 'fixture',
                                           'gather_facts': False, 'vars': variables,
                                           'roles': ['monnie_package_update']}], sort_keys=False))
        second = subprocess.run(command, env=env, capture_output=True, text=True, timeout=240)
        (root / 'rollback.log').write_text(second.stdout + second.stderr)
        assert second.returncode == 0, root / 'rollback.log'
        restored = json.loads(state_path.read_text())
        assert restored['phase'] == 'rolled_back' and restored['transaction_id'] == state['transaction_id']
        assert (root / 'grafana.db').read_text() == 'db-' + config['current']
        saved_dbs = [p.read_text() for p in Path(state['backup_dir']).glob('before-rollback-*/grafana.db')]
        assert sorted(saved_dbs) == sorted(['db-13.3.10', 'db-after-failed-rollback']), saved_dbs
        # Changes made after rollback become the next transaction's backup.
        (root / 'grafana.db').write_text('db-after-manual-rollback')
        variables['monnie_package_update_operation'] = 'update'
        variables['monnie_package_update_version'] = state['target_version']
        playbook.write_text(yaml.safe_dump([{'name': 'Retry same target after one rollback', 'hosts': 'fixture',
                                           'gather_facts': False, 'vars': variables,
                                           'roles': ['monnie_package_update']}], sort_keys=False))
        third = subprocess.run(command, env=env, capture_output=True, text=True, timeout=240)
        (root / 'retry.log').write_text(third.stdout + third.stderr)
        assert third.returncode == 0, root / 'retry.log'
        final = json.loads(state_path.read_text())
        assert final['phase'] == 'verified' and final['target_version'] == state['target_version']
        assert final['transaction_id'] != state['transaction_id']
        assert Path(final['db_path']).read_text() == 'db-after-manual-rollback'
        assert (root / 'grafana.db').read_text() == 'db-' + state['target_version']
        all_calls = [json.loads(line) for line in (root / 'calls.jsonl').read_text().splitlines()]
        all_installs = [c for c in all_calls if c['program'] == 'apt-get' and 'install' in c['args'] and '-s' not in c['args']]
        assert len(all_installs) == 4  # update + automatic restore + one manual restore + retry
        assert '--allow-downgrades' in all_installs[2]['args'] and '--allow-downgrades' not in all_installs[3]['args']
        assert not (root / 'lock').exists()
    if settings.get('if_available'):
        assert 'Notify patches through the existing common Slack channel mapping' not in proc.stdout
        contract = json.loads((root / 'run-result.json').read_text())
        assert contract['outcome'] == ('no_update' if name == 'weekly_none' or settings.get('no_update') else 'applied'), contract
        assert bool(contract['transaction_id']) and contract['lock_released'] == (not settings.get('caller_lock', False)), contract
        assert contract['keep_lock'] is False
        if name == 'weekly_apply' or settings.get('expected_version'):
            assert contract['transaction_id'] == state['transaction_id']
    if name == 'default_mute':
        assert int((root / 'mute').read_text()) == 112
    for call in calls:
        if call['program'] == 'journalctl':
            assert '--since=@1700000000' in call['args']
        if call['program'] == 'curl' and '/query_range?' in call['args'][-1]:
            assert '1700000000000000000' in call['args'][-1]
    return name


def main():
    workspace = Path(tempfile.mkdtemp(prefix='monnie-package-fixtures-'))
    print(f'Fixture evidence: {workspace}', flush=True)
    names = sys.argv[1:] or list(SCENARIOS)
    failed = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(execute, name, SCENARIOS[name], workspace): name for name in names}
        for future in as_completed(futures):
            name = futures[future]
            try:
                future.result()
                print(f'PASS {name}', flush=True)
            except Exception as error:
                failed.append(name)
                print(f'FAIL {name}: {error}', flush=True)
    print(f'{len(names) - len(failed)}/{len(names)} passed', flush=True)
    return bool(failed)


if __name__ == '__main__':
    sys.exit(main())
