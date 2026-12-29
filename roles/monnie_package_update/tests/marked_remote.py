"""A network-free default transport that marks actual module execution."""
import json
import os
from pathlib import Path
import shlex

from ansible.errors import AnsibleConnectionFailure
from ansible.plugins.connection.local import Connection as LocalConnection

DOCUMENTATION = '''
name: marked_remote
short_description: Local fixture transport with a remote execution marker
description: Executes only locally and never opens a network connection.
author: repository tests
options: {}
'''


class Connection(LocalConnection):
    transport = 'marked_remote'
    has_pipelining = True

    def exec_command(self, cmd, in_data=None, sudoable=True):
        root = Path(os.environ['WEEKLY_FIXTURE'])
        case = os.environ.get('WEEKLY_CASE', root.name)
        with (root / 'transport.jsonl').open('a') as stream:
            stream.write(json.dumps({'side': 'monnie', 'command': cmd}) + '\n')
        if (case in ['unreachable', 'check_unreachable']
                or (case == 'role_unreachable')
                or (case == 'acquisition_unreachable' and (root / 'current-task').read_text() == 'Acquire shared mutation lock on the target')):
            raise AnsibleConnectionFailure('fixture transport unavailable')
        targets = {'install': 'Run one bounded noninteractive apt install in a detached session',
                   'restart': 'Run bounded service action',
                   'prom': 'Resolve Prometheus install directory before root write',
                   'acquire': 'Acquire shared mutation lock on the target',
                   'release': 'Remove owned lock', 'hostname': 'Read target hostname on the product connection'}
        task = (root / 'current-task').read_text()
        cut = case.startswith('cut_')
        triggered = root / 'cut-triggered'
        hit = cut and task == targets[case.split('_')[1]] and not triggered.exists()
        if hit:
            triggered.touch()
        if cut and triggered.exists() and not (hit and case.split('_')[1] == 'acquire'):
            if hit or case.endswith('forever'):
                raise AnsibleConnectionFailure('fixture interrupted transport')
        result = super().exec_command('env MONNIE_FIXTURE_SIDE=monnie /bin/sh -c ' + shlex.quote(cmd),
                                    in_data=in_data, sudoable=sudoable)

        if hit:
            raise AnsibleConnectionFailure('fixture lost command response')
        return result
