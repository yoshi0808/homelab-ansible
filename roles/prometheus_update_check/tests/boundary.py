"""Confine the real role's module boundaries to a disposable fixture tree."""
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil

from process_fixture import query

ROOT = Path(os.environ['PROMETHEUS_FIXTURE'])
PATHS = {'/opt/prometheus': str(ROOT / 'install'),
         '/run/lock/prometheus_update_check.lock': str(ROOT / 'lock')}


def translate(value, reverse=False):
    if isinstance(value, dict):
        return {key: translate(item, reverse) for key, item in value.items()}
    if isinstance(value, list):
        return [translate(item, reverse) for item in value]
    if isinstance(value, str):
        for logical, physical in PATHS.items():
            value = value.replace(physical, logical) if reverse else value.replace(logical, physical)
    return value


def record(value):
    with (ROOT / 'events.jsonl').open('a') as stream:
        stream.write(json.dumps(value) + '\n')


def install(module_name):
    """Redirect parameters before installed modules can perform any operation."""
    from ansible.module_utils.basic import AnsibleModule

    original_init = AnsibleModule.__init__
    original_exit = AnsibleModule.exit_json
    original_fail = AnsibleModule.fail_json

    def finish(self, **kwargs):
        return original_exit(self, **translate(kwargs, reverse=True))

    def fail(self, **kwargs):
        return original_fail(self, **translate(kwargs, reverse=True))

    def initialize(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self.params = translate(self.params)
        params = self.params
        for key in ['path', 'src', 'dest', 'paths']:
            value = params.get(key)
            for path in ([value] if isinstance(value, str) else value or []):
                assert Path(path).is_relative_to(ROOT), (module_name, key, path)
        for key, identity in [('owner', pwd.getpwuid(os.getuid()).pw_name),
                              ('group', grp.getgrgid(os.getgid()).gr_name)]:
            if params.get(key) == 'root':
                params[key] = identity
        record({'module': module_name, 'args': params})
        if module_name == 'systemd':
            assert params['name'] == 'prometheus' and params['state'] == 'restarted', params
            (ROOT / 'running').write_text(version(ROOT / 'install/prometheus'))
            query(ROOT, {'operation': 'restart', 'version': (ROOT / 'running').read_text()})
            self.exit_json(changed=True)
        if module_name == 'get_url':
            source = ROOT / 'release' / params['url'].rsplit('/', 1)[1]
            if params.get('checksum'):
                assert params['checksum'] == 'sha256:' + hashlib.sha256(source.read_bytes()).hexdigest()
            shutil.copyfile(source, params['dest'])
            self.exit_json(changed=True, dest=params['dest'])
        if module_name == 'uri':
            url = params['url']
            if url.startswith('https://api.github.com/repos/prometheus/prometheus/releases'):
                config = json.loads((ROOT / 'settings.json').read_text())
                if config.get('github_down'):
                    self.exit_json(changed=False, status=503)
                data = {'tag_name': 'v' + config['latest']}
                self.exit_json(changed=False, status=200, json=data if '/latest' in url else [data])
            assert url.startswith((ROOT / 'http-url').read_text() + '/'), url
            assert url.endswith(('/api/v1/status/buildinfo', '/-/healthy')), url
            if url.endswith('/buildinfo'):
                assert params['use_proxy'] is False and params['follow_redirects'] == 'none', params
            self.exit_json(changed=False, **query(ROOT, {'operation': 'buildinfo' if url.endswith('/buildinfo') else 'health'}))
        if module_name == 'command':
            argv = params['argv']
            if argv[0] == '/usr/bin/systemctl':
                assert argv[1:] == ['is-active', 'prometheus'], argv
                self.exit_json(changed=False, rc=0, stdout='active')
            assert argv[0] in ['/usr/bin/readlink', '/usr/bin/mkdir', '/usr/bin/rmdir'] or Path(argv[0]).is_relative_to(ROOT), argv
            if argv[0].startswith('/usr/bin/'):
                assert Path(argv[-1]).is_relative_to(ROOT), argv

    AnsibleModule.__init__ = initialize
    AnsibleModule.exit_json = finish
    AnsibleModule.fail_json = fail


def version(path):
    return path.read_text().split('version ')[1].split()[0]
