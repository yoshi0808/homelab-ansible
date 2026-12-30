"""Replace fixed Prometheus command/HTTP boundaries; keep product tasks intact."""
import inspect
from pathlib import Path

from ansible.modules import command


def install(root):
    library = root / 'library'
    library.mkdir()
    # Retain the installed command module's argument and check-mode behavior.
    # Only these fixed external command boundaries are redirected.
    source = Path(inspect.getfile(command)).read_text()
    hook = '''
    fixture_root = os.environ['WEEKLY_FIXTURE']
    if not shell:
        if args[0] == '/opt/prometheus/prometheus':
            args = [fixture_root + '/sensor', 'prom-version']
        elif args[0] == '/opt/prometheus/promtool':
            args = [fixture_root + '/sensor', 'promtool-version']
        elif args[0] == '/usr/bin/readlink' and args[-1].startswith('/opt/prometheus'):
            args = [fixture_root + '/sensor', 'prom-boundary-fail']
        elif args[0] in ['/usr/bin/mkdir', '/usr/bin/rmdir'] and args[-1] == '/run/lock/prometheus_update_check.lock':
            args[-1] = fixture_root + '/prom-lock'
        elif args[0] == 'mkdir' and args[-1] == fixture_root + '/mute':
            args[0] = '/usr/bin/mkdir'
        elif not (args[0].startswith(fixture_root + '/') or
                  args[0] in ['/usr/bin/timeout', '/usr/bin/setsid', '/usr/bin/mkdir']):
            module.fail_json(msg='unexpected command boundary in fixture')
    r['cmd'] = args
'''
    assert source.count("    r['cmd'] = args\n") == 1
    (library / 'command.py').write_text(source.replace("    r['cmd'] = args\n", hook))
    (library / 'uri.py').write_text('''#!/usr/bin/python3
from ansible.module_utils.basic import AnsibleModule
import json
import os
from pathlib import Path

module = AnsibleModule(argument_spec=dict(url=dict(required=True), method=dict(),
                       return_content=dict(type='bool'), timeout=dict(type='int'),
                       use_proxy=dict(type='bool'), follow_redirects=dict()))
root = Path(os.environ['WEEKLY_FIXTURE'])
url = module.params['url']
assert url.startswith('https://api.github.com/repos/prometheus/prometheus/releases') or url == 'http://localhost:9090/api/v1/status/buildinfo'
version = '3.13.2' if root.name == 'prom_prepare_failure' or root.name.startswith('cut_prom') else '3.13.1'
data = {'tag_name': 'v' + version}
if url.endswith('/api/v1/status/buildinfo'):
    data = {'status': 'success', 'data': {'version': '3.13.0' if root.name == 'prom_version_inconsistent' else '3.13.1'}}
elif '/latest' not in url:
    data = [data]
with (root / 'commands.jsonl').open('a') as stream:
    stream.write(json.dumps({'side': os.environ.get('MONNIE_FIXTURE_SIDE', 'controller'),
                            'program': 'uri', 'args': [url]}) + '\\n')
module.exit_json(changed=False, status=200, json=data)
''')
    return library
