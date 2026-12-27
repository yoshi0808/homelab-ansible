#!/usr/bin/env python3
"""Coordinator-only live lifecycle test. Never run by unittest discovery."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import subprocess
import sys


def sudo_user_process_options():
    name = os.environ.get('SUDO_USER')
    if not name:
        raise RuntimeError('SUDO_USER required')
    caller = pwd.getpwnam(name)
    return {'user': caller.pw_uid, 'group': caller.pw_gid,
            'extra_groups': os.getgrouplist(caller.pw_name, caller.pw_gid),
            'env': {'HOME': caller.pw_dir, 'USER': caller.pw_name, 'LOGNAME': caller.pw_name,
                    'SHELL': caller.pw_shell,
                    'PATH': os.pathsep.join([str(Path(caller.pw_dir) / '.local/bin'), '/usr/local/bin', os.defpath])}}


def run(args):
    if not args.run_on_ansy or socket.gethostname().split('.')[0] != 'ansy' or os.geteuid() != 0:
        raise RuntimeError('explicit ansy/root opt-in required')
    child_options = sudo_user_process_options()
    repo = Path(__file__).resolve().parents[3]
    variables = json.loads(Path(args.vars_file).read_text())
    kinds = variables['semaphore_operator_token_kinds']
    if set(kinds) != {'semaphore-upgrade', 'operator-token'}:
        raise RuntimeError('both fixture kinds required')
    paths = [Path(s['path']) for s in kinds.values()]
    if any(not p.is_absolute() or len(p.parts) != 4 or p.parts[1] != 'tmp'
           or not p.parts[2].startswith('semaphore-operator-token-ansy-') or p.exists() or p.is_symlink()
           or p.parent.is_symlink() for p in paths):
        raise RuntimeError('absent fixture files below a private test directory required')
    uid = pwd.getpwnam(variables['semaphore_operator_token_owner']).pw_uid
    spec = importlib.util.spec_from_file_location('operator_token_probe', Path(__file__).with_name('semaphore-operator-token.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    cfg = {'api_url': args.api_url, '_shared': m.shared(repo / 'roles/semaphore_upgrade/files/semaphore-upgrade-detached.py')}
    admin = cfg['_shared'].smoke_token(args.admin_file)
    names = {s['username'] for s in kinds.values()}
    before = m.api(cfg, admin, 'GET', '/users')
    if any(u['username'] in names for u in before):
        raise RuntimeError('fixture users already exist; restore baseline before testing')
    known = {admin}
    command = [args.ansible_playbook, '-i', 'inventories/homelab/hosts.yml',
               'playbooks/semaphore_operator_token.yml', '--limit', 'ansy', '-c', 'local', '-e', '@' + str(Path(args.vars_file).resolve())]

    def observe(kind):
        value = m.token_file(Path(kinds[kind]['path']), uid); known.add(value)
        user = m.api(cfg, value, 'GET', '/user')
        if user['username'] != kinds[kind]['username'] or user['admin'] is not False:
            raise RuntimeError('unexpected token owner')
        rows = m.token_rows(cfg, value, user)
        if len(rows) != 1 or rows[0]['expired'] or not value.startswith(rows[0]['id']):
            raise RuntimeError('one active token required')
        return value, user, rows[0]

    def play(kind='', action='ensure', succeeds=True):
        result = subprocess.run(command + ['-e', json.dumps({'token_kind': kind, 'action': action})],
                                cwd=repo, capture_output=True, text=True, **child_options)
        if succeeds and action == 'ensure':
            for selected in ([kind] if kind else kinds): observe(selected)
        if any(value in result.stdout + result.stderr for value in known):
            raise RuntimeError('credential appeared in captured output')
        if (result.returncode == 0) != succeeds:
            raise RuntimeError('unexpected playbook result')
        return result.stdout

    def inactive(value):
        try: m.api(cfg, value, 'GET', '/user')
        except m.InvalidToken: return
        raise RuntimeError('revoked token still accepted')

    try:
        play(); first, _, _ = observe('semaphore-upgrade')
        if re.search(r'changed=0\b', play()) is None:
            raise RuntimeError('second ensure changed resources')
        print('PASS ensure twice: second changed=0')
        Path(kinds['semaphore-upgrade']['path']).unlink()
        play('semaphore-upgrade'); replacement, _, _ = observe('semaphore-upgrade')
        if replacement == first: raise RuntimeError('missing file was not replaced')
        inactive(first)
        print('PASS missing file: replacement and old token rejected; DELETE uses list id')
        m.api(cfg, replacement, 'DELETE', '/user/tokens/' + observe('semaphore-upgrade')[2]['id'])
        inactive(replacement); play('semaphore-upgrade'); observe('semaphore-upgrade')
        print('PASS externally revoked token replaced')
        old, _, _ = observe('operator-token'); play('operator-token', 'revoke'); inactive(old)
        expected = m.identity(kinds['operator-token'])
        m.api(cfg, admin, 'POST', '/users', {**expected, 'admin': True, 'password': secrets.token_urlsafe(48)})
        play('operator-token', succeeds=False)
        conflicting = m.unique(m.api(cfg, admin, 'GET', '/users'), 'username', expected['username'])
        if conflicting['admin'] is not True or Path(kinds['operator-token']['path']).exists():
            raise RuntimeError('conflicting user was modified')
        m.api(cfg, admin, 'DELETE', '/users/' + str(conflicting['id']))
        play('operator-token')
        print('PASS admin conflict: failed without adopting user or writing file')
        other = Path(kinds['operator-token']['path']).read_bytes()
        old, _, _ = observe('semaphore-upgrade'); play('semaphore-upgrade', 'revoke'); inactive(old)
        if Path(kinds['semaphore-upgrade']['path']).exists() or Path(kinds['operator-token']['path']).read_bytes() != other:
            raise RuntimeError('revoke affected wrong file')
        old, _, _ = observe('operator-token'); play('operator-token', 'revoke'); inactive(old)
        print('PASS revoke: user/file gone and old token returned 401; other kind preserved')
    finally:
        # Preflight required both usernames absent; cleanup only those fixture users.
        cleanup_failed = False
        for name in names:
            try:
                user = m.unique(m.api(cfg, admin, 'GET', '/users'), 'username', name, optional=True)
                if user: m.api(cfg, admin, 'DELETE', '/users/' + str(user['id']))
            except Exception: cleanup_failed = True
        for path in paths:
            try: path.unlink(missing_ok=True)
            except Exception: cleanup_failed = True
        after = m.api(cfg, admin, 'GET', '/users')
        if cleanup_failed or sorted((u['id'], u['username']) for u in before) != sorted((u['id'], u['username']) for u in after):
            raise RuntimeError('fixture cleanup or baseline verification failed')
        print('PASS cleanup: original user IDs/names restored; fixture files absent')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-on-ansy', action='store_true')
    parser.add_argument('--vars-file', required=True)
    parser.add_argument('--api-url', required=True)
    parser.add_argument('--admin-file', required=True)
    parser.add_argument('--ansible-playbook', default='ansible-playbook')
    try:
        run(parser.parse_args())
        return 0
    except Exception:
        print('FAIL ansy lifecycle check; restore fixture baseline before retrying', file=sys.stderr)
        return 1


if __name__ == '__main__': sys.exit(main())
