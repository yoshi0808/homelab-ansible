#!/usr/bin/python3
"""Verify the four approved templates, the create cap of 4 and the deferred schedule."""
from pathlib import Path
import sys
import yaml

repo = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(repo / 'roles/semaphore_templates/filter_plugins'))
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
for row in catalog['semaphore_schedules_catalog']:
    assert row['template'] != 'UN-SAFE: Monitoring weekly update'
    assert row['name'] != 'UN-SAFE: Monitoring weekly update'
print('PASS: four approved template names/classes, cap=4, weekly schedule absent')
