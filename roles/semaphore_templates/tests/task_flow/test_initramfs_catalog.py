"""The fixed wrapper identity must match the rendered catalog and survey."""
import importlib.machinery
import importlib.util
from pathlib import Path
import unittest

import yaml

REPO = Path(__file__).resolve().parents[4]


def module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    value = importlib.util.module_from_spec(spec)
    loader.exec_module(value)
    return value


class InitramfsCatalogTests(unittest.TestCase):
    def test_catalog_identity_and_single_node_survey_match_wrapper(self):
        catalog = yaml.safe_load((REPO / 'roles/semaphore_templates/defaults/main.yml').read_text())
        wrapper = module('wrapper_contract', REPO / 'docs/ai/reviews/initramfs_rebuild_reboot/operator-runtime-patch/bin/semaphore-initramfs-reboot')
        filters = module('catalog_contract', REPO / 'roles/semaphore_templates/filter_plugins/semaphore_templates.py')
        entries = [entry for entry in catalog['semaphore_templates_catalog'] if entry['playbook'] == wrapper.PLAYBOOK]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(filters.semaphore_templates_render_name(entry), wrapper.TEMPLATE_NAME)
        self.assertEqual(entry['class'], 'UN-SAFE')
        self.assertEqual(entry.get('arguments', []), [])
        survey = {field['name']: field for field in entry['survey_vars']}
        self.assertEqual(set(survey), {'target_host', 'initramfs_rebuild_reboot_confirm', 'initramfs_rebuild_reboot_phase'})
        self.assertTrue(all(field['required'] for field in survey.values()))
        self.assertEqual([row['value'] for row in survey['target_host']['values']], list(wrapper.NODES))
        self.assertNotIn('default_value', survey['target_host'])
        self.assertNotIn('default_value', survey['initramfs_rebuild_reboot_confirm'])
        self.assertEqual([row['value'] for row in survey['initramfs_rebuild_reboot_phase']['values']], ['rebuild', 'post'])


if __name__ == '__main__':
    unittest.main()
