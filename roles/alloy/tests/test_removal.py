"""Run retirement tasks on /tmp fixtures; unit and apt operations are fakes.

Only fixed configuration paths are relocated in temporary task copies. Real
slurp/from_yaml/stat/assert/file form the deletion chain. A test-only path
mapping makes even a broken root-directory assertion unable to delete root.
"""
from importlib.machinery import SourceFileLoader
from pathlib import Path
import tempfile

h = SourceFileLoader('alloy_tests', str(Path(__file__).with_name('run-tests.py'))).load_module()

with tempfile.TemporaryDirectory(prefix='alloy-removal-') as tmp:
    root = Path(tmp)
    fake = root / 'unit-apt.py'
    fake.write_text('''import pathlib,sys
root=pathlib.Path(sys.argv[1]); action=sys.argv[2]
if action=='show':
 print((root/'unit').read_text())
elif action=='stop':
 if (root/'stop-fails').exists(): sys.exit(1)
 print('stopped' if not (root/'stopped').exists() else '')
 (root/'stopped').touch()
elif action=='purge':
 if (root/'purge-fails').exists(): sys.exit(1)
 package=root/'package'
 print('removed' if package.exists() else '')
 package.unlink(missing_ok=True)
 (root/'unit').write_text('not-found')
''')
    for case in ['not-found', 'loaded', 'unexpected', 'root', 'double-root', 'directory', 'stop-failure', 'purge-failure', 'check']:
        folder = root / case
        folder.mkdir()
        config_dir = folder / 'config'
        config_dir.mkdir()
        positions = folder / 'positions'
        positions.write_text('fixture')
        path = str(positions)
        if case in ['root', 'double-root']:
            path = '/' if case == 'root' else '//'
        elif case == 'directory':
            path = str(folder / 'positions-dir')
            Path(path).mkdir()
        (config_dir / 'config.yml').write_text('positions:\n  filename: ' + path + '\n')
        (folder / 'unit').write_text('unexpected' if case == 'unexpected' else 'not-found' if case == 'not-found' else 'loaded')
        (folder / 'package').touch()
        if case in ['stop-failure', 'purge-failure']:
            (folder / ('stop-fails' if case == 'stop-failure' else 'purge-fails')).touch()
        discovery = h.read('discover_promtail_positions.yml')
        next(t for t in discovery if 'ansible.builtin.slurp' in t)['ansible.builtin.slurp']['src'] = str(config_dir / 'config.yml')
        h.write(folder / 'discover_promtail_positions.yml', discovery)
        tasks = h.read('remove_promtail.yml')
        for task in tasks:
            name = task['name']
            if 'ansible.builtin.command' in task:
                h.command(task, ['/usr/bin/python3', str(fake), str(folder), 'show'])
            elif 'ansible.builtin.systemd_service' in task:
                h.command(task, ['/usr/bin/python3', str(fake), str(folder), 'stop'])
                task['changed_when'] = "'stopped' in alloy_test_stop.stdout"
                task['register'] = 'alloy_test_stop'
            elif 'ansible.builtin.apt' in task:
                h.command(task, ['/usr/bin/python3', str(fake), str(folder), 'purge'])
                task['changed_when'] = "'removed' in alloy_test_purge.stdout"
                task['register'] = 'alloy_test_purge'
            elif task.get('ansible.builtin.file', {}).get('path') == '/etc/promtail':
                task['ansible.builtin.file']['path'] = str(config_dir)
            elif name == 'Remove only the discovered positions file':
                # Preserve real file module execution while protecting root even
                # if production's refusal regresses. Expected failure must occur
                # at the unmodified assertion, never this safety destination.
                task['ansible.builtin.file']['path'] = "{{ alloy_retired_positions_path if alloy_retired_positions_path.startswith('" + str(folder) + "/') else '" + str(folder / 'forbidden-delete') + "' }}"
        h.write(folder / 'remove_promtail.yml', tasks)
        invocation = [{'name': 'Run production retirement flow', 'ansible.builtin.import_tasks': str(folder / 'remove_promtail.yml')}]
        failed = case in ['unexpected', 'root', 'double-root', 'directory', 'stop-failure', 'purge-failure']
        output = h.run(folder, 'remove-' + case, invocation, failed=failed, check=case == 'check',
                       contains=['refusing directory removal'] if case in ['root', 'double-root', 'directory'] else [])
        if failed:
            assert config_dir.exists() and (folder / 'package').exists()
            if case == 'purge-failure':
                # Position removed before the injected purge failure; retained
                # config lets the next run rediscover the same (now absent) path.
                assert not positions.exists()
                (folder / 'purge-fails').unlink()
                h.run(folder, 'remove-retry-after-purge-failure', invocation)
                assert not config_dir.exists()
            else:
                assert positions.exists()
        elif case == 'check':
            assert config_dir.exists() and positions.exists() and (folder / 'package').exists()
            assert not (folder / 'stopped').exists()
        else:
            assert not positions.exists() and not config_dir.exists() and not (folder / 'package').exists()
            output = h.run(folder, 'remove-second-' + case, invocation)
            assert 'changed=0' in output
            if case == 'not-found':
                assert not (folder / 'stopped').exists()
            else:
                assert (folder / 'stopped').exists()
