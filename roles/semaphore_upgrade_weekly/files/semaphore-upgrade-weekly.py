#!/usr/bin/env python3
"""Weekly discovery and test-resource lifecycle. Never print raw API/CLI data."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request


def load_detached():
    path = Path(__file__).with_name('semaphore-upgrade-detached')
    if not path.exists():
        path = Path(__file__).parents[2] / 'semaphore_upgrade/files/semaphore-upgrade-detached.py'
    loader = importlib.machinery.SourceFileLoader('weekly_detached', str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


d = load_detached()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def version_tuple(value):
    require(d.valid_version(value), 'invalid release version')
    return tuple(map(int, value.split('.')))


def unique(rows, field, value, *, optional=False):
    require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), 'API list shape is invalid')
    selected = [r for r in rows if r.get(field) == value]
    require(len(selected) == 1 or (optional and not selected), 'resource name is missing or duplicated')
    if not selected:
        return None
    require(d.positive_id(selected[0].get('id')), 'resource id is invalid')
    return selected[0]


def api(cfg, token, method, path, payload=None):
    return d.smoke_api({'api_url': cfg['api_url'], 'api_timeout': 10}, token, method, path,
                       time.monotonic() + 10, payload)


def public_request(url):
    # No proxy, redirects or unbounded calls. Used only for public release data.
    try:
        with d.smoke_deadline(30):
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), d.NoSmokeRedirect())
            with opener.open(urllib.request.Request(url, headers={'Accept': 'application/vnd.github+json'}), timeout=30) as response:
                require(response.status == 200, 'release download failed')
                raw = response.read(256 * 1024 * 1024 + 1)
                require(len(raw) <= 256 * 1024 * 1024, 'release response too large')
                return raw, response.headers.get('Link', '')
    except Exception:
        raise RuntimeError('release request failed or response is invalid') from None


def all_releases(base, stage=lambda name: None):
    stage('release_pagination')
    expected = urllib.parse.urlsplit(base)
    require(expected.scheme == 'https' and expected.netloc == 'api.github.com'
            and expected.path == '/repos/semaphoreui/semaphore/releases'
            and not expected.query and not expected.fragment, 'invalid release source')
    url = base + '?per_page=100&page=1'
    rows, seen = [], set()
    repository_id = None
    while url:
        stage('release_pagination')
        require(len(seen) < 100, 'release page limit exceeded')
        require(url not in seen, 'release pagination loop')
        seen.add(url)
        stage('release_page')
        raw, link = public_request(url)
        stage('release_parse')
        page = json.loads(raw)
        require(isinstance(page, list) and all(isinstance(r, dict) for r in page), 'release list is invalid')
        require(len(page) <= 100, 'release page exceeds requested size')
        require(all(isinstance(r.get('url'), str) and r['url'].startswith(
            'https://api.github.com/repos/semaphoreui/semaphore/releases/') for r in page), 'foreign release row')
        rows.extend(page)
        stage('release_pagination')
        next_links = []
        if link:
            for part in link.split(','):
                match = re.fullmatch(r'\s*<([^>]+)>;\s*rel="([a-z]+)"\s*', part)
                require(match is not None, 'release pagination header is invalid')
                if match[2] == 'next':
                    next_links.append(match[1])
        require(len(next_links) <= 1, 'duplicate next release page')
        require(len(page) < 100 or next_links, 'full release page lacks a continuation')
        url = next_links[0] if next_links else None
        if url:
            parsed = urllib.parse.urlsplit(url)
            numeric = re.fullmatch(r'/repositories/([0-9]+)/releases', parsed.path)
            require(parsed.scheme == 'https' and parsed.netloc == 'api.github.com' and not parsed.fragment
                    and (parsed.path == expected.path or numeric), 'release pagination changed origin or path')
            if numeric:
                require(repository_id is None or repository_id == numeric[1], 'release repository id changed')
                repository_id = numeric[1]
            require(urllib.parse.parse_qs(parsed.query, keep_blank_values=True) ==
                    {'per_page': ['100'], 'page': [str(len(seen) + 1)]}, 'invalid release page query')
    return rows


def select_release(releases, ansy, quory, allowed='', stage=lambda name: None):
    stage('select')
    av, qv = version_tuple(ansy['version']), version_tuple(quory['version'])
    require(av[0] == qv[0], 'hosts have different major versions')
    for value, host in ((ansy, 'ansy'), (quory, 'quory')):
        d.validate_state(value['state'], host)
    require(not allowed or d.valid_version(allowed), 'allow_excluded_version must name one exact version')
    excluded = set(ansy['state']['excluded']) | set(quory['state']['excluded'])
    versions, major, tags, two_part = {}, [], set(), set()
    for row in releases:
        require(type(row.get('draft')) is bool and type(row.get('prerelease')) is bool, 'release flags are invalid')
        if row['draft'] or row['prerelease']:
            continue
        tag = row.get('tag_name')
        require(isinstance(tag, str) and re.fullmatch(r'v[0-9]+\.[0-9]+(?:\.[0-9]+)?', tag), 'stable release tag is invalid')
        value = tag[1:] + ('.0' if tag.count('.') == 1 else '')
        ver = version_tuple(value)
        require(tag not in tags, 'duplicate release tag')
        tags.add(tag)
        if tag.count('.') == 1:
            two_part.add(value)
        versions[value] = row
        if ver[0] > qv[0]:
            major.append(value)
    candidates = [v for v in versions if version_tuple(v)[0] == qv[0] and version_tuple(v) > qv
                  and (v not in excluded or v == allowed)]
    if not candidates:
        return {'status': 'no_update', 'major_available': sorted(major, key=version_tuple)}
    selected = max(candidates, key=version_tuple)
    require(selected not in two_part, 'newest candidate has an unsupported two-part tag')
    require(av <= version_tuple(selected), 'ansy is newer than the selected target; refusing downgrade')
    asset_name = f'semaphore_community_{selected}_linux_amd64.deb'
    assets = versions[selected].get('assets')
    require(isinstance(assets, list) and all(isinstance(a, dict) for a in assets), 'release asset list is invalid')
    assets = [a for a in assets if a.get('name') == asset_name]
    require(len(assets) == 1, 'release asset is missing or duplicated')
    asset = assets[0]
    stage('digest')
    digest = asset.get('digest')
    require(isinstance(digest, str) and re.fullmatch('sha256:[a-f0-9]{64}', digest), 'release asset digest is invalid')
    require(isinstance(asset.get('browser_download_url'), str), 'release asset URL is missing')
    return {'status': 'candidate', 'version': selected, 'deb_sha256': digest[7:],
            'asset_url': asset['browser_download_url'], 'major_available': sorted(major, key=version_tuple)}


def discover(cfg, diagnostic=None):
    def stage(name):
        if diagnostic is not None:
            diagnostic['stage'] = name
    stage('input')
    releases = all_releases(cfg['releases_url'], stage)
    plan = select_release(releases, cfg['ansy'], cfg['quory'], cfg.get('allow_excluded_version', ''), stage)
    if plan['status'] != 'candidate':
        return plan
    stage('asset_url')
    url = urllib.parse.urlsplit(plan['asset_url'])
    # Release downloads normally redirect on github.com. Download from the
    # asset API with octet-stream is not equivalent. This helper follows only
    # public, credential-free HTTPS downloads; no authorization is attached.
    require(url.scheme == 'https' and url.hostname == 'github.com' and not url.username and not url.password
            and url.path == f"/semaphoreui/semaphore/releases/download/v{plan['version']}/semaphore_community_{plan['version']}_linux_amd64.deb"
            and not url.query and not url.fragment, 'unexpected release asset URL')
    with tempfile.TemporaryDirectory(prefix='semaphore-weekly-') as tmp:
        package = Path(tmp) / 'target.deb'
        # urllib's default redirects carry no secrets for this public request.
        stage('download')
        with d.smoke_deadline(120):
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(plan['asset_url'], timeout=30) as response:
                require(response.status == 200 and urllib.parse.urlsplit(response.url).scheme == 'https', 'asset download failed')
                with package.open('wb') as stream:
                    total = 0
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        require(total <= 256 * 1024 * 1024, 'asset too large')
                        stream.write(chunk)
        stage('digest')
        require(d.sha256(package) == plan['deb_sha256'], 'downloaded asset digest does not match')
        stage('extract')
        completed = subprocess.run(['dpkg-deb', '--extract', str(package), tmp + '/extract'], capture_output=True)
        require(completed.returncode == 0, 'cannot extract target package')
        stage('binary')
        binary = Path(tmp) / 'extract/usr/bin/semaphore'
        require(binary.is_file() and not binary.is_symlink(), 'package binary is invalid')
        plan['binary_sha256'] = d.sha256(binary)
    plan['transaction'] = secrets.token_hex(16)
    stage('ledger_reuse')
    if cfg['ansy']['version'] == plan['version']:
        require(plan['version'] == cfg.get('allow_excluded_version') or
                (plan['version'] not in cfg['ansy']['state']['excluded'] and plan['version'] not in cfg['quory']['state']['excluded']),
                'an excluded version cannot reuse a pass record')
        matches = [r for r in cfg['ansy']['state']['passed'] if r['version'] == plan['version']
                   and r['binary_sha256'] == plan['binary_sha256']]
        require(len(matches) == 1 and cfg['ansy']['binary_sha256'] == plan['binary_sha256'], 'same-version ansy has no unique matching pass')
        plan['ansy_transaction'] = matches[0]['transaction']
        plan['skip_ansy'] = True
    else:
        plan['ansy_transaction'] = plan['transaction']
        plan['skip_ansy'] = False
    return plan


def notification_check(cfg, token, project):
    if cfg['host'] != 'ansy':
        return
    require(json.loads(Path(cfg['config']).read_text()).get('slack_alert') is False, 'ansy slack_alert must be false')
    project_id = project['id']
    project = api(cfg, token, 'GET', f"/project/{project_id}")
    require(isinstance(project, dict) and d.positive_id(project.get('id')) and project['id'] == project_id, 'ansy project response must be an object')
    # Semaphore v2.20.23 db/Project.go uses json:"alert,omitempty": omitted means false.
    alert = project.get('alert', False)
    require(type(alert) in (int, bool) and alert == 0, 'ansy project notifications must be disabled')


def provision(cfg, stage=lambda name: None):
    stage('admin_token')
    token = d.smoke_token(cfg['admin_token_file'])
    stage('project')
    project = unique(api(cfg, token, 'GET', '/projects'), 'name', cfg['project_name'])
    notification_check(cfg, token, project)
    prefix = f"/project/{project['id']}"
    # Never adopt or repair a conflicting object with the same name.
    stage('user')
    user_spec = {'username': 'semaphore-upgrade-smoke', 'name': 'Semaphore upgrade smoke (managed)',
                 'email': 'semaphore-upgrade-smoke@invalid.local', 'admin': False}
    user = unique(api(cfg, token, 'GET', '/users'), 'username', user_spec['username'], optional=True)
    if user is None:
        api(cfg, token, 'POST', '/users', {**user_spec, 'password': secrets.token_urlsafe(48)})
        user = unique(api(cfg, token, 'GET', '/users'), 'username', user_spec['username'])
    require(all(user.get(k) == v for k, v in user_spec.items()), 'test user identity or privilege differs')
    stage('membership')
    memberships = api(cfg, token, 'GET', prefix + '/users')
    member = unique(memberships, 'id', user['id'], optional=True)
    if member is None:
        api(cfg, token, 'POST', prefix + '/users', {'user_id': user['id'], 'role': 'task_runner'})
        member = unique(api(cfg, token, 'GET', prefix + '/users'), 'id', user['id'])
    require(member.get('role') == 'task_runner', 'test user project privilege differs')
    stage('inventory')
    inventory = unique(api(cfg, token, 'GET', prefix + '/inventory'), 'name', cfg['inventory_name'])
    stage('environment')
    environment = unique(api(cfg, token, 'GET', prefix + '/environment'), 'name', cfg['environment_name'])
    playbook = 'playbooks/semaphore_upgrade_quory_check.yml' if cfg['host'] == 'quory' else 'playbooks/semaphore_upgrade_smoke.yml'
    stage('repository')
    original = unique(api(cfg, token, 'GET', prefix + '/repositories'), 'name', cfg['repository_name'])
    repository_url = original.get('git_url', '')
    if repository_url.startswith('git@github.com:'):
        repository_url = 'https://github.com/' + repository_url.split(':', 1)[1]
    url = urllib.parse.urlsplit(repository_url)
    require(url.scheme == 'https' and url.hostname == 'github.com' and not url.username and not url.password
            and not url.query and not url.fragment and re.fullmatch(r'/[A-Za-z0-9_.-]+/homelab-ansible([.]git)?', url.path),
            'repository must resolve to credential-free public GitHub HTTPS')
    if cfg['host'] == 'ansy':
        keys = api(cfg, token, 'GET', prefix + '/keys')
        require(isinstance(keys, list) and all(isinstance(k, dict) for k in keys), 'key list is invalid')
        keys = [k for k in keys if k.get('type') == 'none']
        require(len(keys) == 1 and d.positive_id(keys[0].get('id')), 'no unique credential-free key')
        spec = {'name': 'semaphore-upgrade-smoke-https', 'git_url': repository_url, 'git_branch': 'main', 'ssh_key_id': keys[0]['id']}
        repository = unique(api(cfg, token, 'GET', prefix + '/repositories'), 'name', spec['name'], optional=True)
        if repository is None:
            api(cfg, token, 'POST', prefix + '/repositories', {**spec, 'project_id': project['id']})
            repository = unique(api(cfg, token, 'GET', prefix + '/repositories'), 'name', spec['name'])
        require(all(repository.get(k) == v for k, v in spec.items()), 'test repository URL, branch or key differs')
        expected = {'name': 'SAFE: Semaphore upgrade smoke', 'playbook': playbook, 'app': 'ansible',
                    'description': 'semaphore-upgrade-weekly:ansy-smoke', 'repository_id': repository['id'],
                    'inventory_id': inventory['id'], 'environment_id': environment['id']}
        template = unique(api(cfg, token, 'GET', prefix + '/templates'), 'name', expected['name'], optional=True)
        if template is None:
            api(cfg, token, 'POST', prefix + '/templates', {**expected, 'project_id': project['id'], 'arguments': '[]',
                                                        'survey_vars': [{'name': 'smoke_nonce', 'title': 'smoke_nonce', 'required': True}]})
            template = unique(api(cfg, token, 'GET', prefix + '/templates'), 'name', expected['name'])
    else:
        stage('key')
        keys = api(cfg, token, 'GET', prefix + '/keys')
        key = unique(keys, 'id', inventory.get('ssh_key_id'))
        require(key.get('type') in ('ssh', 'none'), 'quory check inventory key must be ssh or none')
        stage('template')
        templates = api(cfg, token, 'GET', prefix + '/templates')
        template = unique(templates, 'playbook', playbook)
        expected = {'name': 'SAFE: Semaphore upgrade quory check', 'playbook': playbook, 'app': 'ansible',
                    'description': 'semaphore-templates:playbook=' + playbook + ' variant=',
                    'inventory_id': inventory['id'], 'repository_id': original['id']}
    require(all(template.get(k) == v for k, v in expected.items()), 'test template identity or dependencies differ')
    survey = template.get('survey_vars')
    if isinstance(survey, str):
        survey = json.loads(survey)
    require(isinstance(survey, list) and len(survey) == 1 and isinstance(survey[0], dict)
            and survey[0].get('name') == 'smoke_nonce', 'test template survey differs')
    arguments = template.get('arguments')
    if isinstance(arguments, str):
        arguments = json.loads(arguments)
    require(arguments == [], 'test template arguments differ')
    # Capture CLI output in memory only. Do not include stdout, stderr, argv
    # exceptions or the bearer value in any diagnostics, even on failure.
    stage('token_create')
    require(not Path(cfg['token_file']).exists(), 'previous smoke token file still exists')
    completed = subprocess.run([cfg['binary'], 'users', 'token', 'create', '--config', cfg['config'],
                                '--login', user_spec['username'], '--name', 'weekly-' + cfg['transaction'][:16], '--ttl', '1h'],
                               capture_output=True, text=True, timeout=30)
    require(completed.returncode == 0, 'short-lived test token creation failed')
    candidates = re.findall(r'(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{32,}={0,2}(?![A-Za-z0-9_-])', completed.stdout)
    require(len(candidates) == 1, 'cannot uniquely parse the short-lived token')
    temporary_token = candidates[0]
    # The ID is never accepted solely from a CLI output pattern.
    fd = os.open(cfg['token_file'], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(temporary_token)
    stage('token_verify')
    owner = api(cfg, temporary_token, 'GET', '/user')
    require(isinstance(owner, dict) and owner.get('id') == user['id'] and owner.get('admin') is False, 'token owner differs')
    visible_projects = api(cfg, temporary_token, 'GET', '/projects')
    require(isinstance(visible_projects, list) and len(visible_projects) == 1
            and visible_projects[0].get('id') == project['id'], 'test user has unexpected project access')
    return {'template_id': template['id'], 'project_id': project['id']}


def collect(cfg):
    state = d.state_read(cfg['state_root'], cfg['host'], initialize=True)
    return {'version': d.version(cfg['binary']), 'binary_sha256': d.sha256(cfg['binary']), 'state': state}


def verify_result(cfg):
    result = json.loads(Path(cfg['result_file']).read_text()) if not cfg.get('reuse') else {}
    require(cfg.get('reuse') or result.get('status') == 'success' and result.get('host') == cfg['host']
            and result.get('transaction') == cfg['transaction'] and result.get('version') == cfg['version']
            and result.get('binary_sha256') == cfg['binary_sha256'], 'upgrade result does not match this transaction')
    state = d.state_read(cfg['state_root'], cfg['host'])
    row = {k: cfg[k] for k in ('host', 'version', 'binary_sha256', 'transaction')}
    require(row in state['passed'] and (cfg['version'] not in state['excluded'] or cfg.get('allow_excluded_version') == cfg['version']), 'upgrade pass ledger does not match')
    require(d.version(cfg['binary']) == cfg['version'] and d.sha256(cfg['binary']) == cfg['binary_sha256'], 'live binary differs from the accepted result')
    token = d.smoke_token(cfg['admin_token_file'])
    project = unique(api(cfg, token, 'GET', '/projects'), 'name', cfg['project_name'])
    notification_check(cfg, token, project)
    return {'status': 'verified'}


def cleanup(cfg):
    path = Path(cfg['token_file'])
    try:
        if path.exists():
            token = d.smoke_token(path)
            api(cfg, token, 'DELETE', '/user/tokens/' + urllib.parse.quote(token, safe=''))
    finally:
        path.unlink(missing_ok=True)
    return {'status': 'cleaned'}



def prepare_only(cfg, diagnostic=None):
    """Exercise quory provisioning and exactly one job; never touch ledgers."""
    if diagnostic is None:
        diagnostic = {}
    diagnostic.update(stage='input', cleanup='not_attempted')
    require(cfg.get('host') == 'quory', 'prepare-only requires quory')
    require(not Path(cfg['token_file']).exists(), 'previous smoke token file still exists')
    cfg['transaction'] = secrets.token_hex(16)
    succeeded = False
    def stage(name):
        diagnostic['stage'] = name
    try:
        resources = provision(cfg, stage)
        result = {}
        stage('smoke')
        d.run_smoke({'smoke': {
            'template_id': resources['template_id'], 'project_name': cfg['project_name'],
            'api_url': cfg['api_url'], 'token_file': cfg['token_file'],
            'timeout': cfg['smoke_timeout'], 'api_timeout': cfg['smoke_api_timeout'],
        }}, result)
        succeeded = True
        return {'status': 'success', 'summary': 'quory preparation and one nonce check passed', **result}
    finally:
        try:
            cleanup(cfg)
            diagnostic['cleanup'] = 'cleaned'
        except Exception:
            diagnostic['cleanup'] = 'cleanup_failed'
            if succeeded:
                stage('cleanup')
            raise

def main():
    diagnostic = {'stage': 'input', 'cleanup': 'not_attempted'}
    try:
        command, config_path = sys.argv[1:]
        cfg = json.loads(Path(config_path).read_text())
        action = {'collect': collect, 'discover': discover, 'provision': provision,
                  'cleanup': cleanup, 'verify-result': verify_result, 'prepare-only': prepare_only}[command]
        result = action(cfg, diagnostic) if command in ('prepare-only', 'discover') else action(cfg)
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception:
        # Deliberately suppress raw subprocess and HTTP errors and their chains.
        if len(sys.argv) > 1 and sys.argv[1] == 'prepare-only':
            print(json.dumps({'status': 'failed', 'summary': 'quory preparation failed; token cleanup attempted', **diagnostic}))
        elif len(sys.argv) > 1 and sys.argv[1] == 'discover':
            print(json.dumps({'status': 'failed', 'summary': 'weekly discovery failed', 'stage': diagnostic['stage']}))
        else:
            print('weekly operation failed; prerequisite or response could not be verified', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
