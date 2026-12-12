"""R5 regressions with mocked network calls and production tasks on a decoy."""
import contextlib
import http.client
import io
import json
import subprocess
import unittest
from unittest import mock
import urllib.error
import urllib.parse

import yaml

from test_guard import controller, guard
import test_playbook
from test_playbook import ROLE, REPO


def response_bytes_opener(loki_path='broken'):
    """Run the real HTTP response parser on bytes; never create a socket."""
    class ResponseSocket:
        def __init__(self, data):
            self.data = data

        def makefile(self, *args):
            return io.BytesIO(self.data)

    def open_response(url, timeout):
        path = loki_path if 'query_range?' in url else urllib.parse.urlsplit(url).path.lstrip('/')
        if path == 'ok':
            data = b'HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n'
        elif path == 'truncated':
            data = b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{'
        elif path == 'closed':
            data = b''
        else:
            data = b'not an HTTP response\r\n\r\n'
        response = http.client.HTTPResponse(ResponseSocket(data))
        response.begin()
        return response

    return mock.Mock(open=open_response)


class NetworkTests(unittest.TestCase):
    def test_existing_hosts_keep_their_endpoints_routes_and_expectations(self):
        current = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
        original = yaml.safe_load(subprocess.run(
            ['git', 'show', 'ca09ea7:roles/ubuntu_ipv6_disable/defaults/main.yml'],
            cwd=REPO, capture_output=True, text=True, check=True).stdout)
        # ansy no longer runs the agmsg server (Docker, tcp:8788); ADR-017.
        original['ubuntu_ipv6_disable_services']['ansy'] = ['semaphore']
        original['ubuntu_ipv6_disable_ports']['ansy'] = ['tcp:3000']
        original['ubuntu_ipv6_disable_http']['ansy'] = ['3000/']
        for key in ('ubuntu_ipv6_disable_services', 'ubuntu_ipv6_disable_ports', 'ubuntu_ipv6_disable_http'):
            self.assertEqual(current[key], original[key])
        for host in ('ansy', 'authy', 'quory', 'sandbox'):
            endpoints = current['ubuntu_ipv6_disable_http'].get(host, [])
            plan = guard.network_plan(endpoints, current['ubuntu_ipv6_disable_http_location'].get(host, {}),
                                      current['ubuntu_ipv6_disable_loki_location'].get(host, 'controller'))
            self.assertEqual(plan['controller'], original['ubuntu_ipv6_disable_http'].get(host, []))
            self.assertEqual(plan['target'], [])
        with self.assertRaises(Exception):
            guard.network_plan(['3000/'], {'3000/': 'typo'}, 'target')

    def test_http_timeout_does_not_erase_later_responses(self):
        opener = mock.Mock()
        response = mock.MagicMock()
        response.__enter__.return_value.status = 204
        opener.open.side_effect = [urllib.error.URLError('timed out'), response,
                                  urllib.error.HTTPError('url', 400, 'Bad request', {}, None)]
        with mock.patch.object(controller, 'http_opener', return_value=opener):
            result = controller.observe_http('127.0.0.1', ['3100/ready', '9090/-/healthy', '3000/api/health'], 'target')
        self.assertEqual([entry['status'] for entry in result], [0, 204, 400])
        self.assertIn('timed out', result[0]['error'])
        self.assertEqual(opener.open.call_count, 3)

    def test_loki_timeout_or_bad_json_keeps_ssh_http_and_send_evidence(self):
        for error in (urllib.error.URLError('timed out'), ValueError('malformed JSON')):
            response = mock.MagicMock()
            response.__enter__.return_value.status = 400
            opener = mock.Mock()
            opener.open.side_effect = [response, error]
            with mock.patch.object(controller.socket, 'getaddrinfo', return_value=[
                    (controller.socket.AF_INET, 1, 6, '', ('127.0.0.1', 0))]), \
                    mock.patch.object(controller.subprocess, 'run', return_value=mock.Mock(returncode=0, stderr='')), \
                    mock.patch.object(controller.socket, 'socket') as udp, \
                    mock.patch.object(controller, 'http_opener', return_value=opener), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                controller.observe(dict(host='fixture.invalid', user='fixture', port=22,
                                        http=['3000/api/health'], syslog=True))
            result = json.loads(output.getvalue())
            self.assertEqual(result['ssh']['rc'], 0)
            self.assertEqual(result['http'][0]['status'], 400)
            self.assertTrue(result['syslog']['sent'])
            self.assertEqual(result['syslog']['matched_lines'], 0)
            self.assertIn(str(error), result['syslog']['error'])
            udp.return_value.__enter__.return_value.sendto.assert_called_once()

    def test_ssh_and_udp_failure_do_not_erase_http(self):
        response = mock.MagicMock()
        response.__enter__.return_value.status = 200
        with mock.patch.object(controller.socket, 'getaddrinfo', return_value=[
                (controller.socket.AF_INET, 1, 6, '', ('127.0.0.1', 0))]), \
                mock.patch.object(controller.subprocess, 'run', side_effect=subprocess.TimeoutExpired('ssh', 15)), \
                mock.patch.object(controller.socket, 'socket', side_effect=OSError('UDP unavailable')), \
                mock.patch.object(controller, 'http_opener') as opener, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            opener.return_value.open.return_value = response
            controller.observe(dict(host='fixture.invalid', user='fixture', port=22,
                                    wait=0, http=['3000/'], syslog=True))
        result = json.loads(output.getvalue())
        self.assertEqual(result['ssh']['rc'], 1)
        self.assertEqual(result['http'][0]['status'], 200)
        self.assertFalse(result['syslog']['sent'])
        self.assertEqual(result['syslog']['matched_lines'], 0)

    def test_non_http_response_bytes_keep_ssh_and_later_http(self):
        for path, expected in (('broken', 'BadStatusLine'), ('closed', 'RemoteDisconnected')):
            with self.subTest(path=path):
                with mock.patch.object(controller.socket, 'getaddrinfo', return_value=[
                        (controller.socket.AF_INET, 1, 6, '', ('127.0.0.1', 0))]), \
                        mock.patch.object(controller.subprocess, 'run', return_value=mock.Mock(returncode=0, stderr='')), \
                        mock.patch.object(controller, 'http_opener', return_value=response_bytes_opener()), \
                        contextlib.redirect_stdout(io.StringIO()) as output:
                    controller.observe(dict(host='fixture.invalid', user='fixture', port=22,
                                            http=[f'3100/{path}', '9090/ok']))
                result = json.loads(output.getvalue())
                self.assertEqual(result['ssh']['rc'], 0)
                self.assertEqual([h['status'] for h in result['http']], [0, 204])
                self.assertIn(expected, result['http'][0]['error'])

    def test_broken_loki_response_bytes_retain_http_and_send_evidence(self):
        for path, expected in (('broken', 'BadStatusLine'), ('truncated', 'IncompleteRead')):
            with self.subTest(path=path):
                with mock.patch.object(controller, 'http_opener', return_value=response_bytes_opener(path)):
                    result = controller.observe_target(dict(address='127.0.0.1', http=['9090/ok'],
                        syslog=dict(sent=True, token='fixture', send_location='controller')))
                self.assertEqual(result['http'][0]['status'], 204)
                self.assertEqual(result['syslog']['matched_lines'], 0)
                self.assertTrue(result['syslog']['sent'])
                self.assertEqual(result['syslog']['token'], 'fixture')
                self.assertIn(expected, result['syslog']['error'])

    def test_unavailable_collector_yields_explicit_per_item_failures(self):
        result = guard.network_result(dict(msg='observer unavailable'), ['3100/ready'], 'target', dict(sent=True, token='fixture'))
        self.assertEqual(result['http'][0]['status'], 0)
        self.assertEqual(result['syslog']['matched_lines'], 0)
        self.assertEqual(result['syslog']['token'], 'fixture')
        self.assertIn('unavailable', result['http'][0]['error'])


# Inject only I/O stubs into a /tmp copy of the real collector. No SSH, DNS,
# HTTP, UDP, or target system observation reaches a real host (including ansy).
NETWORK_STUB = r'''
import io
from pathlib import Path
_fixture_root = Path(os.environ['IPV6_NETWORK_FIXTURE'])
def fixture_log(kind, value):
    with (_fixture_root/'network.jsonl').open('a') as stream:
        stream.write(json.dumps(dict(kind=kind, value=value))+'\n')
def fixture_ssh(argv, **kwargs):
    assert argv[:2] == ['ssh', '-4'], argv
    fixture_log('ssh', argv)
    return subprocess.CompletedProcess(argv, 0, stderr='')
socket.getaddrinfo = lambda *args: [(socket.AF_INET,1,6,'',('127.0.0.1',0))]
subprocess.run = fixture_ssh
class FixtureUDP:
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def sendto(self, payload, address):
        assert address == ('127.0.0.1', 514), address
        fixture_log('udp', payload.decode())
        return len(payload)
socket.socket = lambda family, kind: FixtureUDP()
class FixtureResponse(io.BytesIO):
    status = 204
class FixtureOpener:
    def open(self, url, timeout):
        location = request.get('action', 'controller')
        fixture_log(location, url)
        assert url.startswith('http://127.0.0.1:'), url
        fault = os.environ.get('IPV6_NETWORK_FAULT', '')
        if 'query_range?' in url:
            if fault == 'loki': raise urllib.error.URLError('fixture Loki timed out')
            if fault == 'bad_loki': raise http.client.IncompleteRead(b'{', 20)
            token = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)['query'][0].rsplit(chr(34), 2)[1]
            return FixtureResponse(json.dumps(dict(data=dict(result=[dict(values=[['1', token]])]))).encode())
        if ':9090/' in url and fault == 'bad_http': raise http.client.BadStatusLine('fixture non-HTTP response')
        if ':9090/' in url and fault == 'http': raise urllib.error.URLError('fixture HTTP timed out')
        if ':3000/' in url: raise urllib.error.HTTPError(url,400,'fixture Grafana response',{},None)
        return FixtureResponse(b'')
http_opener = lambda: FixtureOpener()
'''


class NetworkPlaybookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_playbook.PlaybookTests.setUpClass.__func__(cls)
        cls.fixture_role = cls.root / 'roles/ubuntu_ipv6_disable'
        source = (ROLE / 'files/controller.py').read_text()
        (cls.fixture_role / 'files/controller.py').write_text(
            source.replace("if __name__ == '__main__':", NETWORK_STUB + "\nif __name__ == '__main__':"))
        cls.env['IPV6_NETWORK_FIXTURE'] = str(cls.root)
        defaults = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
        cls.endpoints = defaults['ubuntu_ipv6_disable_http']['monnie']
        cls.locations = defaults['ubuntu_ipv6_disable_http_location']['monnie']
        cls.loki_location = defaults['ubuntu_ipv6_disable_loki_location']['monnie']

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    execute = test_playbook.PlaybookTests.execute

    def run_network(self, fault='', reverse=False):
        self.env['IPV6_NETWORK_FAULT'] = fault
        log = self.root / 'network.jsonl'
        log.write_text('')
        locations = {endpoint: ('target' if location == 'controller' else 'controller')
                     for endpoint, location in self.locations.items()} if reverse else self.locations
        result = self.execute(dict(ubuntu_ipv6_disable_mode='verify', ubuntu_ipv6_disable_test_syslog=True,
                                   ubuntu_ipv6_disable_http={'decoy_one': self.endpoints},
                                   ubuntu_ipv6_disable_http_location={'decoy_one': locations},
                                   ubuntu_ipv6_disable_loki_location={'decoy_one': 'controller' if reverse else self.loki_location}))
        reports = [json.loads(p.read_text()) for p in (self.root / 'reports').glob('*.json')]
        report = max(reports, key=lambda r: r['collected_at'])
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        return result, report, calls

    def test_default_locations_and_their_configuration_override(self):
        for reverse in (False, True):
            result, report, calls = self.run_network(reverse=reverse)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            evidence = report['controller_ipv4']
            self.assertEqual(evidence['ssh']['rc'], 0)
            self.assertEqual(len(evidence['http']), 4)
            self.assertIsInstance(evidence['http'], list)
            self.assertTrue(evidence['target_observer'].startswith('/'))
            self.assertEqual(evidence['syslog']['matched_lines'], 1)
            self.assertTrue(evidence['syslog']['sent'])
            self.assertEqual(evidence['syslog']['send_location'], 'controller')
            self.assertEqual(evidence['syslog']['query_location'], 'controller' if reverse else 'target')
            self.assertIn(evidence['syslog']['token'], next(c['value'] for c in calls if c['kind'] == 'udp'))
            for call in calls:
                if call['kind'] in ('controller', 'target'):
                    expected = 'controller' if ':3000/' in call['value'] else 'target'
                    if reverse: expected = 'target' if expected == 'controller' else 'controller'
                    self.assertEqual(call['kind'], expected, calls)
            self.assertEqual(len([c for c in calls if c['kind'] == 'udp']), 1)

    def test_http_failure_is_reported_but_later_http_and_loki_survive(self):
        result, report, calls = self.run_network('http')
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(report['status'], 'failed')
        evidence = report['controller_ipv4']
        self.assertEqual(evidence['ssh']['rc'], 0)
        self.assertEqual([h['status'] for h in evidence['http']], [400, 204, 0, 204])
        self.assertEqual(evidence['syslog']['matched_lines'], 1)
        self.assertTrue(report['checks']['ok'])

    def test_loki_failure_keeps_completed_http_and_ssh(self):
        self.assert_loki_failure('loki', 'timed out')

    def assert_loki_failure(self, fault, reason):
        result, report, calls = self.run_network(fault)
        # The decoy has no monnie identity; check the unchanged final monnie
        # assertion against the actual saved evidence in a /tmp-only play.
        evidence = report['controller_ipv4']
        self.assertEqual(evidence['ssh']['rc'], 0)
        self.assertEqual([h['status'] for h in evidence['http']], [400, 204, 204, 204])
        self.assertTrue(evidence['syslog']['sent'])
        self.assertEqual(evidence['syslog']['matched_lines'], 0)
        self.assertIn(reason, evidence['syslog']['error'])
        tasks = yaml.safe_load((ROLE / 'tasks/verify.yml').read_text())
        assertion = next(t for t in tasks if t['name'] == 'Require services, address policy, and actual IPv4 reception')
        assertion.pop('when')
        play = [dict(hosts='decoy_one', gather_facts=False, tasks=[assertion])]
        path = self.root / 'loki-failure.yml'
        path.write_text(yaml.safe_dump(play))
        # Supply identity only as a task variable; the inventory and connection
        # remain decoy_one/local. The assertion never opens a connection.
        variables = dict(inventory_hostname='monnie', ubuntu_ipv6_disable_checks=report['checks'],
                         ubuntu_ipv6_disable_controller_after=evidence)
        checked = subprocess.run(['ansible-playbook', '-i', str(self.inventory), str(path), '-e', json.dumps(variables)],
                                 env=self.env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertIn('matched_lines', checked.stdout)

    def test_protocol_errors_reach_report_without_losing_other_evidence(self):
        result, report, calls = self.run_network('bad_http')
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(report['status'], 'failed')
        evidence = report['controller_ipv4']
        self.assertEqual(evidence['ssh']['rc'], 0)
        self.assertEqual([h['status'] for h in evidence['http']], [400, 204, 0, 204])
        self.assertIn('BadStatusLine', evidence['http'][2]['error'])
        self.assertEqual(evidence['syslog']['matched_lines'], 1)
        self.assert_loki_failure('bad_loki', 'IncompleteRead')

    def assert_target_unavailable(self, report, result, rc, reason):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(report['status'], 'failed')
        evidence = report['controller_ipv4']
        self.assertEqual(evidence['ssh']['rc'], 0)
        self.assertEqual([h['status'] for h in evidence['http']], [400, 0, 0, 0])
        self.assertTrue(evidence['syslog']['sent'])
        self.assertEqual(evidence['syslog']['matched_lines'], 0)
        for item in evidence['http'][1:] + [evidence['syslog']]:
            self.assertIn(f'rc={rc}', item['error'])
            self.assertIn(reason, item['error'])

    def test_missing_target_observer_is_failure_and_controller_evidence_survives(self):
        tasks_path = self.fixture_role / 'tasks/ipv4.yml'
        original = tasks_path.read_text()
        scenarios = [
            (original.replace('observer=$(command -v python3)', 'observer=$(command -v missing_fixture_python)'),
             127, 'No python3 executable found'),
            (original.replace('import json, socket, urllib.request, sys; print(sys.executable)',
                              'import missing_fixture_urllib'), 1, 'ModuleNotFoundError'),
        ]
        try:
            for modified, rc, reason in scenarios:
                with self.subTest(reason=reason):
                    # Change only the /tmp copy; never remove real executables.
                    tasks_path.write_text(modified)
                    result, report, calls = self.run_network()
                    self.assert_target_unavailable(report, result, rc, reason)
                    discovery = report['controller_ipv4']['target_observer_result']
                    self.assertEqual(discovery['rc'], rc)
                    self.assertIn(reason, discovery['stderr'])
        finally:
            tasks_path.write_text(original)

    def test_target_execution_failure_is_reported_with_rc_and_stderr(self):
        collector = self.fixture_role / 'files/controller.py'
        original = collector.read_text()
        try:
            collector.write_text(original.replace('print(json.dumps(observe_target(request)))',
                "sys.stderr.write('fixture observer execution failed\\n'); sys.exit(42)"))
            result, report, calls = self.run_network()
            self.assert_target_unavailable(report, result, 42, 'fixture observer execution failed')
            self.assertEqual(report['controller_ipv4']['target_observer_result']['rc'], 0)
        finally:
            collector.write_text(original)


if __name__ == '__main__':
    unittest.main()
