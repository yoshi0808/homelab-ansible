#!/usr/bin/python3
"""Collect apt settings/package versions and write a run-local preferences file.

No package/hold state is changed. Ansible decides whether observations permit apply.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument('--directory', required=True)
parser.add_argument('--preferences', default='/etc/apt/preferences')
parser.add_argument('packages', nargs='*')
args = parser.parse_args()
result = {'errors': [], 'installed': [], 'path': str(Path(args.directory) / 'preferences')}
def collect(argv):
    try:
        return subprocess.run(argv, capture_output=True, text=True)
    except OSError:
        return subprocess.CompletedProcess(argv, 127, '', '')


config = collect(['apt-config', 'dump'])
values = {key.lower(): value for key, value in re.findall(r'^([^\s]+)\s+"([^"]*)";', config.stdout, re.M)}
result['config'] = {key: values.get(key) for key in ['dir::etc', 'dir::etc::preferences']}
result['preferences_exists'] = Path(args.preferences).exists() or Path(args.preferences).is_symlink()
if config.returncode or (values.get('dir::etc') or '').rstrip('/') not in ['etc/apt', '/etc/apt'] or values.get('dir::etc::preferences') != 'preferences':
    result['errors'].append('apt-config: restore default Dir::Etc and Dir::Etc::Preferences before retrying')
if result['preferences_exists']:
    result['errors'].append('existing preferences: review /etc/apt/preferences before using run-local pins')
query = collect(['dpkg-query', '-W', '-f=${Package}|${db:Status-Status}|${Version}\n'])
if query.returncode:
    result['errors'].append('dpkg-query failed; verify package database before retrying')
else:
    for line in query.stdout.splitlines():
        parts = line.split('|')
        if parts[0] not in args.packages:
            continue
        if len(parts) != 3:
            result['errors'].append('unreadable package row: ' + parts[0])
        elif parts[1] == 'installed':
            if not re.fullmatch(r'[0-9][A-Za-z0-9.+:~\-]*', parts[2]):
                result['errors'].append('empty/invalid installed version: ' + parts[0])
            else:
                result['installed'].append({'name': parts[0], 'version': parts[2]})
        elif parts[1] not in ['not-installed', 'config-files']:
            result['errors'].append('package state requires investigation: ' + parts[0])
if not result['errors']:
    Path(result['path']).write_text(''.join('Package: {name}\nPin: version {version}\nPin-Priority: 999\n\n'.format(**row) for row in result['installed']))
print(json.dumps(result))
