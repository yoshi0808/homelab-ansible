#!/usr/bin/env python3
"""Manage wrapper credentials; all errors and results are credential-free."""
import fcntl
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request


class InvalidToken(RuntimeError):
    pass


def require(value, message):
    if not value:
        raise RuntimeError(message)


def shared(path):
    loader = importlib.machinery.SourceFileLoader('operator_token_shared', str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec); loader.exec_module(module)
    return module


def api(cfg, token, method, path, payload=None):
    d = cfg['_shared']
    try:
        with d.smoke_deadline(10):
            request = urllib.request.Request(cfg['api_url'].rstrip('/') + path, method=method,
                headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
                data=None if payload is None else json.dumps(payload).encode())
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), d.NoSmokeRedirect())
            with opener.open(request, timeout=10) as response:
                require(response.status in (200, 201, 204), 'unsuccessful API response')
                if method == 'DELETE' or response.status == 204: return None
                raw = response.read(8 * 1024 * 1024 + 1)
                require(len(raw) <= 8 * 1024 * 1024, 'API response too large')
                return json.loads(raw)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 401 and method == 'GET' and path == '/user':
            raise InvalidToken('inactive token') from None
        raise RuntimeError('API request failed') from None
    except InvalidToken:
        raise
    except Exception:
        raise RuntimeError('API response could not be verified') from None


def unique(rows, field, value, optional=False):
    require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), 'invalid resource list')
    matches = [r for r in rows if r.get(field) == value]
    require(len(matches) == 1 or (optional and not matches), 'resource missing or duplicated')
    if not matches: return None
    require(type(matches[0].get('id')) is int and matches[0]['id'] > 0, 'invalid user/project id')
    return matches[0]


def token_file(path, uid):
    path = Path(path)
    parent_fd = directory_fd(path)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)
    with os.fdopen(fd, 'r') as stream:
        meta = os.fstat(stream.fileno())
        require(stat.S_ISREG(meta.st_mode) and meta.st_uid == uid and stat.S_IMODE(meta.st_mode) == 0o600,
                'token file ownership or mode differs')
        value = stream.read(16385).strip()
        require(value and len(value) <= 16384 and not any(c.isspace() for c in value), 'invalid token file')
        return value


def directory_fd(path, owner=None):
    """Open each ancestor without following links; create only the final dir."""
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        parts = path.parent.parts[1:]
        for index, component in enumerate(parts):
            try:
                child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                if owner is None: raise
                require(index == len(parts) - 1, 'destination parent unavailable')
                os.mkdir(component, mode=0o700, dir_fd=fd)
                child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.fchmod(child, 0o700)
                os.fchown(child, owner.pw_uid, owner.pw_gid)
            os.close(fd); fd = child
        return fd
    except Exception:
        os.close(fd)
        raise


def safe_parent(path, owner):
    fd = directory_fd(path, owner)
    try:
        require(os.fstat(fd).st_uid == owner.pw_uid, 'destination directory owner differs')
        try: metadata = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError: return
        require(not stat.S_ISLNK(metadata.st_mode), 'destination must not be a symlink')
    finally:
        os.close(fd)


def install_token(path, value, owner):
    parent_fd = directory_fd(path)
    temporary = '.operator-token-' + secrets.token_hex(16)
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
        with os.fdopen(fd, 'w') as stream:
            os.fchmod(stream.fileno(), 0o600); os.fchown(stream.fileno(), owner.pw_uid, owner.pw_gid)
            stream.write(value); stream.flush(); os.fsync(stream.fileno())
        try: metadata = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError: metadata = None
        require(metadata is None or not stat.S_ISLNK(metadata.st_mode), 'destination became a symlink')
        os.replace(temporary, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        os.fsync(parent_fd)
    finally:
        try: os.unlink(temporary, dir_fd=parent_fd)
        except FileNotFoundError: pass
        os.close(parent_fd)


def identity(spec):
    name = spec['username']
    return {'username': name, 'name': name, 'email': name + '@invalid.local', 'admin': False}


def resolve_user(cfg, admin, project, spec, create):
    expected = identity(spec)
    user = unique(api(cfg, admin, 'GET', '/users'), 'username', spec['username'], optional=True)
    changed = False
    if user is None:
        if not create: return None, False
        api(cfg, admin, 'POST', '/users', {**expected, 'password': secrets.token_urlsafe(48)})
        user = unique(api(cfg, admin, 'GET', '/users'), 'username', spec['username'])
        changed = True
    require(all(user.get(k) == v for k, v in expected.items()) and user.get('admin') is False, 'user identity differs')
    prefix = f"/project/{project['id']}/users"
    member = unique(api(cfg, admin, 'GET', prefix), 'id', user['id'], optional=True)
    if member is None and create:
        api(cfg, admin, 'POST', prefix, {'user_id': user['id'], 'role': 'task_runner'})
        member = unique(api(cfg, admin, 'GET', prefix), 'id', user['id']); changed = True
    # Revoke also handles users left behind before project membership was added.
    if member is None and not create:
        return user, changed
    require(member is not None and member.get('role') == 'task_runner', 'project role differs')
    return user, changed


def verify(cfg, value, user, project):
    observed = api(cfg, value, 'GET', '/user')
    require(isinstance(observed, dict) and type(observed.get('id')) is int and type(observed.get('admin')) is bool, 'invalid token owner response')
    if observed['id'] != user['id'] or observed['admin']:
        raise InvalidToken('token owner differs')
    projects = api(cfg, value, 'GET', '/projects')
    require(isinstance(projects, list) and len(projects) == 1
            and unique(projects, 'name', cfg['project_name'])['id'] == project['id'], 'unexpected project access')


def token_rows(cfg, value, user):
    rows = api(cfg, value, 'GET', '/user/tokens')
    require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), 'invalid token list')
    ids = [r.get('id') for r in rows]
    require(all(isinstance(i, str) and re.fullmatch(r'[A-Za-z0-9_-]{8}', i) for i in ids)
            and len(set(ids)) == len(ids), 'ambiguous token ids')
    require(all(type(r.get('user_id')) is int and r['user_id'] == user['id'] and type(r.get('expired')) is bool
                and isinstance(r.get('name'), str) for r in rows), 'invalid token metadata')
    return rows


