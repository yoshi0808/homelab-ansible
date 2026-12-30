"""Run the real role with fake npm/codex. No host, registry, Codex or Slack is contacted."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

REPO = Path(__file__).resolve().parents[3]
OLD, NEW, NEWER = '1.0.0', '1.1.0', '1.2.0'

NPM = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
root = Path(os.environ['FAKE_ROOT']); host = os.environ['FAKE_HOST']
plan = json.loads((root / 'plan.json').read_text()); args = sys.argv[1:]
version = root / host / 'version'
if args == ['--version']:
    print('11.0.0')
elif args[0] == 'view':
    print('11.0.0' if args[1] == 'npm' else plan['latest'][host])
elif args[0] == 'list':
    if f'{host} {version.read_text()}' in plan['unreadable']: print('not json'); sys.exit(0)
    print(json.dumps({'dependencies': {'@openai/codex': {'version': version.read_text()}}}))
elif args[:2] == ['install', '-g'] and args[2].startswith('@openai/codex@'):
    assert (root / 'state' / host / 'unverified').exists(), 'installed without the mark'
    wanted = args[2].rsplit('@', 1)[1]
    with (root / 'events').open('a') as f: f.write(f'{host} install {wanted}\n')
    if [host, wanted] in plan['install_fails']: sys.exit(1)
    version.write_text(wanted)
else:
    sys.exit(99)
'''
CODEX = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
root = Path(os.environ['FAKE_ROOT']); host = os.environ['FAKE_HOST']
assert os.environ['FAKE_TIMEOUT'] == '1' and os.environ['HOME'] == str(root)
assert sys.argv[1:3] == ['exec', '--skip-git-repo-check'], sys.argv
plan = json.loads((root / 'plan.json').read_text())
version = (root / host / 'version').read_text()
events = root / 'events'
asked = events.read_text().count(f'{host} ask {version}\n') if events.exists() else 0
with events.open('a') as f: f.write(f'{host} ask {version}\n')
mode = plan['broken'].get(f'{host} {version}')
if mode == 'always' or (mode == 'once' and asked == 0) or (mode == 'after_first' and asked > 0):
    print('SECRET-ERROR-BODY', file=sys.stderr); sys.exit(1)
if mode == 'empty': sys.exit(0)
print('OK')
'''
TIMEOUT = '#!/bin/sh\n[ "$1" = --kill-after=10 ] && [ "$2" -gt 0 ] || exit 97\nshift 2\nFAKE_TIMEOUT=1 exec "$@"\n'
RUNUSER = '#!/bin/sh\n[ "$1 $2" = "-u yoshi" ] && [ "$3" = -- ] || exit 98\nshift 3\nexec "$@"\n'
NOTIFY = '''---
- name: Record the notification
  ansible.builtin.copy:
    content: "{{ {'channel': slack_channel, 'status': slack_status, 'message': slack_message} | to_json }}"
    dest: "{{ lookup('env', 'FAKE_ROOT') }}/slack.json"
    mode: '0600'
  check_mode: false
'''


class CodexUpdateCheck(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='codex-update-check-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        shutil.copytree(REPO / 'roles/codex_update_check', self.root / 'roles/codex_update_check',
                        ignore=shutil.ignore_patterns('tests'))
        notify = self.root / 'roles/common_slack/tasks/notify.yml'
        notify.parent.mkdir(parents=True)
        notify.write_text(NOTIFY)
        plays = yaml.safe_load((REPO / 'playbooks/codex_update_check.yml').read_text())
        self.assertEqual([p['hosts'] for p in plays], ['localhost', 'ansy:quory'])
        play = plays[1] | {'environment': {'FAKE_HOST': '{{ inventory_hostname }}'}}
        (self.root / 'playbooks').mkdir()
        (self.root / 'playbooks/test.yml').write_text(yaml.safe_dump([play]))
        (self.root / 'bin').mkdir()
        for name, text in {'npm': NPM, 'codex': CODEX, 'runuser': RUNUSER, 'timeout': TIMEOUT, 'dpkg': '#!/bin/sh\nexit 1\n'}.items():
            path = self.root / 'bin' / name
            path.write_text(text)
            path.chmod(0o755)
        (self.root / 'ansible.cfg').write_text('[defaults]\n')
        self.unreachable = ''

    def execute(self, versions=(OLD, OLD), latest=(NEW, NEW), broken=None, install_fails=(), check=False, unreadable=(), limit=None):
        for host, version in zip(('ansy', 'quory'), versions):
            (self.root / host).mkdir(exist_ok=True)
            (self.root / host / 'version').write_text(version)
        (self.root / 'plan.json').write_text(json.dumps({
            'latest': dict(zip(('ansy', 'quory'), latest)), 'broken': broken or {},
            'install_fails': list(install_fails), 'unreadable': list(unreadable)}))
        for name in ('events', 'slack.json'):
            (self.root / name).unlink(missing_ok=True)
        (self.root / 'hosts').write_text(''.join(
            f'{h} ansible_connection=local ansible_become=false ansible_python_interpreter=/usr/bin/python3\n'
            if h != self.unreachable else f'{h} ansible_host=localhost ansible_port=1 ansible_become=false\n'
            for h in ('ansy', 'quory')))
        extra = {'codex_update_check_codex_bin': str(self.root / 'bin/codex'),
                 'codex_update_check_smoke_home': str(self.root), 'codex_update_check_smoke_retry_delay': 0,
                 'codex_update_check_state_dir': str(self.root / 'state') + '/{{ inventory_hostname }}'}
        env = {k: v for k, v in os.environ.items() if not k.startswith('ANSIBLE_')} | {
            'PATH': f"{self.root / 'bin'}:/usr/bin:/bin", 'FAKE_ROOT': str(self.root),
            'ANSIBLE_CONFIG': str(self.root / 'ansible.cfg'), 'ANSIBLE_ROLES_PATH': str(self.root / 'roles'),
            'ANSIBLE_LOCAL_TEMP': str(self.root / 'lt'), 'ANSIBLE_REMOTE_TEMP': str(self.root / 'rt'),
            'ANSIBLE_NOCOLOR': '1'}
        run = subprocess.run(['ansible-playbook', '-i', str(self.root / 'hosts'), str(self.root / 'playbooks/test.yml'),
                              '-e', json.dumps(extra)] + (['--check'] if check else [])
                             + (['--limit', limit] if limit else []),
                             env=env, text=True, capture_output=True, timeout=180)
        self.output = run.stdout + run.stderr
        self.assertNotIn('SECRET-ERROR-BODY', self.output)
        events = self.root / 'events'
        self.events = events.read_text().splitlines() if events.exists() else []
        slack = self.root / 'slack.json'
        self.slack = json.loads(slack.read_text()) if slack.exists() else None
        return run.returncode

    def installed(self):
        return tuple((self.root / h / 'version').read_text() for h in ('ansy', 'quory'))

    def assert_alert(self, *parts):
        self.assertEqual((self.slack['channel'], self.slack['status']), ('alerts', 'error'), self.output)
        for part in parts:
            self.assertIn(part, self.slack['message'])

    def test_success_updates_ansy_before_quory(self):
        self.assertEqual(self.execute(), 0, self.output)
        self.assertEqual(self.events, [f'{h} {e}' for h in ('ansy', 'quory')
                                       for e in (f'ask {OLD}', f'install {NEW}', f'ask {NEW}')])
        self.assertEqual(self.installed(), (NEW, NEW))
        self.assertEqual(self.slack['channel'], 'patches')

    def test_ansy_failure_rolls_back_and_leaves_quory(self):
        self.assertNotEqual(self.execute(broken={f'ansy {NEW}': 'always'}), 0)
        self.assertEqual(self.events, [f'ansy ask {OLD}', f'ansy install {NEW}', f'ansy ask {NEW}', f'ansy ask {NEW}',
                                       f'ansy install {OLD}', f'ansy ask {OLD}'])
        self.assertEqual(self.installed(), (OLD, OLD))
        self.assert_alert('ansy: Codex CLI 新版が動かなかったので、前の版へ戻した', 'quory: Codex CLI 先のホストで')

    def test_quory_failure_rolls_back_only_quory(self):
        self.assertNotEqual(self.execute(broken={f'quory {NEW}': 'empty'}), 0)
        self.assertEqual(self.installed(), (NEW, OLD))
        self.assert_alert(f'ansy: {OLD} → {NEW}', 'quory: Codex CLI 新版が動かなかったので、前の版へ戻した')

    def test_rollback_failure_is_reported_and_leaves_quory(self):
        self.assertNotEqual(self.execute(broken={f'ansy {NEW}': 'always', f'ansy {OLD}': 'after_first'}), 0)
        self.assertEqual(self.installed(), (OLD, OLD))
        self.assertFalse([e for e in self.events if e.startswith('quory')])
        self.assert_alert('人の対応が要る')

    def test_rollback_install_failure_is_reported(self):
        self.assertNotEqual(self.execute(broken={f'ansy {NEW}': 'always'}, install_fails=[['ansy', OLD]]), 0)
        self.assertEqual(self.installed(), (NEW, OLD))
        self.assert_alert('人の対応が要る', f'今の版={NEW}')

    def test_current_version_not_answering_blocks_the_update(self):
        self.assertNotEqual(self.execute(broken={f'ansy {OLD}': 'always'}), 0)
        self.assertEqual(self.events, [f'ansy ask {OLD}'] * 2)
        self.assert_alert('今の版で質問に答えが返らない')

    def test_one_transient_failure_does_not_roll_back(self):
        self.assertEqual(self.execute(broken={f'ansy {NEW}': 'once'}), 0, self.output)
        self.assertEqual(self.installed(), (NEW, NEW))

    def test_install_failure_with_working_previous_version_needs_no_rollback(self):
        self.assertNotEqual(self.execute(install_fails=[['ansy', NEW]]), 0)
        self.assertEqual(self.events, [f'ansy ask {OLD}', f'ansy install {NEW}', f'ansy ask {OLD}'])
        self.assert_alert('新版を入れられなかった')

    def test_no_new_version_asks_nothing_and_stays_silent(self):
        self.assertEqual(self.execute(versions=(NEW, NEW)), 0, self.output)
        self.assertEqual((self.events, self.slack), ([], None))

    def test_quory_catches_up_only_after_ansy_answers(self):
        self.assertEqual(self.execute(versions=(NEW, OLD)), 0, self.output)
        self.assertEqual(self.events, [f'ansy ask {NEW}', f'quory ask {OLD}', f'quory install {NEW}', f'quory ask {NEW}'])

    def test_quory_does_not_catch_up_when_ansy_does_not_answer(self):
        self.assertNotEqual(self.execute(versions=(NEW, OLD), broken={f'ansy {NEW}': 'always'}), 0)
        self.assertEqual(self.installed(), (NEW, OLD))
        self.assert_alert('今の版で質問に答えが返らない')

    def test_quory_gets_the_version_ansy_verified(self):
        self.assertEqual(self.execute(latest=(NEW, NEWER)), 0, self.output)
        self.assertEqual(self.installed(), (NEW, NEW))

    def test_unreachable_ansy_leaves_quory_and_alerts(self):
        self.unreachable = 'ansy'
        self.assertNotEqual(self.execute(), 0)
        self.assertEqual(self.events, [])
        self.assert_alert('ansy: Codex CLI 版を調べられなかった', 'quory: Codex CLI 先のホストで')

    def marks(self):
        return [h for h in ('ansy', 'quory') if (self.root / 'state' / h / 'unverified').exists()]

    def test_failed_rollback_on_quory_keeps_alerting_until_it_answers(self):
        self.assertNotEqual(self.execute(broken={f'quory {NEW}': 'always'}, install_fails=[['quory', OLD]]), 0)
        self.assertEqual((self.installed(), self.marks()), ((NEW, NEW), ['quory']))
        self.assertNotEqual(self.execute(versions=(NEW, NEW), broken={f'quory {NEW}': 'always'}), 0)
        self.assert_alert('quory: Codex CLI 今の版で質問に答えが返らない')
        self.assertEqual(self.marks(), ['quory'])
        self.assertEqual(self.execute(versions=(NEW, NEW)), 0, self.output)
        self.assertEqual((self.events, self.marks(), self.slack), ([f'quory ask {NEW}'], [], None))

    def test_unexpected_task_failure_after_install_rolls_back(self):
        self.assertNotEqual(self.execute(unreadable=[f'ansy {NEW}']), 0)
        self.assertEqual((self.installed(), self.marks()), ((OLD, OLD), []))
        self.assert_alert('ansy: Codex CLI 新版が動かなかったので、前の版へ戻した')

    def test_no_install_when_the_mark_cannot_be_written(self):
        (self.root / 'state').write_text('not a directory')
        self.assertNotEqual(self.execute(limit='ansy'), 0)
        self.assertEqual(self.events, [f'ansy ask {OLD}'])
        self.assertEqual(self.installed(), (OLD, OLD))

    def test_quory_alone_is_not_updated_silently(self):
        self.assertNotEqual(self.execute(limit='quory'), 0)
        self.assertEqual(self.events, [])
        self.assert_alert('quory: Codex CLI 先のホストで')

    def test_check_mode_does_not_ask_when_only_quory_is_old(self):
        self.assertEqual(self.execute(versions=(NEW, OLD), check=True), 0, self.output)
        self.assertEqual(self.events, [])

    def test_check_mode_leaves_the_mark_and_does_not_ask(self):
        mark = self.root / 'state/quory/unverified'
        mark.parent.mkdir(parents=True)
        mark.write_text('')
        self.assertEqual(self.execute(versions=(NEW, NEW), check=True), 0, self.output)
        self.assertEqual((self.events, self.marks()), ([], ['quory']))

    def test_privileged_tasks_become_root(self):
        def walk(items):
            for item in items:
                yield item
                for key in ('block', 'rescue'):
                    yield from walk(item.get(key, []))
        for name, expected in {'update.yml': 5, 'smoke.yml': 1, 'main.yml': 2}.items():
            tasks = walk(yaml.safe_load((REPO / 'roles/codex_update_check/tasks' / name).read_text()))
            found = [t for t in tasks if {'ansible.builtin.command', 'ansible.builtin.file', 'ansible.builtin.copy'} & t.keys()
                     and t.get('check_mode') is not False]
            self.assertEqual([t.get('become') for t in found], [True] * expected)

    def test_check_mode_changes_and_asks_nothing(self):
        self.assertEqual(self.execute(check=True), 0, self.output)
        self.assertEqual((self.events, self.installed(), self.slack), ([], (OLD, OLD), None))
        self.assertIn('would_update', self.output)


if __name__ == '__main__':
    unittest.main()
