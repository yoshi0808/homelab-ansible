#!/usr/bin/python3
"""Test classification, safe summaries and both actual Ansible consumers."""

import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

from grafana_logs import FEATURE_TOGGLES, JOURNAL_PREFIX, PRIVATE_BODY, PROVISION_ERROR

REPO = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    'grafana_log', REPO / 'roles/common_grafana_log_check/filter_plugins/grafana_log.py')
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)
summarize = plugin.grafana_provisioning_summary

PASS_LINES = [
    FEATURE_TOGGLES,
    't=2026-01-01T00:00:00Z level=info caller=fixture logger=provisioning msg="no error"',
    'logger=provisioning.dashboard level=warn msg="provision error; retrying"',
    'logger=provisioning level=debug msg="provision fatal"',
    't=2026-01-01T00:00:00Z level=info caller=fixture msg="provision error count" count=0',
]
FAIL_LINES = [
    PROVISION_ERROR,
    'logger=provisioning level=error msg="fixture failure"',
    'logger=provisioning level=fatal msg="fixture failure"',
    'logger=backgroundsvcs.managerAdapter level=error msg="provisioning failed"',
    'logger=provisioning.stub level=warn msg="configuration error"',
    'logger=provisioning.dashboard level=warn msg="Failed to provision config" error=fixture',
    'Error: ✗ Failed to create provisioner: fixture',
    'Error: ✗ Failed to create provisioner: bad value level=info',
    FEATURE_TOGGLES + ' logger=provisioning level=error msg="fixture failure"',
    'level=warn logger=provisioning msg="provision error; retrying" level=error',
    'logger=provisioning level=unknown msg="provision error"',
    'level=error msg="provision failed"',
]


class GrafanaLogTests(unittest.TestCase):
    def test_both_journal_formats(self):
        for prefix in ['', JOURNAL_PREFIX]:
            for line in PASS_LINES:
                with self.subTest(prefix=prefix, line=line):
                    self.assertEqual(summarize([prefix + line]), {'count': 0, 'groups': []})
            for line in FAIL_LINES:
                with self.subTest(prefix=prefix, line=line):
                    self.assertEqual(summarize([prefix + line])['count'], 1)
            self.assertEqual(summarize([prefix + line for line in FAIL_LINES]), summarize(FAIL_LINES))

    def test_logger_identifiers(self):
        valid = ['featuremgmt', 'future.Logger_2-name', 'A', 'A' * 64]
        invalid = ['', 'two words', '/synthetic/file', 'name=value', 'A' * 65,
                   '2name', '_name', '.name', '-name', 'nâme', 'name\\n']
        for prefix in ['', JOURNAL_PREFIX]:
            for name in valid + invalid:
                with self.subTest(name=name, prefix=prefix):
                    line = prefix + f'logger="{name}" level=error msg="provision {PRIVATE_BODY}"'
                    result = summarize([line])
                    self.assertEqual(result['groups'][0]['logger'], [name if name in valid else '<other>'])
                    self.assertNotIn(PRIVATE_BODY, json.dumps(result))

    def test_only_safe_labels_and_counts(self):
        lines = [PROVISION_ERROR, PROVISION_ERROR,
                 'Error: ✗ Failed to create provisioner: ' + PRIVATE_BODY,
                 f'logger="provisioning.dashboard {PRIVATE_BODY}" level="error {PRIVATE_BODY}" msg=fixture',
                 f'logger=/synthetic/{PRIVATE_BODY} level=error msg="provision failed"',
                 f'logger="bad={PRIVATE_BODY}" level=error msg="provision failed"',
                 f'msg="logger={PRIVATE_BODY} level=info provision error"',
                 f'logger=provisioning level=info msg="provision error {PRIVATE_BODY}']
        for prefix in ['', JOURNAL_PREFIX]:
            result = summarize([prefix + line for line in lines])
            self.assertEqual(result['count'], len(lines))
            self.assertIn({'count': 2, 'logger': ['provisioning.dashboard'], 'level': ['error']}, result['groups'])
            self.assertIn({'count': 3, 'logger': ['<missing>'], 'level': ['<missing>']}, result['groups'])
            encoded = json.dumps(result)
            for text in [PRIVATE_BODY, '/synthetic/', 'msg=', 'path=']:
                self.assertNotIn(text, encoded)


