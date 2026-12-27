"""Consume the production Jinja/guards in local Ansible; no become, APIs or services."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[3]
UPGRADE = ROOT / 'roles/semaphore_upgrade'
WEEKLY = ROOT / 'roles/semaphore_upgrade_weekly'


def named(directory, file, name):
    return next(t for t in yaml.safe_load((directory / 'tasks' / file).read_text()) if t['name'].split('  #')[0] == name)


class AnsibleGuards(unittest.TestCase):
    def run_tasks(self, tasks, variables=None, check=False):
        with tempfile.TemporaryDirectory(prefix='weekly-ansible-', dir='/tmp') as tmp:
            path = Path(tmp) / 'fixture.yml'
            path.write_text(yaml.safe_dump([{'name': 'Local production expressions', 'hosts': 'localhost',
                                            'connection': 'local', 'gather_facts': False, 'become': False,
                                            'vars': variables or {}, 'tasks': tasks}], allow_unicode=True))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(path)] + (['--check'] if check else []), cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

    def test_delegate_transport_uses_inventory_and_production_play(self):
        from ansible import context, constants as C
        from ansible.module_utils.common.collections import ImmutableDict
        from unittest.mock import patch
        from ansible.plugins.loader import init_plugin_loader
        init_plugin_loader()
        from ansible.parsing.dataloader import DataLoader
        from ansible.inventory.manager import InventoryManager
        from ansible.vars.manager import VariableManager
        from ansible.playbook.play import Play
        from ansible.playbook.task import Task
        from ansible.playbook.play_context import PlayContext
        from ansible.template import Templar
        production = yaml.safe_load((ROOT / 'playbooks/semaphore_upgrade_weekly.yml').read_text())
        discovery = next(p for p in production if p['hosts'] == 'quory')
        self.assertNotIn('connection', discovery)
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            inventory_file = Path(tmp) / 'inventory.yml'
            inventory_file.write_text(yaml.safe_dump({'all': {'hosts': {
                'fixture_controller': {'ansible_connection': 'local'},
                'fixture_peer': {'ansible_host': 'fixture-peer.invalid'}}}}))
            loader = DataLoader()
            inventory = InventoryManager(loader=loader, sources=[str(inventory_file)])
            manager = VariableManager(loader=loader, inventory=inventory)
            play = Play.load({'hosts': 'fixture_controller', **{k: v for k, v in discovery.items() if k == 'connection'}},
                             loader=loader, variable_manager=manager)
            for peer, transport in [('fixture_peer', 'ssh'), ('fixture_controller', 'local')]:
                task = Task.load({'delegate_to': peer, 'ansible.builtin.debug': {'msg': 'transport only'}}, loader=loader)
                values = manager.get_vars(play=play, host=inventory.get_host('fixture_controller'), task=task)
                values['ansible_delegated_vars'] = {peer: manager.get_vars(host=inventory.get_host(peer))}
                with patch.object(context, 'CLIARGS', ImmutableDict(connection=C.DEFAULT_TRANSPORT)):
                    resolved = PlayContext(play=play).set_task_and_variable_override(task, values, Templar(loader=loader, variables=values))
                self.assertEqual(resolved.connection, transport)
                if peer == 'fixture_peer': self.assertEqual(resolved.remote_addr, 'fixture-peer.invalid')
            real_inventory = InventoryManager(loader=loader, sources=[str(ROOT / 'inventories/homelab')])
            real_manager = VariableManager(loader=loader, inventory=real_inventory)
            self.assertNotIn('ansible_connection', real_manager.get_vars(host=real_inventory.get_host('ansy')))
            loader.cleanup_all_tmp_files()

    def test_weekly_requires_independent_id(self):
        task = yaml.safe_load((ROOT / 'playbooks/semaphore_upgrade_weekly.yml').read_text())[0]['tasks'][0]
        import copy
        task = copy.deepcopy(task)
        task['ansible.builtin.assert']['that'] = [x for x in task['ansible.builtin.assert']['that'] if 'SEMAPHORE_TASK_ID' in x]
        # Use the actual assert with controlled controller environments.
        for value, accepted in [('', False), ('17', True)]:
            with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
                path = Path(tmp) / 'entry.yml'
                path.write_text(yaml.safe_dump([{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False, 'tasks': [task]}]))
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(path)], cwd=ROOT,
                                        env={**os.environ, 'SEMAPHORE_TASK_ID': value}, capture_output=True)
                self.assertEqual(result.returncode == 0, accepted)

    def test_ansy_wait_and_uncertain_cleanup_guard(self):
        tasks = yaml.safe_load((WEEKLY / 'tasks/ansy.yml').read_text())[0]
        wait = next(t for t in tasks['block'] if t['name'] == 'Bound the wait beyond all detached timed phases')
        cleanup = tasks['always'][0]
        check = {'name': 'Verify conservative wait', 'ansible.builtin.assert': {'that': ['semaphore_upgrade_weekly_wait_seconds | int > 600 + 2*600 + 2*120 + 10']}}
        self.run_tasks([wait, check], {'semaphore_upgrade_job_wait_timeout': 600, 'semaphore_upgrade_smoke_timeout': 600,
                                      'semaphore_upgrade_health_timeout': 120, 'semaphore_upgrade_smoke_api_timeout': 10})
        for handed, received, expected in [(True, False, False), (True, True, True), (False, False, True)]:
            self.run_tasks([{'name': 'Consume cleanup guard', 'ansible.builtin.assert': {'that': [
                '(' + cleanup['when'] + ') == ' + str(expected).lower()]}}],
                {'semaphore_upgrade_weekly_handed_off': handed, 'semaphore_upgrade_weekly_result_received': received})

    def test_real_result_wait_retries_missing_file_and_rescue_preserves_token(self):
        import copy
        import threading
        production = yaml.safe_load((WEEKLY / 'tasks/ansy.yml').read_text())[0]
        wait = next(t for t in production['block'] if t['name'] == "Await this transaction's result without trusting an old file")
        receipt = next(t for t in production['block'] if t['name'] == 'Record confirmed detached completion')
        for succeeds in (True, False):
            with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
                result_file = Path(tmp) / 'result'
                local_wait = copy.deepcopy(wait)
                if not succeeds: local_wait['delay'] = 0
                cleanup = {'name': 'Observe guarded revocation', 'ansible.builtin.set_fact': {'fixture_revoked': True},
                           'when': production['always'][0]['when']}
                flow = [
                    {'name': 'Provide only an in-memory controller plan', 'ansible.builtin.add_host': {
                        'name': 'quory', 'semaphore_upgrade_weekly_plan': {'skip_ansy': False, 'ansy_transaction': 'fixture'}}},
                    {'name': 'Wait and observe rescue', 'block': [local_wait, receipt],
                     'rescue': [{'name': 'Observe uncertain result', 'ansible.builtin.set_fact': {'fixture_rescued': True}}],
                     'always': [cleanup]},
                    {'name': 'Consume wait outcome', 'ansible.builtin.assert': {'that': [
                        'fixture_revoked | default(false) == ' + str(succeeds).lower(),
                        'fixture_rescued | default(false) == ' + str(not succeeds).lower(),
                        'semaphore_upgrade_weekly_ansy_result.attempts | int >= 2' if succeeds else 'semaphore_upgrade_weekly_ansy_result.failed']}}
                ]
                timer = threading.Timer(4, lambda: result_file.write_text('{"transaction":"fixture"}')) if succeeds else None
                if timer: timer.start()
                try:
                    self.run_tasks(flow, {'semaphore_upgrade_weekly_result_file': str(result_file),
                        'semaphore_upgrade_weekly_wait_seconds': 9 if succeeds else 0,
                        'semaphore_upgrade_weekly_handed_off': True, 'semaphore_upgrade_weekly_result_received': False})
                finally:
                    if timer: timer.cancel(); timer.join()

    def test_prepare_mode_conflict_and_check_only(self):
        import copy
        guard = copy.deepcopy(yaml.safe_load((ROOT / 'playbooks/semaphore_upgrade_weekly.yml').read_text())[0]['tasks'][0])
        guard['ansible.builtin.assert']['that'] = [guard['ansible.builtin.assert']['that'][0]]
        self.run_tasks([{'name': 'Reject contradictory modes', 'block': [guard], 'rescue': [
            {'name': 'Observe conflict', 'ansible.builtin.set_fact': {'rejected': True}}]},
            {'name': 'Require rejection', 'ansible.builtin.assert': {'that': 'rejected'}}],
            {'quory_prepare_only': True, 'proceed_to_quory': True})
        tasks = yaml.safe_load((WEEKLY / 'tasks/main.yml').read_text())
        display = next(t for t in tasks if t['name'] == 'Show weekly stages in check mode')
        skipped = [t for t in tasks if t['name'] in ['Prepare quory and test its registered connection only', 'Discover the weekly candidate']]
        output = self.run_tasks([display] + skipped, {'quory_prepare_only': True}, check=True)
        self.assertIn('Would provision quory', output)

    def test_weekly_defaults_resolve_shared_paths_and_names(self):
        defaults = yaml.safe_load((WEEKLY / 'defaults/main.yml').read_text())
        defaults['role_path'] = str(WEEKLY)
        self.run_tasks([{'name': 'Consume shared defaults', 'ansible.builtin.assert': {'that': [
            'semaphore_upgrade_weekly_state_root == semaphore_upgrade_weekly_upgrade_defaults.semaphore_upgrade_state_root',
            'semaphore_upgrade_weekly_config_path == semaphore_upgrade_weekly_upgrade_defaults.semaphore_upgrade_config',
            'semaphore_upgrade_weekly_inventory_name == semaphore_upgrade_weekly_template_defaults.semaphore_templates_inventory_name',
            'semaphore_upgrade_weekly_admin_token_file | length > 0',
            'semaphore_upgrade_weekly_result_file | length > 0']}}], defaults)

    def test_shared_provision_input_types_for_prepare_and_upgrade(self):
        import copy
        defaults = yaml.safe_load((WEEKLY / 'defaults/main.yml').read_text())
        defaults['role_path'] = str(WEEKLY)
        for transaction in ('', 'a' * 32):
            with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
                task = copy.deepcopy(yaml.safe_load((WEEKLY / 'tasks/provision_inputs.yml').read_text())[0])
                task['ansible.builtin.copy'].update(owner=str(os.getuid()), group=str(os.getgid()))
                self.run_tasks([task, {'name': 'Read helper inputs', 'ansible.builtin.slurp': {'src': tmp + '/inputs'}, 'register': 'inputs'},
                    {'name': 'Consume helper inputs', 'ansible.builtin.assert': {'that': [
                        '(inputs.content | b64decode | from_json).smoke_timeout is integer',
                        '(inputs.content | b64decode | from_json).transaction == semaphore_upgrade_weekly_transaction',
                        '(inputs.content | b64decode | from_json).token_file is string']}}],
                    {**defaults, 'semaphore_upgrade_weekly_run_file': tmp + '/inputs', 'semaphore_upgrade_weekly_transaction': transaction})

    def test_origin_identity_and_other_jobs_matrix(self):
        classify = named(UPGRADE, 'upgrade_diagnose.yml', 'Classify the current upgrade job explicitly')
        preflight = named(UPGRADE, 'upgrade_diagnose.yml', 'Require no other running job and at most this one upgrade job')
        normalize = named(UPGRADE, 'capture_origin.yml', 'Select active upgrade job IDs from consumer output')
        rows = named(UPGRADE, 'capture_origin.yml', 'Normalize active upgrade job IDs from the selected reading path')
        guard = named(UPGRADE, 'capture_origin.yml', 'Reject ambiguous launching job identity')
        preserve = named(UPGRADE, 'capture_origin.yml', 'Preserve launching job identity for detached observation')
        manual = '7|Upgrade|playbooks/semaphore_upgrade.yml|running|start'
        weekly = '7|Weekly|playbooks/semaphore_upgrade_weekly.yml|running|start'
        unrelated = '9|Other|playbooks/other.yml|running|start'
        stale = manual.replace('7|', '8|', 1)
        workflow = []
        for description, launched, current_id, observed, expect_ok in [
                ('manual', True, '7', [manual], True), ('weekly', True, '7', [weekly], True),
                ('empty ID multiple', True, '', [manual, stale], False), ('empty ID zero', True, '', [], False),
                ('CLI', False, '', [], True), ('CLI with stale row', False, '', [manual], False),
                ('multiple', True, '7', [manual, stale], False), ('unrelated', True, '9', [unrelated], False),
                ('unrelated plus stale', True, '9', [stale, unrelated], False),
                ('single revived stale', True, '7', [stale], False), ('no independent ID', True, '', [manual], True),
                ('rollback no independent ID', True, '', [manual], True),
                ('missing origin', True, '7', [], False), ('other plus current', True, '7', [manual, unrelated], False)]:
            setup = {'name': 'Set fixture ' + description, 'ansible.builtin.set_fact': {
                'semaphore_upgrade_reading_path_available': True, 'semaphore_upgrade_origin_reading_path_available': True,
                'semaphore_upgrade_launched_by_semaphore': launched, 'semaphore_upgrade_controller_job_id': current_id,
                'semaphore_upgrade_running_jobs_raw': {'stdout_lines': observed},
                'semaphore_upgrade_origin_api_rows': {'stdout_lines': observed}, 'fixture_rejected': False}}
            attempt = {'name': 'Evaluate production decisions ' + description, 'block': [classify, preflight, normalize, rows, guard, preserve],
                       'rescue': [{'name': 'Observe expected failure', 'ansible.builtin.set_fact': {'fixture_rejected': True}}]}
            check = {'name': 'Consume decision ' + description, 'ansible.builtin.assert': {'that': ['fixture_rejected == ' + ('false' if expect_ok else 'true')]}}
            workflow.extend([setup, attempt, check])
        self.run_tasks(workflow)

    def test_manual_downgrade_and_same_new_versions(self):
        guard = named(UPGRADE, 'upgrade_diagnose.yml', 'Refuse an accidental downgrade through the upgrade entry')
        workflow = []
        for current, target, accepted in [('2.20.26', '2.20.23', False), ('2.20.26', '2.20.26', True), ('2.20.23', '2.20.26', True)]:
            workflow.extend([
                {'name': 'Set versions', 'ansible.builtin.set_fact': {'semaphore_upgrade_current_version': current, 'semaphore_upgrade_target_version': target, 'rejected': False}},
                {'name': 'Evaluate production downgrade guard', 'block': [guard], 'rescue': [{'name': 'Observe rejection', 'ansible.builtin.set_fact': {'rejected': True}}]},
                {'name': 'Consume downgrade decision', 'ansible.builtin.assert': {'that': ['rejected == ' + ('false' if accepted else 'true')]}},
            ])
        self.run_tasks(workflow)
        main = yaml.safe_load((UPGRADE / 'tasks/main.yml').read_text())
        self.assertEqual(next(t for t in main if t['name'] == 'Diagnose Semaphore upgrade')['when'], 'not (semaphore_upgrade_rollback | bool)')
        self.assertEqual(next(t for t in main if t['name'] == 'Diagnose Semaphore rollback')['when'], 'semaphore_upgrade_rollback | bool')

    def test_weekly_metadata_types_and_ansy_notification_override(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            metadata = named(UPGRADE, 'upgrade.yml', 'Write detached transaction metadata')
            metadata['ansible.builtin.copy'].update(owner=str(os.getuid()), group=str(os.getgid()))
            defaults = yaml.safe_load((UPGRADE / 'defaults/main.yml').read_text())
            defaults.update({
                'inventory_hostname': 'ansy', 'semaphore_upgrade_backup_dir': tmp,
                'semaphore_upgrade_origin_job_id': '', 'semaphore_upgrade_current_db': {'stat': {'uid': 1000, 'gid': 1000, 'mode': '0600'}},
                'semaphore_upgrade_current_version': '2.20.23', 'semaphore_upgrade_current_edition': 'community',
                'semaphore_upgrade_current_binary': {'stat': {'checksum': 'a' * 64}},
                'semaphore_upgrade_query_user_raw': {'stdout': ''}, 'semaphore_upgrade_query_baseline_keys': [],
                'semaphore_upgrade_reading_path_available': False, 'semaphore_upgrade_service_owner': {'stdout': 'owner'},
                'semaphore_upgrade_baseline_raw': {'stdout_lines': ['1', '0', '0']},
                'semaphore_upgrade_weekly_config': {'weekly': True, 'weekly_project_id': 1, 'host': 'ansy', 'config': '/fixture/config',
                    'weekly_state_root': '/fixture/state', 'backup_root': '/fixture/backups', 'work_root': '/fixture/work', 'transaction': 'b' * 32},
                'skip_notifications': False,
            })
            self.run_tasks([
                named(UPGRADE, 'main.yml', 'Decide detached notification suppression in Ansible'), metadata,
                {'name': 'Read generated metadata', 'ansible.builtin.slurp': {'src': tmp + '/transaction.json'}, 'register': 'saved'},
                {'name': 'Consume transaction types and suppression', 'ansible.builtin.assert': {'that': [
                    '(saved.content | b64decode | from_json).weekly is boolean', '(saved.content | b64decode | from_json).weekly_project_id is integer',
                    '(saved.content | b64decode | from_json).skip_notifications is sameas true',
                    '(saved.content | b64decode | from_json).transaction | length == 32',
                    '(saved.content | b64decode | from_json).host == "ansy"',
                    '"smoke" not in (saved.content | b64decode | from_json)']}},
            ], defaults)


if __name__ == '__main__': unittest.main()
