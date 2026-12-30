"""Execute locally and sever the connection at a named real role task."""
import os
import time
from pathlib import Path

from ansible.errors import AnsibleConnectionFailure
from ansible.plugins.connection.local import Connection as LocalConnection

DOCUMENTATION = '''
name: transport
short_description: Disposable local Prometheus transport
description: Executes locally, with deterministic connection interruption.
author: repository tests
options: {}
'''


class Connection(LocalConnection):
    transport = 'transport'
    has_pipelining = True

    def exec_command(self, cmd, in_data=None, sudoable=True):
        root = Path(os.environ['PROMETHEUS_FIXTURE'])
        if (root.name in ['slow_start', 'slow_recovers'] and in_data is not None
                and (root / 'task').read_text() == 'Collect version from the running Prometheus process'):
            with (root / 'startup.jsonl').open('a') as stream:
                stream.write('7\n')
            time.sleep(7)
        if root.name == 'hung_api' and (root / 'task').read_text() == 'Collect version from the running Prometheus process':
            time.sleep(30)
        cut = os.environ.get('PROMETHEUS_CUT')
        if cut and (root / 'task').read_text() == cut:
            raise AnsibleConnectionFailure('fixture connection interrupted')
        return super().exec_command(cmd, in_data=in_data, sudoable=sudoable)