def consumer_tasks():
    """Use the classifier include and assertion tasks directly from disk."""
    health = yaml.safe_load((REPO / 'roles/monnie_package_update/tasks/health.yml').read_text())
    provision = yaml.safe_load((REPO / 'roles/grafana_provisioning/tasks/restart_and_verify.yml').read_text())

    def find(tasks, name):
        for task in tasks:
            if task.get('name') == name:
                return copy.deepcopy(task)
            if 'block' in task:
                found = find(task['block'], name)
                if found:
                    return found
        return None

    return [(find(health, 'Summarize the post-restart Grafana journal'),
             find(health, 'Require no provisioning errors in the post-restart journal')),
            (find(provision, 'Summarize the post-restart Grafana journal'),
             find(provision, 'Assert no provisioning error appears in the post-restart grafana-server log'))]


def ansible_regression():
    root = Path(tempfile.mkdtemp(prefix='grafana-log-check-'))
    (root / 'ansible.cfg').write_text(f'[defaults]\nroles_path = {REPO / "roles"}\n')
    env = {**os.environ, 'ANSIBLE_CONFIG': str(root / 'ansible.cfg'), 'ANSIBLE_NOCOLOR': '1'}
    consumers = consumer_tasks()
    tasks = []
    for prefix in ['', JOURNAL_PREFIX]:
        for lines, expected in [(PASS_LINES, 0), (FAIL_LINES, len(FAIL_LINES))]:
            for classifier, assertion in consumers:
                block = [classifier,
                         {'name': 'Check summary type and total', 'ansible.builtin.assert': {'that': [
                             'common_grafana_log_check_summary is mapping',
                             f'common_grafana_log_check_summary.count == {expected}',
                             'common_grafana_log_check_summary.groups is sequence']}}, assertion]
                if expected:
                    block.append({'name': 'Reject unexpected consumer success', 'ansible.builtin.fail': {'msg': 'consumer missed failures'}})
                tasks.append({'name': 'Exercise actual consumer', 'block': block,
                              'vars': {'monnie_package_update_product': 'grafana',
                                       'monnie_package_update_grafana_journal': {'stdout_lines': [prefix + line for line in lines]},
                                       'grafana_provisioning_post_restart_log': {'stdout_lines': [prefix + line for line in lines]},
                                       'monnie_package_update_grafana_log_checks': '{{ [common_grafana_log_check_summary] }}'},
                              'rescue': [{'name': 'Require the expected assertion failed', 'ansible.builtin.assert': {
                                  'that': [str(bool(expected)).lower(),
                                           'ansible_failed_task.name == ' + json.dumps(assertion['name'])]}}]})
    play = [{'name': 'Local journal regression', 'hosts': 'localhost', 'connection': 'local',
             'gather_facts': False, 'tasks': tasks}]
    path = root / 'current.yml'
    path.write_text(yaml.safe_dump(play, sort_keys=False))
    command = ['ansible-playbook', '-i', 'localhost,', str(path)]
    for check in [False, True]:
        result = subprocess.run(command + (['--check'] if check else []), env=env, text=True, capture_output=True, timeout=90)
        (root / ('current-check.log' if check else 'current.log')).write_text(result.stdout + result.stderr)
        assert result.returncode == 0, root
        assert PRIVATE_BODY not in result.stdout + result.stderr, root

    # Frozen legacy expressions keep this evidence reproducible after commit.
    # These are the expressions from the two original tasks, executed by Ansible.
    legacy = [
        ('monnie_package_update_grafana_journal',
         "monnie_package_update_grafana_journal.stdout_lines | select('search', '(?i)provision') | "
         "select('search', '(?i)(error|fatal)') | list | length == 0"),
        ('grafana_provisioning_post_restart_log',
         "(grafana_provisioning_post_restart_log.stdout_lines | select('search', '(?i)provisioning') | "
         "select('search', '(?i)error') | list | length) == 0"),
    ]
    for index, (variable, expression) in enumerate(legacy):
        assertion = {'name': 'Legacy predicate rejects FeatureToggles',
                     'ansible.builtin.assert': {'that': expression, 'quiet': True}}
        old = root / f'old-{index}.yml'
        old.write_text(yaml.safe_dump([{'name': 'Old predicate regression', 'hosts': 'localhost',
                                       'connection': 'local', 'gather_facts': False,
                                       'vars': {variable: {'stdout_lines': [FEATURE_TOGGLES]},
                                                'monnie_package_update_product': 'grafana'},
                                       'tasks': [assertion]}], sort_keys=False))
        result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(old)], env=env,
                                text=True, capture_output=True, timeout=90)
        (root / f'old-{index}.log').write_text(result.stdout + result.stderr)
        assert result.returncode == 2 and 'failed=1' in result.stdout, root
        print(f'PASS old predicate {index}: FeatureToggles rejected (rc=2, failed=1)', flush=True)
    print(f'PASS both current consumers, both formats, normal/check; evidence: {root}', flush=True)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
    ansible_regression()
