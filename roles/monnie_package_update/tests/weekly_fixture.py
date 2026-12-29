"""Shared network-free transport configuration and execution assertions."""
import json
import os
from pathlib import Path

TESTS = Path(__file__).resolve().parent


def environment(root):
    plugins = root / 'plugins'
    (plugins / 'connection').mkdir(parents=True)
    (plugins / 'callback').mkdir()
    (plugins / 'connection/marked_remote.py').symlink_to(TESTS / 'marked_remote.py')
    (plugins / 'callback/execution_trace.py').symlink_to(TESTS / 'execution_trace.py')
    config = root / 'ansible.cfg'
    config.write_text('[defaults]\ntransport = marked_remote\n'
                      'interpreter_python = /usr/bin/python3\n'
                      'retry_files_enabled = False\n')
    return {**os.environ, 'WEEKLY_FIXTURE': str(root), 'WEEKLY_CASE': root.name,
            'ANSIBLE_CONFIG': str(config), 'ANSIBLE_CONNECTION_PLUGINS': str(plugins / 'connection'),
            'ANSIBLE_CALLBACK_PLUGINS': str(plugins / 'callback'),
            'ANSIBLE_CALLBACKS_ENABLED': 'execution_trace', 'ANSIBLE_PIPELINING': 'true',
            'ANSIBLE_LOCAL_TEMP': str(root / 'local-tmp')}


def rows(root, name):
    path = root / name
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def assert_routing(root):
    tasks = rows(root, 'tasks.jsonl')
    remote = [row for row in tasks if row['connection'] == 'marked_remote']
    assert remote or rows(root, 'transport.jsonl') or any(row['task'] in ['Require quory', 'Require complete readable history and no conflicting patch activity']
                         and row['status'] == 'failed' for row in tasks), root
    for row in tasks:
        if row['task'] in ['Read controller hostname', 'Query running and failed Semaphore tasks on the controller',
                           'Save fixture summary without contacting Slack', 'Save rendered summary']:
            assert row['connection'] == 'local', row
        if row['task'] in ['Read target hostname on the product connection',
                           'Require all five services active before updating anything',
                           'Acquire shared mutation lock on the target', 'Remove owned lock',
                           'Confirm lock absence before finalizing the result', 'Observe Prometheus dedicated lock after role completion',
                           'Execute apt role fixture through the applied transport',
                           'Execute Prometheus role fixture through the applied transport']:
            assert row['connection'] == 'marked_remote' or row['status'] == 'unreachable', row
    return tasks