def prune_tokens(cfg, value, user, name=None):
    rows = token_rows(cfg, value, user)
    own = [r for r in rows if (r['name'] == name if name is not None else value.startswith(r['id']))]
    require(len(own) == 1 and not own[0]['expired'] and value.startswith(own[0]['id']), 'current token not uniquely identified')
    # v2.20.23 api/user.go lists ID prefixes and DELETE matches by prefix.
    require(not any(value.startswith(r['id']) for r in rows if r is not own[0]), 'token prefix collision')
    old = [r for r in rows if r is not own[0]]
    for row in old:
        api(cfg, value, 'DELETE', '/user/tokens/' + urllib.parse.quote(row['id'], safe=''))
    if old:
        after = token_rows(cfg, value, user)
        require(len(after) == 1 and after[0]['id'] == own[0]['id'] and not after[0]['expired'], 'old tokens still present')
    return bool(old)


def ensure(cfg, admin, project, spec, owner):
    user, changed = resolve_user(cfg, admin, project, spec, True)
    path = Path(spec['path']); safe_parent(path, owner)
    value = None
    if path.exists():
        value = token_file(path, owner.pw_uid)
        try: verify(cfg, value, user, project)
        except InvalidToken: value = None
    if value is not None:
        return prune_tokens(cfg, value, user) or changed
    name = cfg['kind_label'] + '-' + secrets.token_hex(8)
    result = subprocess.run([cfg['binary'], 'users', 'token', 'create', '--config', cfg['config'],
                             '--login', spec['username'], '--name', name], capture_output=True, text=True, timeout=30)
    require(result.returncode == 0, 'token creation failed')
    # CLI output remains in memory. Ambiguity is an error, never a guessed token.
    values = re.findall(r'(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{32,}={0,2}(?![A-Za-z0-9_-])', result.stdout)
    require(len(values) == 1, 'cannot uniquely parse token creation')
    value = values[0]; verify(cfg, value, user, project)
    install_token(path, value, owner)
    prune_tokens(cfg, value, user, name)
    return True


def execute(cfg):
    require(cfg.get('action') in ('ensure', 'revoke') and isinstance(cfg.get('kinds'), dict) and cfg['kinds'], 'invalid operation')
    kind = cfg.get('kind', '')
    require(kind in cfg['kinds'] or kind == '', 'unknown token kind')
    require(cfg['action'] != 'revoke' or kind, 'revoke requires token kind')
    specs = {kind: cfg['kinds'][kind]} if kind else cfg['kinds']
    require(len({r['username'] for r in cfg['kinds'].values()}) == len(cfg['kinds'])
            and len({r['path'] for r in cfg['kinds'].values()}) == len(cfg['kinds']), 'duplicate kind destinations or users')
    for spec in specs.values():
        require(re.fullmatch(r'[a-z][a-z0-9-]*', spec['username']) and Path(spec['path']).is_absolute(), 'invalid kind definition')
    url = urllib.parse.urlsplit(cfg['api_url'])
    require(url.scheme in ('http', 'https') and url.hostname and not url.username and not url.password
            and not url.query and not url.fragment, 'invalid API URL')
    owner = pwd.getpwnam(cfg['owner'])
    cfg['_shared'] = shared(cfg['shared_script'])
    with os.fdopen(os.open(cfg['lock'], os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), 'w') as lock:
        require(stat.S_ISREG(os.fstat(lock.fileno()).st_mode), 'invalid lock file')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        admin = cfg['_shared'].smoke_token(cfg['admin_file'])
        project = unique(api(cfg, admin, 'GET', '/projects'), 'name', cfg['project_name'])
        changed = False
        for label, spec in specs.items():
            if cfg['action'] == 'ensure':
                changed = ensure({**cfg, 'kind_label': label}, admin, project, spec, owner) or changed
            else:
                path = Path(spec['path'])
                for parent in [path.parent, *path.parent.parents]:
                    require(not parent.is_symlink(), 'symlink in revoke path')
                require(not path.is_symlink(), 'symlink at token path')
                user, _ = resolve_user(cfg, admin, project, spec, False)
                if user is not None:
                    api(cfg, admin, 'DELETE', '/users/' + str(user['id']))
                    require(unique(api(cfg, admin, 'GET', '/users'), 'username', spec['username'], optional=True) is None, 'user revocation not confirmed')
                    changed = True
                try: parent_fd = directory_fd(path)
                except FileNotFoundError: parent_fd = None
                if parent_fd is not None:
                    try:
                        try: metadata = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
                        except FileNotFoundError: metadata = None
                        require(metadata is None or not stat.S_ISLNK(metadata.st_mode), 'symlink at token path')
                        if metadata is not None:
                            os.unlink(path.name, dir_fd=parent_fd); changed = True
                    finally:
                        os.close(parent_fd)
        return {'changed': changed, 'summary': 'Semaphore wrapper token ' + cfg['action'] + ' completed'}


def main():
    try:
        cfg = json.loads(Path(sys.argv[1]).read_text())
        print(json.dumps(execute(cfg)))
        return 0
    except Exception:
        print('Semaphore wrapper token operation failed; prerequisite or response could not be verified', file=sys.stderr)
        return 1


if __name__ == '__main__': sys.exit(main())
