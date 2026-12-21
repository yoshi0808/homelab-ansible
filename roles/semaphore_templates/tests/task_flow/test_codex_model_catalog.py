"""Check the real setup catalog's optional Codex model surveys."""
from pathlib import Path
import unittest

import yaml

REPO = Path(__file__).resolve().parents[4]


class CodexModelCatalogTests(unittest.TestCase):
    def test_optional_model_surveys(self):
        catalog = yaml.safe_load((REPO / 'roles/semaphore_templates/defaults/main.yml').read_text())
        for role in ('incident_inspect', 'recovery_exec'):
            entries = [entry for entry in catalog['semaphore_templates_catalog']
                       if entry['playbook'] == f'playbooks/{role}_setup.yml']
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]['survey_vars'], [{
                'name': f'{role}_codex_model_override',
                'title': 'codex model override(空=既定)'}])


if __name__ == '__main__':
    unittest.main()
