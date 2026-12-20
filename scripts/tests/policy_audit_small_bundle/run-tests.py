#!/usr/bin/env python3
"""Local regression fixtures extracted from production tasks; no real targets.

Only harmless tasks run unchanged. SSH/expect/systemd and key operations are
replaced by fixtures. F21 uses a URI action stub (no HTTP transport).
F16 delegation/become and block placement are also checked
statically because executing them would require a service target.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[3]


def read(path):
    return yaml.safe_load((ROOT / path).read_text())


def walk(tasks):
    for task in tasks:
        yield task
        for key in ('block', 'rescue', 'always'):
            yield from walk(task.get(key, []))


def named(tasks, name):
    return copy.deepcopy(next(t for t in walk(tasks) if t.get('name') == name))


def fact(**kwargs):
    return {'name': 'Set fixture facts', 'ansible.builtin.set_fact': kwargs}


def assertion(*conditions):
    return {'name': 'Assert fixture result and native types',
            'ansible.builtin.assert': {'that': list(conditions)}}


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='small-bundle-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / 'playbooks').mkdir()
        (self.base / 'roles').symlink_to(ROOT / 'roles', target_is_directory=True)
        self.inv = self.base / 'inventory' / 'fixture'
        self.inv.mkdir(parents=True)
        (self.inv / 'hosts.yml').write_text('all:\n  hosts:\n    localhost:\n      ansible_connection: local\n')
        config = self.base / 'ansible.cfg'
        config.write_text('[defaults]\ninterpreter_python=/usr/bin/python3\n')
        self.env = dict(os.environ, ANSIBLE_CONFIG=str(config),
                        ANSIBLE_LOCAL_TEMP=str(self.base / 'ansible-tmp'),
                        ANSIBLE_ROLES_PATH=str(ROOT / 'roles'),
                        ANSIBLE_NOCOLOR='1', CLAUDECODE='1')
        self.env.pop('ANSIBLE_VAULT_PASSWORD_FILE', None)

    def run_play(self, tasks=None, variables=None, check=False, plays=None, expected=0):
        if plays is None:
            plays = [{'name': 'Local regression fixture', 'hosts': 'localhost',
                      'connection': 'local', 'gather_facts': False, 'become': False,
                      'vars': variables or {}, 'tasks': tasks}]
        path = self.base / 'playbooks' / 'fixture.yml'
        path.write_text(yaml.safe_dump(plays, sort_keys=False))
        cmd = ['ansible-playbook', '-i', str(self.inv / 'hosts.yml'), str(path)]
        if check:
            cmd.append('--check')
        result = subprocess.run(cmd, cwd=ROOT, env=self.env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
        self.assertEqual(result.returncode, expected, result.stdout)
        return result.stdout

    def test_f4_notifications(self):
        # There are two notifications with this name; select the monitoring one.
        task = next(t for p in read('playbooks/ubuntu_nightly.yml') for t in walk(p.get('tasks', []))
                    if t.get('name') == 'Send result notification'
                    and 'monitoring_criticals' in str(t.get('vars')))
        tasks = []
        for critical, warning, channel, status in [([], [], 'info', 'ok'),
                ([], ['fixture warning'], 'alerts', 'warning'),
                (['fixture critical'], [], 'alerts', 'critical'),
                (['fixture critical'], ['fixture warning'], 'alerts', 'critical')]:
            tasks += [fact(monitoring_criticals=critical, monitoring_warnings=warning),
                      fact(observed=task['vars']), assertion(
                          'observed is mapping', 'observed.slack_channel is string',
                          f"observed.slack_channel == '{channel}'", f"observed.slack_status == '{status}'",
                          "'Warnings:' in observed.slack_message", "'Criticals:' in observed.slack_message",
                          "('fixture warning' in observed.slack_message) == (monitoring_warnings | length > 0)",
                          "('fixture critical' in observed.slack_message) == (monitoring_criticals | length > 0)")]
        self.run_play(tasks, {'monitoring_report': {'result': {'status': 'fixture'},
                      'services': dict.fromkeys(['prometheus', 'grafana', 'loki', 'unpoller'], 'active'),
                      'ports': dict.fromkeys(['tcp_9090', 'tcp_3000', 'tcp_3100'], True)}})

    def test_f6_trim_output_and_failure(self):
        source = read('roles/sophos_trim/tasks/main.yml')
        select = named(source, 'Set trim status')
        notify = named(source, 'Send Slack notification')['vars']
        fail = named(source, 'Fail if trim failed')
        for check in [False, True]:
            for success in [True, False]:
                status = ('DRY_RUN_' if check else '') + ('SUCCESS' if success else 'FAILED')
                tasks = [select, fact(observed=notify), assertion(
                    'trim_status is string', f"trim_status == '{status}'",
                    f"observed.slack_channel == '{'info' if success else 'alerts'}'",
                    f"observed.slack_status == '{'ok' if success else 'error'}'",
                    f"'{status}' in observed.slack_title"), fail]
                result = self.run_play(tasks, {'trim_result': {'rc': 0 if success else 1,
                    'stdout': '__SOPHOS_TRIM_VAR_RC__:0 __SOPHOS_TRIM_CONTENT_RC__:0' if success else 'bad'}},
                    check=check, expected=0 if success else 2)
                if not success:
                    self.assertIn('SSD Trim failed on localhost', result)

    def test_f16_reset_order_guards_and_rescue(self):
        block = named(read('roles/recovery_service_restart/tasks/main.yml'),
                      'Service restart attempt (with report/notify in always)')
        reset = named(block['block'], 'Reset failed state before restarting target services')
        restart = named(block['block'], 'Restart target services')
        self.assertLess(block['block'].index(reset), block['block'].index(restart))
        self.assertEqual(reset['ansible.builtin.command']['argv'], ['systemctl', 'reset-failed', '{{ item }}'])
        for t in [reset, restart]:
            self.assertEqual(t['delegate_to'], '{{ target }}')
            self.assertTrue(t['become'])
            self.assertEqual(t['loop'], '{{ _rsr_units }}')
            self.assertEqual(t['when'], 'not ansible_check_mode')
            self.assertIn('destructive', t['tags'])
        # Retain production rescue. Simulate the two privileged actions with facts/fail.
        for check, fails in [(False, False), (False, True), (True, False)]:
            actions = []
            for t, label in [(reset, 'reset'), (restart, 'restart')]:
                stub = copy.deepcopy(t)
                for key in ['ansible.builtin.command', 'ansible.builtin.systemd', 'delegate_to', 'become', 'changed_when']:
                    stub.pop(key, None)
                if fails and label == 'reset':
                    # A real failing command; production failed_when: false must absorb it.
                    stub['ansible.builtin.command'] = {'argv': ['false']}
                else:
                    stub['ansible.builtin.set_fact'] = {'trace': "{{ trace + ['" + label + "-' ~ item] }}"}
                actions.append(stub)
            fixture = {'name': 'Simulated Phase 2 with production rescue', 'check_mode': False,
                       'block': actions, 'rescue': block['rescue']}
            want = "[]" if check else ("['restart-a', 'restart-b']" if fails else "['reset-a', 'reset-b', 'restart-a', 'restart-b']")
            out = self.run_play([fixture, assertion("trace == " + want)],
                    {'trace': [], '_rsr_units': ['a', 'b'], 'target': 'fixture-target'}, check=check,
                    expected=0)
            self.assertNotIn('Re-raise to signal ladder failure', out)
        self.assertIs(reset.get('failed_when'), False)

    def test_j6_each_modifying_play_stops(self):
        source = read('playbooks/cert_renew_quory.yml')
        modifying = source[1:4]
        self.assertEqual(len(modifying), 3)
        self.assertEqual({p['hosts'] for p in modifying}, {'localhost', 'quory'})
        for play in modifying:
            # Each play is tested independently so localhost failure cannot mask quory.
            sentinel = self.base / 'key-operation-reached'
            fixture = dict(name=play['name'], hosts='localhost', connection='local', gather_facts=False,
                           pre_tasks=play['pre_tasks'], tasks=[{'name': 'Key operation sentinel',
                           'ansible.builtin.copy': {'dest': str(sentinel), 'content': 'unsafe'}, 'check_mode': False}])
            output = self.run_play(plays=[fixture], check=True, expected=2)
            self.assertIn('--check is unsupported', output)
            self.assertFalse(sentinel.exists())

    def test_f21_only_current_delivery_advances_state(self):
        # Reduced fixture: test notify control flow and persistence, not HTTP.
        # Real local HTTP was denied by the sandbox; no transport is attempted.
        plugins = self.base / 'action_plugins'
        plugins.mkdir()
        (plugins / 'uri.py').write_text("""from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        status = 503 if self._task.args['url'].endswith('/failed') else 200
        return dict(changed=False, status=status, failed=status != 200, fixture_uri=True)
