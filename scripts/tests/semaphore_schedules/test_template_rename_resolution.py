"""A schedule resolves a template the catalog renames in the same run.

A class change rewrites the template name prefix ("SAFE: ..." ->
"SEMI-SAFE: ..."). The schedule catalog names the new template, while the
template list read before apply (and under --check, after it) still has the
old name. semaphore_templates_planned_view supplies the planned names.
"""
import copy
import importlib.util
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
PLUGIN = os.path.join(ROOT, 'roles/semaphore_templates/filter_plugins/semaphore_templates.py')
spec = importlib.util.spec_from_file_location('semaphore_templates', PLUGIN)
templates = importlib.util.module_from_spec(spec)
spec.loader.exec_module(templates)
sys.path.insert(0, os.path.join(ROOT, 'scripts/tests/semaphore_schedules'))
import _path_setup  # noqa: F401,E402
from semaphore_schedules import semaphore_schedules_preflight  # noqa: E402
import _fixtures as f  # noqa: E402

PLAYBOOK = 'playbooks/proxmox_patch_dryrun.yml'
SCHEDULE = 'SEMI-SAFE: Proxmox patch dry-run weekly'


def _template_row(tid, name, playbook):
    return {'id': tid, 'name': name, 'playbook': playbook, 'arguments': '[]',
            'survey_vars': '[]',
            'description': templates.semaphore_templates_build_marker(playbook)}


class TemplateRenameResolutionTests(unittest.TestCase):
    def setUp(self):
        self.catalog = [
            {'playbook': PLAYBOOK, 'class': 'SEMI-SAFE'},
            {'playbook': 'playbooks/proxmox_healthcheck.yml', 'class': 'SAFE'},
            {'playbook': 'playbooks/new_check.yml', 'class': 'SAFE'},
        ]
        self.observed = [
            _template_row(6, 'SAFE: Proxmox patch dryrun', PLAYBOOK),
            _template_row(1, 'SAFE: Proxmox healthcheck', 'playbooks/proxmox_healthcheck.yml'),
        ]
        self.diff = templates.semaphore_templates_reconcile(self.catalog, self.observed)
        self.schedules_catalog = [
            f.catalog_entry(SCHEDULE, 'SEMI-SAFE: Proxmox patch dryrun', '30 17 * * 5', True),
        ]
        self.observed_schedules = [{
            'active': True, 'cron_format': '30 17 * * 5', 'delete_after_run': False,
            'id': 30, 'name': SCHEDULE, 'project_id': 3, 'repository_id': None,
            'template_id': 6, 'tpl_name': 'SAFE: Proxmox patch dryrun', 'type': '',
        }]

    def test_class_change_is_a_changed_item_with_the_new_name(self):
        changed = {item['id']: item for item in self.diff['changed']}
        self.assertEqual(changed[6]['before']['name'], 'SAFE: Proxmox patch dryrun')
        self.assertEqual(changed[6]['after']['name'], 'SEMI-SAFE: Proxmox patch dryrun')

    def test_pre_apply_list_alone_does_not_resolve_the_renamed_template(self):
        result = semaphore_schedules_preflight(
            self.schedules_catalog, self.observed_schedules, self.observed, False)
        self.assertTrue(any('一致件数が 0 件' in e for e in result['errors']), result['errors'])

    def test_planned_view_resolves_the_renamed_template_to_the_existing_id(self):
        view = templates.semaphore_templates_planned_view(self.observed, self.diff, True)
        result = semaphore_schedules_preflight(
            self.schedules_catalog, self.observed_schedules, view, False)
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['template_ids'][SCHEDULE], 6)

    def test_old_name_no_longer_resolves_in_the_planned_view(self):
        view = templates.semaphore_templates_planned_view(self.observed, self.diff, True)
        stale = [f.catalog_entry(SCHEDULE, 'SAFE: Proxmox patch dryrun', '30 17 * * 5', True)]
        result = semaphore_schedules_preflight(stale, self.observed_schedules, view, False)
        self.assertTrue(any('一致件数が 0 件' in e for e in result['errors']), result['errors'])

    def test_unchanged_rows_keep_their_names_and_observed_is_not_mutated(self):
        before = copy.deepcopy(self.observed)
        view = templates.semaphore_templates_planned_view(self.observed, self.diff, True)
        self.assertEqual(self.observed, before)
        names = {row['id']: row['name'] for row in view}
        self.assertEqual(names[1], 'SAFE: Proxmox healthcheck')

    def test_include_new_adds_negative_placeholder_ids_only_when_asked(self):
        with_new = templates.semaphore_templates_planned_view(self.observed, self.diff, True)
        without_new = templates.semaphore_templates_planned_view(self.observed, self.diff, False)
        placeholders = [row for row in with_new if row['id'] < 0]
        self.assertEqual(placeholders, [{'id': -1, 'name': 'SAFE: New check'}])
        self.assertEqual(sorted(row['id'] for row in without_new), [1, 6])

    def test_rename_onto_a_name_another_template_still_holds_fails_closed(self):
        # Only a schedule naming the clashing name stops here. The template PUT
        # itself has no duplicate-name check; that was so before this change.
        clash = self.observed + [_template_row(9, 'SEMI-SAFE: Proxmox patch dryrun',
                                               'playbooks/other.yml')]
        diff = templates.semaphore_templates_reconcile(self.catalog, clash)
        view = templates.semaphore_templates_planned_view(clash, diff, True)
        result = semaphore_schedules_preflight(
            self.schedules_catalog, self.observed_schedules, view, False)
        self.assertTrue(any('一致件数が 2 件' in e for e in result['errors']), result['errors'])


if __name__ == '__main__':
    unittest.main()
