"""Render real transaction task bodies and consume them in local Ansible only."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[3]
ROLE = ROOT / 'roles/semaphore_upgrade'


def tasks(filename):
    return yaml.safe_load((ROLE / 'tasks' / filename).read_text())


def named(filename, name):
    return next(task for task in tasks(filename) if task['name'] == name)


class MetadataTests(unittest.TestCase):
    def test_real_upgrade_rollback_metadata_jinja_and_baseline_validation(self):
        with tempfile.TemporaryDirectory(prefix='semaphore-metadata-', dir='/tmp') as tmp:
            root = Path(tmp)
            synthetic_token = 'synthetic-ansible-file-content-must-not-be-printed'
            (root / 'token').write_text(synthetic_token)
            (root / 'token').chmod(0o644)  # Always invalid, including under root.
            upgrade = named('upgrade.yml', 'Write detached transaction metadata')
            rollback = named('rollback.yml', 'Write rollback transaction metadata')
            # Production ownership is unrelated to rendering; fixtures never
            # become root. Actual content expressions remain unchanged.
            for task in (upgrade, rollback):
                task['ansible.builtin.copy']['owner'] = str(os.getuid())
                task['ansible.builtin.copy']['group'] = str(os.getgid())
            values = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
            values.update(dict(
                semaphore_upgrade_rollback=False,
                semaphore_upgrade_origin_job_id='',
                semaphore_upgrade_backup_dir=tmp + '/backup',
                semaphore_upgrade_backup_root=tmp,
                semaphore_upgrade_rollback_generation='fixture',
                semaphore_upgrade_current_db={'stat': {'uid': os.getuid(), 'gid': os.getgid(), 'mode': '0600'}},
                semaphore_upgrade_current_version='2.19.12', semaphore_upgrade_current_edition='community',
                semaphore_upgrade_current_binary={'stat': {'checksum': 'old'}},
                semaphore_upgrade_query_user_raw={'stdout': 'consumer'},
                semaphore_upgrade_query_baseline_keys=['id', 'name'],
                semaphore_upgrade_reading_path_available=True,
                semaphore_upgrade_service_owner={'stdout': 'owner'},
                semaphore_upgrade_baseline_raw={'stdout_lines': ['1', '0', '0']},
                semaphore_upgrade_notifications_suppressed=True,
                semaphore_upgrade_skip_reading_path_check=False,
                semaphore_upgrade_smoke_template_id=11,
                semaphore_upgrade_smoke_token_file=tmp + '/token',
                semaphore_upgrade_rollback_query_baseline_keys=['id', 'name', 'new_in_running_version'],
                semaphore_upgrade_rollback_query_user_raw={'stdout': 'consumer'},
                semaphore_upgrade_rollback_service_owner={'stdout': 'owner'},
                semaphore_upgrade_rollback_reading_path_available=True,
            ))
            # No role execution: only copy/slurp/set_fact/assert and the
            # baseline validator. Nothing can download, restart, or notify.
            workflow = [
                {'name': 'Create fixture directories', 'ansible.builtin.file': {
                    'path': '{{ item }}', 'state': 'directory', 'mode': '0700'},
                 'loop': [tmp + '/backup', tmp + '/fixture-pre-rollback']},
                upgrade,
                {'name': 'Read generated upgrade metadata', 'ansible.builtin.slurp': {
                    'src': tmp + '/backup/transaction.json'}, 'register': 'saved'},
                {'name': 'Consume omitted smoke configuration', 'ansible.builtin.assert': {'that': [
                    "'smoke' not in (saved.content | b64decode | from_json)",
                    "(saved.content | b64decode | from_json).query_baseline_keys is sequence",
                    "(saved.content | b64decode | from_json).query_baseline_keys | length == 2"]}},
                named('configure_smoke.yml', 'Build optional detached smoke configuration with a token path only'),
                upgrade,
                {'name': 'Read opt-in metadata', 'ansible.builtin.slurp': {
                    'src': tmp + '/backup/transaction.json'}, 'register': 'saved'},
                {'name': 'Use the saved generation as rollback source', 'ansible.builtin.set_fact': {
                    'semaphore_upgrade_rollback_source': '{{ saved.content | b64decode | from_json }}'}},
                {'name': 'Consume smoke values and their actual types', 'ansible.builtin.assert': {'that': [
                    'semaphore_upgrade_rollback_source.smoke is mapping',
                    'semaphore_upgrade_rollback_source.smoke.template_id is integer',
                    'semaphore_upgrade_rollback_source.smoke.timeout is integer',
                    'semaphore_upgrade_rollback_source.smoke.api_timeout is integer',
                    'semaphore_upgrade_rollback_source.smoke.timeout <= 600',
                    'semaphore_upgrade_rollback_source.smoke.token_file | length > 0',
                    "'token' not in semaphore_upgrade_rollback_source.smoke"]}},
                {'name': 'Validate the saved rollback baseline', 'ansible.builtin.include_tasks': str(ROLE / 'tasks/validate_rollback_baseline.yml')},
                rollback,
                {'name': 'Read rollback metadata', 'ansible.builtin.slurp': {
                    'src': tmp + '/fixture-pre-rollback/rollback.json'}, 'register': 'rolled'},
                {'name': 'Consume target and recovery baselines', 'ansible.builtin.assert': {'that': [
                    "'smoke' not in (rolled.content | b64decode | from_json)",
                    "(rolled.content | b64decode | from_json).query_baseline_keys == ['id', 'name']",
                    '(rolled.content | b64decode | from_json).pre_rollback_query_baseline_keys | length == 3']}},
                {'name': 'Model a legacy generation with an explicit reading-path skip', 'ansible.builtin.set_fact': {
                    'semaphore_upgrade_rollback_source': {'current_version': '2.19.12', 'service_owner': 'semaphore'},
                    'semaphore_upgrade_rollback_reading_path_available': False,
                    'semaphore_upgrade_rollback_query_baseline_keys': []}},
                rollback,
                {'name': 'Read legacy rollback metadata', 'ansible.builtin.slurp': {
                    'src': tmp + '/fixture-pre-rollback/rollback.json'}, 'register': 'legacy'},
                {'name': 'Consume the skipped legacy metadata', 'ansible.builtin.assert': {'that': [
                    '(legacy.content | b64decode | from_json).query_baseline_keys == []',
                    '(legacy.content | b64decode | from_json).skip_reading_path_check is sameas true']}},
            ]
            for invalid in ({}, {'query_baseline_keys': []}, {'query_baseline_keys': 'id'},
                            {'query_baseline_keys': {'id': True}}, {'query_baseline_keys': [1]},
                            {'query_baseline_keys': ['']}):
                workflow.extend([
                    {'name': 'Choose an invalid or absent saved baseline', 'ansible.builtin.set_fact': {
                        'semaphore_upgrade_rollback_source': invalid, 'fixture_rejected': False}},
                    {'name': 'Require invalid baseline to fail closed', 'block': [
                        {'name': 'Try the real baseline validator', 'ansible.builtin.include_tasks': str(ROLE / 'tasks/validate_rollback_baseline.yml')}],
                     'rescue': [{'name': 'Record expected rejection', 'ansible.builtin.set_fact': {'fixture_rejected': True}}]},
                    {'name': 'Consume the rejection', 'ansible.builtin.assert': {'that': 'fixture_rejected'}},
                ])
            workflow.extend([
                {'name': 'Explicitly skip missing baseline verification', 'ansible.builtin.set_fact': {
                    'semaphore_upgrade_skip_reading_path_check': True, 'semaphore_upgrade_rollback_source': {}}},
                {'name': 'Exercise explicit skip', 'ansible.builtin.include_tasks': str(ROLE / 'tasks/validate_rollback_baseline.yml')},
                {'name': 'Check token metadata without exposing file contents', 'block': [
                    {'name': 'Exercise complete smoke configuration with an invalid token mode',
                     'ansible.builtin.include_tasks': str(ROLE / 'tasks/configure_smoke.yml')}],
                 'rescue': [{'name': 'Record invalid token rejection', 'ansible.builtin.set_fact': {'fixture_token_rejected': True}}]},
                {'name': 'Require invalid token rejection', 'ansible.builtin.assert': {
                    'that': 'fixture_token_rejected | default(false)'}},
            ])
            playbook = root / 'test.yml'
            playbook.write_text(yaml.safe_dump([dict(name='Exercise transaction metadata locally', hosts='localhost',
                                                     connection='local', gather_facts=False, vars=values, tasks=workflow)]))
            outcome = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook)], cwd=ROOT,
                                     text=True, capture_output=True, timeout=90)
            (root / 'output.log').write_text(outcome.stdout + outcome.stderr)
            self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
            self.assertNotIn(synthetic_token, outcome.stdout + outcome.stderr)
            transaction = json.loads((root / 'backup/transaction.json').read_text())
            self.assertIn('Smoke token must be a root-owned regular file with mode 0600.', outcome.stdout)
            self.assertEqual(transaction['query_baseline_keys'], ['id', 'name'])
            restored = json.loads((root / 'fixture-pre-rollback/rollback.json').read_text())
            self.assertEqual(restored['query_baseline_keys'], [])
            self.assertTrue(restored['skip_reading_path_check'])


if __name__ == '__main__':
    unittest.main()
