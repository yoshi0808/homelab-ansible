#!/usr/bin/env python3
"""Run production lifecycle with local operation fixtures; never contact Proxmox."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[3]
ROLE = ROOT / 'roles/proxmox_backup_restore_verify'


def run(path, expected, check=False):
    result = subprocess.run(
        ['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(path)]
        + (['--check'] if check else []), cwd=ROOT,
        env={**os.environ, 'ANSIBLE_LIBRARY': str(path.parent / 'library')},
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    (path.with_suffix('.log')).write_text(result.stdout)
    assert result.returncode == expected, result.stdout
    return result.stdout


def write_play(path, tasks, variables=None):
    path.write_text(yaml.safe_dump([dict(name='Local fixture', hosts='localhost',
        connection='local', gather_facts=False, become=False,
        vars=variables or {}, tasks=tasks)], sort_keys=False))


with tempfile.TemporaryDirectory(prefix='brv-fixture-') as temp:
    work = Path(temp)
    (work / 'library').mkdir()
    (work / 'library/brv_fixture.py').write_text('''
from ansible.module_utils.basic import AnsibleModule
import json
m = AnsibleModule(argument_spec=dict(stdout=dict(default=''), rc=dict(type='int', default=0), event=dict(required=True), log=dict(required=True)), supports_check_mode=True)
with open(m.params['log'], 'a') as f:
    f.write(json.dumps(m.params['event']) + '\\n')
m.exit_json(changed=False, stdout=m.params['stdout'], rc=m.params['rc'], failed=m.params['rc'] != 0, msg='fixture restore failure' if m.params['rc'] else '')
''')
    source = yaml.safe_load((ROLE / 'tasks/main.yml').read_text())
    defaults = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
    for failure in (False, True):
        events = work / f'events-{failure}.jsonl'
        tasks = copy.deepcopy(source)

        def replace(items):
            for task in items:
                name = task.get('name', '')
                for key in ('block', 'rescue', 'always'):
                    if key in task:
                        replace(task[key])
                if 'ansible.builtin.command' in task or name == 'Send Slack notification':
                    task.pop('ansible.builtin.command', None)
                    task.pop('ansible.builtin.include_tasks', None)
                    allowed = {
                        'Acquire restore-verify lock (atomic mkdir, no wait)',
                        'Get cluster resources',
                        'List node storages (for backup-storage auto-detect)',
                        'List backups for the target VM in each storage',
                        'Restore backup into 999', 'Stamp ownership token on 999 description',
                        'Read restored 999 config', 'Remove all NICs from 999 (no IP referenced)',
                        'Start 999', 'Poll guest agent for osinfo (agent-capable VMs)',
                        'Get 999 status', 'Re-query cluster resources for 999',
                        'Read 999 config to verify ownership token',
                        'Stop 999 (best-effort)', 'Destroy 999',
                        'Release restore-verify lock (remove empty lock directory)',
                        'Send Slack notification',
                    }
                    assert name in allowed, f'Unreviewed fixture operation: {name}'
                    stdout = ''
                    if name == 'Get cluster resources':
                        stdout = '[]'
                    elif name == 'List node storages (for backup-storage auto-detect)':
                        stdout = '[{"type":"nfs","content":"backup","storage":"fixture"}]'
                    elif name == 'List backups for the target VM in each storage':
                        stdout = '[{"volid":"fixture:backup","ctime":1}]'
                    elif name == 'Re-query cluster resources for 999':
                        stdout = '[{"type":"qemu","vmid":999}]'
                    elif 'config' in name:
                        # Partial restore has no token; successful restore has ours.
                        stdout = '{}' if failure else '{"net0":"fixture","description":"brv-owner={{ _brv_run_token }}"}'
                    task['brv_fixture'] = dict(stdout=stdout,
                        rc=1 if failure and name == 'Restore backup into 999' else 0,
                        event=name, log=str(events))
                elif 'ansible.builtin.pause' in task:
                    task.pop('ansible.builtin.pause')
                    task['ansible.builtin.debug'] = dict(msg='fixture: no wait')
        replace(tasks)
        # An ordinary file as parent deterministically rejects mkdir and report copy.
        parent = work / f'not-a-directory-{failure}'
        parent.write_text('fixture')
        variables = {**defaults, 'verify_report_dir': str(parent / 'report'),
                     'verify_target_vmid': 101, 'verify_target_name': 'fixture',
                     'verify_agent_expected': True}
        path = work / f'lifecycle-{failure}.yml'
        # Assert facts before production re-raise; preserve that re-raise and exit.
        final = tasks[-1]['always']
        final.insert(-1, {'name': 'Assert fixture outcome', 'ansible.builtin.assert': {'that': [
            '_brv_report_dir_result is failed',
            f'_brv_failed == {str(failure).lower()}',
            '_brv_cleanup_ok | bool', '_brv_restore_attempted | bool',
            "_brv_notify == 'error'" if failure else "_brv_notify == 'ok'",
            "'fixture restore failure' in _brv_error_msg" if failure else "_brv_error_msg == ''"]}})
        write_play(path, tasks, variables)
        output = run(path, 2 if failure else 0)
        observed = [json.loads(line) for line in events.read_text().splitlines()]
        ordered = ['Restore backup into 999', 'Destroy 999',
                   'Release restore-verify lock (remove empty lock directory)', 'Send Slack notification']
        assert [observed.index(event) for event in ordered] == sorted(observed.index(event) for event in ordered)
        assert 'Save restore-verify report' in output and '...ignoring' in output
        print(f'PASS report mkdir/copy failure, restore_failure={failure}: cleanup, release, notify, exit')

    play = yaml.safe_load((ROOT / 'playbooks/proxmox_backup_restore_verify.yml').read_text())[0]
    guard = play['pre_tasks']
    assert guard[0]['ansible.builtin.command']['cmd'] == 'hostname -s'
    for key, value in dict(delegate_to='localhost', become=False, check_mode=False, changed_when=False).items():
        assert guard[0][key] == value
    # Substitute only the hostname executable, retaining command task attributes.
    for hostname in ('quory', 'fixture-other'):
        for check in (False, True):
            tasks = copy.deepcopy(guard)
            tasks[0]['ansible.builtin.command'] = {'argv': ['/bin/echo', hostname]}
            path = work / f'guard-{hostname}-{check}.yml'
            write_play(path, tasks)
            run(path, 0 if hostname == 'quory' else 2, check)
            print(f'PASS controller={hostname}, check={check}')