""")
        self.env['ANSIBLE_ACTION_PLUGINS'] = str(plugins)
        # FQCN must explicitly resolve to the fixture plugin: copy notify and
        # replace only its URI module name. Every other task remains real.
        (self.base / 'roles').unlink()
        (self.base / 'roles/common_slack/tasks').mkdir(parents=True)
        notify_source = (ROOT / 'roles/common_slack/tasks/notify.yml').read_text()
        self.assertEqual(notify_source.count('ansible.builtin.uri:'), 1)
        (self.base / 'roles/common_slack/tasks/notify.yml').write_text(
            notify_source.replace('ansible.builtin.uri:', 'uri:'))
        (self.base / 'roles/common_slack/tasks/capture.yml').write_text(
            (ROOT / 'roles/common_slack/tasks/capture.yml').read_text())
        source = read('playbooks/knowledge_review.yml')[0]['post_tasks']
        reset, notify, persist = copy.deepcopy(source)
        notify['vars'] = dict(slack_channel='info', slack_status='info', slack_title='fixture', slack_message='fixture')
        metrics = read('roles/knowledge_review/tasks/incident_metrics.yml')
        last_id = named(metrics, 'Determine last_bundle_id_seen to persist for next run')
        candidate = named(metrics, 'Build incident notify state to persist')
        state = self.base / 'state.json'
        slackvars = self.inv.parent / 'vars' / 'slack.yml'
        slackvars.parent.mkdir()
        for case in ['ok', 'failed', 'suppressed', 'agent', 'check', 'load_failure', 'disabled', 'fetch_error', 'zero']:
            state.write_text('{"last_bundle_id_seen": 7}')
            if slackvars.exists():
                slackvars.unlink()
            if case != 'load_failure':
                url = 'http://localhost:1/' + ('failed' if case == 'failed' else 'ok')
                slackvars.write_text(yaml.safe_dump({f'slack_webhook_{channel}': url
                    for channel in ['info', 'alerts', 'patches', 'syslog']}))
            variables = dict(knowledge_review_incident_notify_enabled=case != 'disabled',
                knowledge_review_incident_notify_state_file=str(state), knowledge_review_started_at='fixture date',
                knowledge_review_incident_metrics_bundle_list_ok=case != 'fetch_error',
                knowledge_review_incident_metrics_bundle_ids=[] if case in ['fetch_error', 'zero'] else [8],
                knowledge_review_incident_metrics_previous_last_bundle_id=7,
                capture_collector_marker=str(self.base / 'absent-marker'),
                skip_notifications=case == 'suppressed', slack_force_send=case != 'agent',
                # Stale previous success must not survive suppressed/pre-send failures.
                common_slack_send_result={'status': 200, 'failed': False})
            tasks = ([] if case == 'disabled' else [last_id, candidate]) + [reset, notify, persist]
            tasks += [assertion("common_slack_send_result.fixture_uri | default(false) | bool")]
            if case in ['suppressed', 'agent', 'check', 'load_failure']:
                tasks.pop()  # URI is deliberately not reached in these cases.
            self.run_play(tasks, variables, check=case == 'check')
            result = json.loads(state.read_text())
            advanced = case in ['ok', 'fetch_error', 'zero']
            self.assertEqual(result['last_bundle_id_seen'], 8 if case == 'ok' else 7, case)
            self.assertEqual('generated_at' in result, advanced, case)


if __name__ == '__main__':
    unittest.main(verbosity=2)
