"""Exercise optional configuration discovery on temporary localhost fixtures."""
import copy
from pathlib import Path
import tempfile

from importlib.machinery import SourceFileLoader

helpers = SourceFileLoader('alloy_tests', str(Path(__file__).with_name('run-tests.py'))).load_module()
with tempfile.TemporaryDirectory(prefix='alloy-positions-') as tmp:
    folder = Path(tmp)
    discovery = helpers.read('discover_promtail_positions.yml')
    next(t for t in discovery if 'ansible.builtin.slurp' in t)['ansible.builtin.slurp']['src'] = str(folder / 'config.yml')
    for mode, content in [('found', 'positions:\n  filename: /fixture/positions\n'), ('missing-key', '{}'), ('null', 'positions: null'), ('malformed', '['), ('absent', None)]:
        config = folder / 'config.yml'
        config.unlink(missing_ok=True)
        if content is not None:
            config.write_text(content)
        expected = '/fixture/positions' if mode == 'found' else ''
        tasks = copy.deepcopy(discovery) + [{'name': 'Assert downstream type and value', 'ansible.builtin.assert': {'that': ['alloy_retired_positions_path is string', f'alloy_retired_positions_path == "{expected}"']}}]
        helpers.run(folder, 'positions-' + mode, tasks)
        if mode == 'found':
            helpers.run(folder, 'positions-found-check', tasks, check=True)
