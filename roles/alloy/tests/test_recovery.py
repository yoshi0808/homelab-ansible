"""Run production recovery flow with operations replaced in temporary copies.

No production escape hatch: copy/validate/restart/observations are fixture
commands or facts here. Real systemd, package, journal and HTTP are never used.
"""
from importlib.machinery import SourceFileLoader
from pathlib import Path
import tempfile

h = SourceFileLoader('alloy_tests', str(Path(__file__).with_name('run-tests.py'))).load_module()
with tempfile.TemporaryDirectory(prefix='alloy-recovery-') as tmp:
    folder = Path(tmp)
    for fault in ['no-backup', 'success', 'copy', 'validate', 'restart', 'health', 'cleanup']:
        restore = h.read('restore_previous.yml')
        expected = ''
        for task in restore:
            name = task['name']
            kind = ('copy' if name.startswith('Restore the previous') else
                    'validate' if name.startswith('Validate the restored') else
                    'restart' if name.startswith('Restart Alloy') else '')
            if kind:
                h.command(task, ['/usr/bin/false' if fault == kind else '/usr/bin/true'])
                if fault == kind:
                    expected = name
            elif 'ansible.builtin.command' in task:
                h.command(task, ['/usr/bin/printf', 'active' if 'active state' in name else '123' if 'epoch' in name else ''])
            elif 'ansible.builtin.uri' in task:
                register = task.pop('register')
                del task['ansible.builtin.uri']
                task['ansible.builtin.set_fact'] = {register: {'status': 200}}
            elif 'ansible.builtin.pause' in task:
                del task['ansible.builtin.pause']
                task['ansible.builtin.debug'] = {'msg': 'fixture settle'}
            elif 'ansible.builtin.assert' in task and fault == 'health':
                task['ansible.builtin.assert']['that'] = [False]
                expected = name
        h.write(folder / 'restore_previous.yml', restore)
        recover = h.read('recover.yml')
        for task in recover:
            if 'ansible.builtin.command' in task:
                h.command(task, ['/usr/bin/printf', 'active'])
            elif 'ansible.builtin.uri' in task:
                register = task.pop('register')
                del task['ansible.builtin.uri']
                task['ansible.builtin.set_fact'] = {register: {'status': 200}}
        backup = folder / 'backup'
        backup.write_text('fixture')
        if fault == 'cleanup':
            branch = next(t for t in recover if t['name'] == 'Attempt recovery using only the previous Alloy configuration')
            cleanup = next(t for t in branch['block'] if t['name'] == 'Remove the consumed Alloy template backup after recovery')
            h.command(cleanup, ['/usr/bin/false'])
        h.write(folder / 'recover.yml', recover)
        tasks = [{'name': 'Deployment simulation', 'block': [{'name': 'New arrival failed', 'ansible.builtin.fail': {'msg': 'fixture'}}],
                  'rescue': [{'name': 'Production recovery', 'ansible.builtin.import_tasks': str(folder / 'recover.yml')}]}]
        outcome = ('no template backup available' if fault == 'no-backup' else 'previous Alloy configuration restored' if fault == 'success' else 'previous Alloy configuration restored and verified active/ready; backup cleanup failed at' if fault == 'cleanup' else 'recovery failed at ' + expected)
        h.run(folder, 'recovery-' + fault, tasks, {'alloy_config_result': {} if fault == 'no-backup' else {'backup_file': str(backup)}}, True,
              contains=[outcome, 'Observed active=active', 'ready=200', 'New arrival failed'])
