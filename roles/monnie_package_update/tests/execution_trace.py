"""Record resolved transports and outcomes, without task arguments or output."""
import json
import os
from pathlib import Path

from ansible.plugins.callback import CallbackBase


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = 'aggregate'
    CALLBACK_NAME = 'execution_trace'
    CALLBACK_NEEDS_ENABLED = True

    def v2_playbook_on_task_start(self, task, is_conditional):
        (Path(os.environ['WEEKLY_FIXTURE']) / 'current-task').write_text(task.name)

    def record(self, result, status):
        task = result._task
        delegated = result._result.get('_ansible_delegated_vars', {})
        row = {'task': task.name, 'action': task.action, 'status': status,
               'connection': delegated.get('ansible_connection', 'local' if task.delegate_to == 'localhost' or result._host.name == 'localhost' else task.connection or 'marked_remote'),
               'delegate': delegated.get('ansible_delegated_host', ''),
               'host': result._host.name, 'play': str(task.get_play().name),
               'role': task._role.get_name() if task._role else ''}
        with (Path(os.environ['WEEKLY_FIXTURE']) / 'tasks.jsonl').open('a') as stream:
            stream.write(json.dumps(row) + '\n')

    def v2_runner_on_ok(self, result):
        if not result._task.loop:
            self.record(result, 'ok')

    def v2_runner_on_failed(self, result, ignore_errors=False):
        if not result._task.loop:
            self.record(result, 'failed')

    def v2_runner_on_unreachable(self, result):
        self.record(result, 'unreachable')

    def v2_runner_item_on_ok(self, result):
        self.record(result, 'ok')

    def v2_runner_item_on_failed(self, result):
        self.record(result, 'failed')
