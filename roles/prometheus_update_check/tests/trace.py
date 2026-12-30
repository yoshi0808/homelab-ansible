"""Observe task order, effective facts, notifications, and transport cuts."""
import json
import os
from pathlib import Path

from ansible.plugins.callback import CallbackBase

# Replace only the retry scheduler's sleep for the default-window measurement.
# The real role still supplies all retry, delay, and timeout values.
if Path(os.environ['PROMETHEUS_FIXTURE']).name in ['default_wait', 'slow_start', 'slow_recovers']:
    import inspect
    import time
    original_sleep = time.sleep

    def measured_sleep(seconds):
        if inspect.currentframe().f_back.f_code.co_filename.endswith('task_executor.py'):
            root = Path(os.environ['PROMETHEUS_FIXTURE'])
            with (root / 'delays.jsonl').open('a') as stream:
                stream.write(json.dumps(seconds) + '\n')
        else:
            original_sleep(seconds)

    time.sleep = measured_sleep


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = 'aggregate'
    CALLBACK_NAME = 'trace'

    def v2_playbook_on_task_start(self, task, is_conditional):
        root = Path(os.environ['PROMETHEUS_FIXTURE'])
        (root / 'task').write_text(task.name)

    def save(self, result, status):
        root = Path(os.environ['PROMETHEUS_FIXTURE'])
        data = result._result
        row = {'task': result._task.name, 'status': status}
        if result._task.name == 'Collect version from the running Prometheus process':
            row['timeout'] = result._task.timeout
        if 'ansible_facts' in data:
            row['facts'] = data['ansible_facts']
        if result._task.name == 'Capture notification':
            row['notice'] = data.get('msg')
        with (root / 'trace.jsonl').open('a') as stream:
            stream.write(json.dumps(row) + '\n')

    def v2_runner_on_ok(self, result):
        self.save(result, 'ok')

    def v2_runner_on_failed(self, result, ignore_errors=False):
        self.save(result, 'failed')

    def v2_runner_on_unreachable(self, result):
        self.save(result, 'unreachable')
