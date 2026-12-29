#!/usr/bin/python3
"""Compare notification order with dpkg and consume the rendered notification."""
from functools import cmp_to_key
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import yaml

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[2]
sys.path.insert(0, str(REPO / 'roles/monnie_package_update/filter_plugins'))
from debian_versions import compare, newer_summary


def dpkg_compare(left, right):
    def check(operator):
        result = subprocess.run(['dpkg', '--compare-versions', left, operator, right], check=False)
        assert result.returncode in [0, 1]
        return result.returncode == 0
    return 1 if check('gt') else -1 if check('lt') else 0


def main():
    randomizer = random.Random(7)
    versions = ['1.0.0', '1.0.0-0', '1.0.0-00', '1.0.0~rc1', '1.0.0~~rc1',
                '1.0.0-1~b1', '1.0.0-1+b1', '1.0.0+a', '1.0.0.a', '1.0.0a',
                '1.0.0-1', '1.0.0-2', '1.0.0-10', '1.0.0-01', '0:1.0.0',
                '1:0.1.0-1', '2:0.1.0-1', '10:0.0.1~rc1-1', '1.0.00000000001']
    pairs = [(left, right) for left in versions for right in versions]
    pairs += [(f'{randomizer.randrange(4)}:{randomizer.randrange(20)}.1.{randomizer.randrange(30)}{randomizer.choice(["", "~rc1", "+git2"])}-{randomizer.randrange(20)}',
               randomizer.choice(versions)) for _ in range(200)]
    for left, right in pairs:
        observed = compare(left, right)
        assert (observed > 0) - (observed < 0) == dpkg_compare(left, right), (left, right)
    assert newer_summary(versions, None)['current_known'] is False
    root = Path(tempfile.mkdtemp(prefix='version-notifications-'))
    print(root, flush=True)
    role = root / 'roles/monnie_package_update'
    shutil.copytree(REPO / 'roles/monnie_package_update', role, ignore=shutil.ignore_patterns('tests', '__pycache__'))
    notify = root / 'roles/common_slack/tasks/notify.yml'
    notify.parent.mkdir(parents=True)
    notify.write_text('''---
- name: Consume rendered notification and bounded list downstream
  ansible.builtin.copy:
    dest: "{{ fixture_root }}/{{ fixture_name }}.json"
    content: "{{ {'text': slack_message, 'summary': monnie_package_update_outside_summary, 'count': monnie_package_update_outside_summary.versions | length} | to_json }}"
    mode: '0600'
''')
    cases = [
        {'name': 'missing'},
        {'name': 'missing_list', 'current': '1.0.0'},
        {'name': 'null', 'current': None, 'versions': versions},
        {'name': 'empty', 'current': '', 'versions': versions},
        {'name': 'many', 'current': '1.0.0', 'versions': [f'2.0.{i}' for i in range(350)] + ['0.1.0', '1.0.0']},
        {'name': 'epoch', 'current': '1:1.0.0-1', 'versions': ['9.0.0', '1:0.9.0-1', '2:0.1.0~rc1-1', '1:1.0.0-2', '10:0.1.0-1']},
        {'name': 'revision', 'current': '1.0.0-2', 'versions': ['1.0.0-10', '1.0.0-3', '1.0.0-1', '1.0.0-2']},
        {'name': 'prerelease', 'current': '1.0.0~rc2-1', 'versions': ['1.0.0~rc10-1', '1.0.0-1', '1.0.0~~rc1-1', '1.0.0~rc1-1']},
        {'name': 'none', 'current': '2:1.0.0', 'versions': versions},
        {'name': 'duplicates', 'current': '1.0.0-1', 'versions': ['1.0.0-2'] * 300},
    ]
    tasks = []
    for case in cases:
        variables = {'fixture_name': case['name'], 'monnie_package_update_outside': case.get('versions')}
        if 'current' in case:
            variables['monnie_package_update_current'] = case['current']
        tasks.append({'name': 'Render ' + case['name'], 'ansible.builtin.include_role': {
            'name': 'monnie_package_update', 'tasks_from': 'notify'}, 'vars': variables})
    (root / 'play.yml').write_text(yaml.safe_dump([{
        'name': 'Notification fixtures', 'hosts': 'localhost', 'gather_facts': False,
        'vars': {'fixture_root': str(root), 'monnie_package_update_product': 'grafana',
                 'monnie_package_update_operation': 'inspect', 'monnie_package_update_state': {},
                 'monnie_package_update_failed': False, 'monnie_package_update_outcome': 'fixture',
                 'monnie_package_update_diagnostic': '', 'monnie_package_update_keep_lock': False,
                 'monnie_package_update_grafana_log_checks': []}, 'tasks': tasks}], sort_keys=False))
    (root / 'inventory.yml').write_text('all:\n  hosts:\n    localhost:\n      ansible_connection: local\n')
    (root / 'ansible.cfg').write_text('[defaults]\ninterpreter_python = /usr/bin/python3\n')
    result = subprocess.run(['ansible-playbook', '-i', str(root / 'inventory.yml'), str(root / 'play.yml')],
                            env={**os.environ, 'ANSIBLE_CONFIG': str(root / 'ansible.cfg'),
                                 'ANSIBLE_ROLES_PATH': str(root / 'roles')},
                            text=True, capture_output=True, timeout=60)
    (root / 'ansible.log').write_text(result.stdout + result.stderr)
    assert result.returncode == 0, root
    for case in cases:
        content = json.loads((root / (case['name'] + '.json')).read_text())
        summary = content['summary']
        current = case.get('current')
        assert f"版（更新前）: {current or '未取得'}\n" in content['text'], case['name']
        if 'versions' not in case:
            assert not summary['collected'] and '未取得（系列外の一覧が不明）' in content['text']
        elif not current:
            assert summary == {'versions': [], 'remaining': 0, 'current_known': False, 'collected': True}
            assert '未取得（現在の版が不明）' in content['text']
        else:
            expected = sorted({version for version in case['versions'] if dpkg_compare(version, current) > 0},
                              key=cmp_to_key(dpkg_compare), reverse=True)
            assert summary['versions'] == expected[:5], case['name']
            assert summary['remaining'] == max(0, len(expected) - 5), case['name']
            line = next(line for line in content['text'].splitlines() if line.startswith('系列外'))
            assert ', '.join(expected[:5]) in line
            if not expected:
                assert 'なし' in line
            if summary['remaining']:
                assert f'残り{summary["remaining"]}件' in line
        assert content['count'] <= 5
    print(f'PASS {len(pairs)} dpkg comparisons and {len(cases)} rendered notifications')


if __name__ == '__main__':
    main()
