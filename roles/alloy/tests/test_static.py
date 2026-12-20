"""Safety and branch contracts complementary to localhost integration tests."""
import importlib.util
from pathlib import Path
import unittest

import yaml

ROLE = Path(__file__).resolve().parents[1]


def read(name):
    return yaml.safe_load((ROLE / 'tasks' / name).read_text())


def named(tasks, name):
    return next(task for task in tasks if task['name'] == name)


class Contracts(unittest.TestCase):
    def test_recovery_branches(self):
        recovery = read('recover.yml')
        branch = named(recovery, 'Attempt recovery using only the previous Alloy configuration')
        self.assertIn('backup_file', branch['when'])
        self.assertIn('length > 0', branch['when'])
        self.assertEqual(named(branch['block'], 'Restore and verify the previous Alloy configuration')['ansible.builtin.import_tasks'], 'restore_previous.yml')
        self.assertIn('ansible_failed_task.name', named(branch['rescue'], 'Preserve the recovery failure stage')['ansible.builtin.set_fact']['alloy_recovery_outcome'])
        final = named(recovery, 'Fail the deployment after reporting recovery and observed state')
        self.assertIn('ansible.builtin.fail', final)
        self.assertIn('alloy_recovery_outcome', final['ansible.builtin.fail']['msg'])
        self.assertIn('alloy_failure_active', final['ansible.builtin.fail']['msg'])
        self.assertIn('alloy_failure_ready', final['ansible.builtin.fail']['msg'])
        restore = read('restore_previous.yml')
        self.assertIn('ansible.builtin.copy', named(restore, 'Restore the previous Alloy configuration'))
        self.assertIn('validate', named(restore, 'Validate the restored Alloy configuration')['ansible.builtin.command']['argv'])
        self.assertEqual(named(restore, 'Restart Alloy with the restored configuration')['ansible.builtin.systemd_service']['state'], 'restarted')
        self.assertIn('ansible.builtin.assert', named(restore, 'Require the restored Alloy runtime to be healthy'))
        text = str(recovery) + str(restore)
        self.assertNotIn('stopped', text)
        self.assertNotIn("'enabled': False", text)
        self.assertNotIn('promtail', text.lower())
        # Copy/validate/restart/assert exceptions all reach the same stage-aware
        # rescue, while no-backup and successful recovery reach unconditional fail.
        self.assertNotIn('when', final)
        self.assertNotIn('ignore_errors', text)

    def test_marker_shapes(self):
        spec = importlib.util.spec_from_file_location('arrival', ROLE / 'filter_plugins/loki_arrival.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        has = module.alloy_loki_has_marker
        row = {'stream': {'job': 'ubuntu-nodes', 'host': 'monnie'}, 'values': [['123', 'marker']]}
        def payload(result):
            return {'status': 'success', 'data': {'resultType': 'streams', 'result': result}}
        self.assertTrue(has(payload([row]), 'marker'))
        self.assertTrue(has(payload([row | {'values': [['123', ' \tmarker\n']]}]), 'marker'))
        self.assertFalse(has(payload([row | {'values': [['123', 'Invoked with _raw_params=logger marker']]}]), 'marker'))
        for task_name in ['Write the deployment marker to the journal at warning priority',
                          'Require the actual marker line in Loki journal streams']:
            self.assertTrue(named(read('loki_arrival.yml'), task_name)['vars']['ansible_no_target_syslog'])
        for value in [None, [], '', {}, {'data': None}, payload([None]), payload('marker'), payload([{'stream': {}, 'values': [['123', 'marker']]}])]:
            self.assertFalse(has(value, 'marker'))
        for values in ['marker', [None], [['marker', 'other']], [['123', 'other']]]:
            self.assertFalse(has(payload([row | {'values': values}]), 'marker'))

    def test_preflight_query_contract(self):
        tasks = read('loki_preflight.yml')
        query = named(tasks, 'Require Loki query success before changing managed state')
        epoch = named(tasks, 'Read the current epoch for the Loki preflight query')
        for task in [query, epoch]:
            self.assertIs(task['check_mode'], False)
            self.assertTrue(task['vars']['ansible_no_target_syslog'])
        self.assertIn('alloy_loki_query_url', query['ansible.builtin.uri']['url'])
        self.assertIn('urlencode', query['ansible.builtin.uri']['url'])
        self.assertIn("'limit': '1'", query['ansible.builtin.uri']['url'])
        self.assertIn(".get('status') != 'success'", query['failed_when'])
        self.assertNotIn('alloy_loki_ready_url', str(tasks))

    def test_retirement_contract(self):
        tasks = read('remove_promtail.yml')
        text = str(tasks)
        self.assertNotIn('/var/lib/promtail', text)
        self.assertNotIn('/tmp/positions.yaml', text)
        stop = next(t for t in tasks if 'ansible.builtin.systemd_service' in t)
        self.assertNotIn('failed_when', stop)
        self.assertIn('not ansible_check_mode', stop['when'])
        apt = next(t for t in tasks if 'ansible.builtin.apt' in t)['ansible.builtin.apt']
        self.assertEqual(apt, {'name': 'promtail', 'state': 'absent', 'purge': True})
        names = [task['name'] for task in tasks]
        self.assertLess(names.index('Inspect the discovered positions file'),
                        names.index('Require the discovered positions target to be a file'))
        self.assertLess(names.index('Require the discovered positions target to be a file'),
                        names.index('Remove only the discovered positions file'))
        self.assertLess(names.index('Remove only the discovered positions file'),
                        names.index('Remove the retired Promtail package'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
