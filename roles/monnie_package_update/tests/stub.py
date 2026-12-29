#!/usr/bin/python3
"""Local fixture sensors/actions. Never contacts hosts or package managers."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from grafana_logs import FEATURE_TOGGLES, PROVISION_ERROR, PROVISION_WARN

root = Path(os.environ['MONNIE_FIXTURE_ROOT'])
config = json.loads((root / 'config.json').read_text())
state = json.loads((root / 'machine.json').read_text())
program = Path(sys.argv[0]).name
args = sys.argv[1:]
with (root / 'calls.jsonl').open('a') as stream:
    stream.write(json.dumps({'program': program, 'args': args,
                             'frontend': os.environ.get('DEBIAN_FRONTEND'),
                             'needrestart': os.environ.get('NEEDRESTART_MODE')}) + '\n')


def save():
    (root / 'machine.json').write_text(json.dumps(state))


def finish(output='', rc=0):
    if program == 'curl' and rc == 0:
        output += '\n' + str(config.get('http_status', 200))
    print(output, end='\n' if output else '')
    sys.exit(rc)


product = config['product']
if program == 'date':
    finish('1700000000')
elif program == 'dpkg':
    if args[0] == '--compare-versions':
        sys.exit(subprocess.run(['/usr/bin/dpkg', *args], check=False).returncode)
    assert args == ['--audit'], args
    finish('half-configured fixture package' if config.get('audit_dirty') and state.get('installs') else '')
elif program == 'dpkg-query':
    assert args[-1] == product
    finish(('installed\t' if 'Status' in args[1] else '') + state['version'])
elif program == 'dpkg-deb':
    archive = json.loads(Path(args[1]).read_text())
    finish(archive['package' if args[2] == 'Package' else 'version'])
elif program == 'apt-cache':
    finish('\n'.join(f' {product} | {version} | fixture.invalid stable/main amd64 Packages'
                     for version in config['versions']))
elif program == 'apt-mark':
    finish(product if config.get('held') else '')
elif program == 'apt-get':
    if args[0] == 'update':
        finish(rc=1 if config.get('index_failure') else 0)
    if args[0] == 'download':
        if config.get('download_failure') or config.get('reverse_download_failure') and state.get('installs'):
            finish(rc=1)
        package, version = args[1].split('=', 1)
        Path(f'{package}_{version.replace(":", "%3a")}_amd64.deb').write_text(
            json.dumps({'package': package, 'version': version}))
        finish()
    assert 'install' in args, args
    source = args[-1]
    if source.endswith('.deb'):
        target = json.loads(Path(source).read_text())['version']
    else:
        assert source.startswith(product + '='), args
        target = source.split('=', 1)[1]
    if '-s' in args:
        if target == state['version'] and '--allow-downgrades' in args:
            finish()
        lines = [f'Inst {product} [{state["version"]}] ({target} fixture [amd64])',
                 f'Conf {product} ({target} fixture [amd64])']
        if config.get('collateral'):
            lines.append('Inst dependency [1.0] (1.1 fixture [amd64])')
        if config.get('removal'):
            lines.append('Remv other [1.0]')
        finish('\n'.join(lines))
    assert '--force-confold' in args[-2] or 'Dpkg::Options::=--force-confold' in args
    assert os.environ['DEBIAN_FRONTEND'] == 'noninteractive'
    assert os.environ['NEEDRESTART_MODE'] == 'l'
    restoring = '--allow-downgrades' in args
    state['installs'] = state.get('installs', 0) + 1
    if config.get('rollback_fail') and restoring:
        save()
        finish(rc=1)
    state['version'] = target
    if product == 'grafana':
        (root / 'grafana.db').write_text('db-' + target)
    save()
    rc = config.get('rollback_timeout', 0) if restoring else config.get('apt_timeout', config.get('apt_rc', 0))
    finish(rc=rc)
elif program == 'systemctl':
    action = args[0]
    assert args[1] == ('grafana-server' if product == 'grafana' else product)
    if action == 'is-active':
        finish('active' if state['active'] else 'inactive', 0 if state['active'] else 3)
    if action == 'stop':
        state['active'] = False
        save()
        finish(rc=1 if config.get('stop_failure') else 0)
    if action == 'start' and config.get('start_failure'):
        finish(rc=1)
    if action == 'restart' and config.get('restart_failure') and state['version'] != config['current']:
        finish(rc=1)
    assert action in ['start', 'restart']
    state['active'] = True
    save()
    finish()
elif program == 'cp':
    source, target = map(Path, args[-2:])
    if config.get('copy_failure') and target.name == 'grafana.db' and 'before-rollback' not in str(target):
        finish(rc=1)
    shutil.copy2(source, target)
    finish()
elif program == 'curl':
    url = args[-1]
    assert url.startswith('http://fixture.invalid/'), url
    failed = (config.get('health_new_fail') and state['version'] != config['current']) or (
        config.get('health_old_fail') and state['version'] == config['current'])
    upstream = state['version'].split(':')[-1].split('-')[0]
    if '/api/health' in url:
        finish(json.dumps({'database': 'broken' if failed else 'ok', 'version': upstream}))
    if '/buildinfo' in url:
        finish(json.dumps({'version': '0.0.0' if failed else upstream}))
    if '/-/ready' in url:
        assert product == 'alloy'
        finish('ready', 22 if failed else 0)
    if '/query_range' in url:
        result = [] if config.get('missing_marker') or failed else [
            {'stream': {'job': 'ubuntu-nodes', 'host': 'monnie'},
             'values': [['1', state['marker']]]}]
        finish(json.dumps({'status': 'success', 'data': {'resultType': 'streams', 'result': result}}))
    if '/targets' in url:
        targets = [] if config.get('missing_target') else [
            {'labels': {'job': 'unifi-poller'}, 'health': 'down' if failed else 'up'}]
        finish(json.dumps({'status': 'success', 'data': {'activeTargets': targets}}))
    raise AssertionError(url)
elif program == 'journalctl':
    lines = [FEATURE_TOGGLES]
    if config.get('provision_failure') and state['version'] != config['current']:
        lines.append(PROVISION_ERROR)
    if config.get('provision_old_failure') and state['version'] == config['current']:
        lines.append(PROVISION_WARN)
    finish('\n'.join(lines))
elif program == 'logger':
    state['marker'] = args[-1]
    save()
    finish()
elif program == 'ss':
    assert args[-1] == ':9130'
    finish('LISTEN fixture' if not config.get('missing_socket') else '')
else:
    raise AssertionError(program)
