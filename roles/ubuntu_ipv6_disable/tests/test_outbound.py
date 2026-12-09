"""R6 sender exclusions: observed authy sockets and /tmp-only task execution."""
import json
import subprocess
import types
import unittest

import yaml

from test_guard import guard, raw
import test_playbook
from test_playbook import ROLE, REPO


RULES = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())['ubuntu_ipv6_disable_outbound_udp']


def radius_socket(address, port, pid=23488, process='freeradius', protocol='udp', state='UNCONN'):
    option = 'v6only:1' if ':' in address else ''
    return (f'{protocol} {state} 0 0 {address}:{port} *:* '
            f'users:(("{process}",pid={pid},fd=14)) uid:102 '
            f'cgroup:/system.slice/{process}.service {option}\n')


def authy_observation():
    return dict(os_release='ID=ubuntu\n', sysctls=dict(all=1, default=1, lo=0),
                addresses=raw('[{"ifname":"lo","addr_info":[{"family":"inet6","local":"::1"}]}]'),
                sockets6=raw(radius_socket('[::]', 47257)),
                sockets4=raw(''.join(radius_socket(address, port) for address, port in (
                    ('0.0.0.0', 45511), ('0.0.0.0', 1812), ('0.0.0.0', 1813), ('127.0.0.1', 18120)))),
                services={'freeradius': raw('active\n')}, failed_units=raw(),
                qnetd=None, pve_addresses={}, pending=None, backups=['original.json'])


class OutboundTests(unittest.TestCase):
    def evaluate(self, observation, rules=None):
        return guard.checks(observation, ['freeradius'], ['udp:1812', 'udp:1813'],
                            outbound_udp=RULES['authy'] if rules is None else rules)

    def test_observed_sender_is_excluded_with_reason_and_original_evidence(self):
        observation = authy_observation()
        self.assertFalse(self.evaluate(observation, [])['items']['ipv4_services'])
        checked = self.evaluate(observation)
        self.assertTrue(checked['ok'])
        entry, = checked['ipv4_services']
        self.assertTrue(entry['excluded'])
        self.assertEqual(entry['exclusion_reason'], RULES['authy'][0]['reason'])
        self.assertEqual(entry['raw'], observation['sockets6']['stdout'].strip())
        self.assertFalse(entry['ipv4_provided'])
        self.assertEqual(entry['ipv4_peers'], [])
        self.assertEqual([s['port'] for s in entry['ipv4_sender_peers']], [45511])

    def test_ports_can_change_independently_without_matching_fixed_numbers(self):
        for port6, port4 in ((32768, 60999), (60001, 34000), (60999, 32768)):
            with self.subTest(port6=port6, port4=port4):
                obs = authy_observation()
                obs['sockets6'] = raw(radius_socket('[::]', port6))
                obs['sockets4']['stdout'] = obs['sockets4']['stdout'].replace(':45511 ', f':{port4} ')
                self.assertTrue(self.evaluate(obs)['ok'])

    def test_ports_above_the_configured_range_are_not_excluded(self):
        for port6, port4 in ((61000, 45511), (47257, 61000)):
            with self.subTest(port6=port6, port4=port4):
                obs = authy_observation()
                obs['sockets6'] = raw(radius_socket('[::]', port6))
                obs['sockets4']['stdout'] = obs['sockets4']['stdout'].replace(':45511 ', f':{port4} ')
                self.assertFalse(self.evaluate(obs)['ok'])

    def test_nonmatching_ipv6_only_sockets_still_fail_alongside_excluded_sender(self):
        for extra in (radius_socket('[::]', 47258, process='other'),
                      radius_socket('[::]', 1812), radius_socket('[::]', 1813),
                      radius_socket('[::]', 18120), radius_socket('[::]', 32767),
                      radius_socket('[::]', 47258, protocol='tcp', state='LISTEN'),
                      radius_socket('[::]', 47258, state='ESTAB'),
                      radius_socket('[::]', 47258).replace('pid=23488', 'pid=999'),
                      radius_socket('[::]', 47258).replace('users:(("freeradius",pid=23488,fd=14))', ''),
                      radius_socket('[::]', 47258).replace('fd=14))', 'fd=14),("other",pid=1,fd=1))')):
            with self.subTest(extra=extra):
                obs = authy_observation()
                # Service-port examples intentionally have no matching IPv4 service.
                obs['sockets4']['stdout'] = radius_socket('0.0.0.0', 45511)
                obs['sockets6']['stdout'] += extra
                checked = self.evaluate(obs)
                self.assertFalse(checked['items']['ipv4_services'])
                self.assertTrue(checked['ipv4_services'][0]['excluded'])
                self.assertNotIn('excluded', checked['ipv4_services'][1])

    def test_ipv4_sender_requires_same_pid_process_range_and_wildcard(self):
        for peer in ('', radius_socket('0.0.0.0', 45511, pid=999),
                     radius_socket('0.0.0.0', 45511, process='other'),
                     radius_socket('127.0.0.1', 45511), radius_socket('0.0.0.0', 1812),
                     radius_socket('0.0.0.0', 45511, protocol='tcp'),
                     radius_socket('0.0.0.0', 45511, state='ESTAB')):
            with self.subTest(peer=peer):
                obs = authy_observation()
                obs['sockets4'] = raw(peer)
                checked = self.evaluate(obs)
                self.assertFalse(checked['items']['ipv4_services'])
                self.assertNotIn('excluded', checked['ipv4_services'][0])

    def test_exclusion_does_not_satisfy_required_service_ports(self):
        obs = authy_observation()
        obs['sockets4'] = raw(radius_socket('0.0.0.0', 45511))
        checked = self.evaluate(obs)
        self.assertTrue(checked['items']['ipv4_services'])
        self.assertFalse(checked['items']['ports'])
        self.assertFalse(checked['ok'])

    def test_invalid_rules_fail_before_classification_even_without_sockets(self):
        rule = RULES['authy'][0]
        for invalid in ({}, 'freeradius', [dict(rule, reason='')], [dict(rule, process='')],
                        [dict(rule, unexpected=True)], [dict(rule, port_range=[47257, 47257])],
                        [dict(rule, port_range=[True, 65535])], [dict(rule, port_range=[0, 65536])],
                        [dict(rule, port_range='32768:65535')], [dict(process='freeradius')]):
            with self.subTest(invalid=invalid), self.assertRaises(guard.AnsibleFilterError):
                guard.ipv4_evidence(dict(sockets4=raw(), sockets6=raw()), invalid)

    def test_hosts_without_rules_have_identical_evidence_and_checks_to_head(self):
        source = subprocess.run(['git', 'show', 'HEAD:roles/ubuntu_ipv6_disable/filter_plugins/ipv6_guard.py'],
                                cwd=REPO, capture_output=True, text=True, check=True).stdout
        previous = types.ModuleType('previous_ipv6_guard')
        exec(compile(source, 'HEAD:ipv6_guard.py', 'exec'), previous.__dict__)
        for host in ('ansy', 'monnie', 'quory', 'sandbox'):
            self.assertNotIn(host, RULES)
            for line in (radius_socket('[::]', 47257), radius_socket('[::]', 1812),
                         radius_socket('[::]', 1812).replace('v6only:1', 'v6only:0'), ''):
                obs = authy_observation()
                obs['sockets6'] = raw(line)
                self.assertEqual(guard.ipv4_evidence(obs, RULES.get(host, [])), previous.ipv4_evidence(obs))
                self.assertEqual(self.evaluate(obs, RULES.get(host, [])),
                                 previous.checks(obs, ['freeradius'], ['udp:1812', 'udp:1813']))


class OutboundPlaybookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_playbook.PlaybookTests.setUpClass.__func__(cls)
        cls.sensor.write_text(cls.sensor.read_text().replace(repr(cls.observation), repr(authy_observation())))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    execute = test_playbook.PlaybookTests.execute

    def variables(self, enabled=True):
        return dict(ubuntu_ipv6_disable_outbound_udp={'decoy_one': RULES['authy']} if enabled else {},
                    ubuntu_ipv6_disable_services={'decoy_one': ['freeradius']},
                    ubuntu_ipv6_disable_ports={'decoy_one': ['udp:1812', 'udp:1813']})

    def test_verify_saves_exclusion_and_unconfigured_verify_fails(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                result = self.execute(dict(self.variables(enabled), ubuntu_ipv6_disable_mode='verify'))
                reports = [json.loads(p.read_text()) for p in (self.root / 'reports').glob('*.json')]
                report = max(reports, key=lambda r: r['collected_at'])
                self.assertEqual(result.returncode == 0, enabled, result.stdout + result.stderr)
                self.assertEqual(report['checks']['items']['ipv4_services'], enabled)
                self.assertEqual(report['checks']['items']['ports'], True)
                self.assertEqual(report['controller_ipv4']['ssh']['rc'], 0)
                self.assertIsInstance(report['checks']['ipv4_services'], list)
                entry, = report['checks']['ipv4_services']
                self.assertEqual(entry.get('excluded', False), enabled)
                if enabled:
                    self.assertEqual(entry['exclusion_reason'], RULES['authy'][0]['reason'])
                    self.assertEqual(entry['ipv4_peers'], [])
                    self.assertFalse(entry['ipv4_provided'])
                    self.assertEqual(report['status'], 'verified')
                else:
                    self.assertEqual(report['status'], 'failed')

    def test_preflight_consumes_exclusion_and_retains_rollback_bypass(self):
        for enabled, rollback, expected in ((True, False, True), (False, False, False), (True, True, True)):
            with self.subTest(enabled=enabled, rollback=rollback):
                result = self.execute(dict(self.variables(enabled), rollback=rollback), check=True)
                self.assertEqual(result.returncode == 0, expected, result.stdout + result.stderr)
                if expected:
                    self.assertIn('planned', result.stdout)
                    self.assertIn('changed=0', result.stdout)
                if enabled and not rollback:
                    self.assertIn('"excluded": true', result.stdout)
                    self.assertIn(RULES['authy'][0]['reason'], result.stdout)
                else:
                    self.assertNotIn('"excluded": true', result.stdout)


if __name__ == '__main__':
    unittest.main()
