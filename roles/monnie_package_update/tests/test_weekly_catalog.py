#!/usr/bin/python3
"""Verify the four approved templates, the create cap of 4 and the weekly schedule."""
from pathlib import Path
import sys
import yaml

repo = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(repo / 'roles/semaphore_templates/filter_plugins'))
from semaphore_schedules import (semaphore_schedules_canonical_environment, semaphore_schedules_create_count,
                                 semaphore_schedules_desired, semaphore_schedules_preflight)
from semaphore_templates import semaphore_templates_render_name

catalog = yaml.safe_load((repo / 'roles/semaphore_templates/defaults/main.yml').read_text())
paths = ['playbooks/monnie_package_update.yml', 'playbooks/monitoring_weekly_update.yml']
templates = [row for row in catalog['semaphore_templates_catalog'] if row['playbook'] in paths]
assert len(templates) == 4
assert {semaphore_templates_render_name(row): row['class'] for row in templates} == {
    'SEMI-SAFE: Monnie package update (check)': 'SEMI-SAFE',
    'UN-SAFE: Monnie package update (apply)': 'UN-SAFE',
    'UN-SAFE: Monnie package update (rollback)': 'UN-SAFE',
    'UN-SAFE: Monitoring weekly update': 'UN-SAFE',
}
assert catalog['semaphore_reconcile_max_creates'] == 4
name = 'UN-SAFE: Monitoring weekly update'
schedules = catalog['semaphore_schedules_catalog']
# Only the weekly entry may be scheduled, once; apply and rollback stay manual.
rows = [row for row in schedules if 'onnie package update' in row['template'] or name in (row['template'], row['name'])]
assert rows == [{'name': name, 'template': name, 'cron': '0 9 * * 6', 'active': True, 'task_params': {'environment': '{}'}}]
# As on production: every other schedule and all templates exist, so exactly one is created.
others = [{'id': i, 'name': row['name']} for i, row in enumerate(schedules) if row['name'] != name]
existing = {row['template'] for row in schedules if row['name'] != name}
observed = [{'id': i, 'name': title} for i, title in enumerate(
    existing | {semaphore_templates_render_name(row) for row in templates})]
for row in schedules:
    if '{{' in row['task_params']['environment']:  # rendered by Ansible in the real run
        row['task_params'] = {'environment': semaphore_schedules_canonical_environment()}
assert semaphore_schedules_preflight(schedules, others, observed, closed_world=True)['errors'] == []
assert semaphore_schedules_create_count(schedules, others) == 1
assert semaphore_schedules_desired(rows[0], 1, canonical=True)['active'] is True
assert semaphore_schedules_desired(rows[0], 1, canonical=False)['active'] is False
print('PASS: four approved template names/classes, cap=4, one Saturday 09:00 schedule, inactive off production')
