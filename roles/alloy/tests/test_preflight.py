"""Exercise preflight URL rendering and failure expression without HTTP.

The real HTTP regression lives in run-tests.py. Here only the URI operation
is replaced by debug on a temporary task copy with controlled response facts.
"""
from importlib.machinery import SourceFileLoader
from pathlib import Path
import tempfile
import re
import urllib.parse

h = SourceFileLoader('alloy_tests', str(Path(__file__).with_name('run-tests.py'))).load_module()
with tempfile.TemporaryDirectory(prefix='alloy-preflight-') as tmp:
    folder = Path(tmp)
    fixtures = [
        ('success-empty', {'status': 200, 'json': {'status': 'success', 'data': {'result': []}}}, False),
        ('http503', {'status': 503, 'json': {'status': 'success'}}, True),
        ('refused', {'status': -1}, True),
        ('status-error', {'status': 200, 'json': {'status': 'error'}}, True),
        ('no-json', {'status': 200}, True),
        ('null-json', {'status': 200, 'json': None}, True),
        ('list-json', {'status': 200, 'json': []}, True),
        ('success-check', {'status': 200, 'json': {'status': 'success'}}, False),
    ]
    for name, response, failed in fixtures:
        tasks = h.read('loki_preflight.yml')
        query = next(t for t in tasks if 'ansible.builtin.uri' in t)
        url = query.pop('ansible.builtin.uri')['url']
        query.pop('register')
        query['ansible.builtin.debug'] = {'msg': url}
        output = h.run(folder, 'preflight-offline-' + name, tasks,
              {'alloy_loki_preflight_response': response}, failed=failed, check=name == 'success-check')
        url = re.search(r'http://localhost:3100/loki/api/v1/query_range\?[^"\s]+', output).group()
        parameters = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        assert parameters['query'] == ['{job="ubuntu-nodes", host="monnie"}']
        assert parameters['limit'] == ['1']
        assert int(parameters['end'][0]) - int(parameters['start'][0]) == 60 * 10**9
