"""Pure acceptance checks: failures never turn missing evidence into success."""
import copy
import importlib.util
from pathlib import Path
import unittest

from ansible.errors import AnsibleFilterError

ROLE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('guard', ROLE / 'filter_plugins/initramfs_guard.py')
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def raw(text='', rc=0, stderr=''):
    return dict(rc=rc, stdout=text, stderr=stderr)


LISTING = '''Image: /boot/initrd.img-fixture
Version: dracut-110-fixture
dracut modules:
systemd
base
========================================================================
-rw-r--r--   1 root root 108 Dec  9 16:40 etc/sysctl.d/99-ubuntu-ipv6-disable.conf
'''
QNETD = '''Cluster "fixture":
    Node ID: 1
        Client address: fixture-one:5403
        Ring ID: 1.abc
        Membership node list: 1, 2
    Node ID: 2
        Client address: fixture-two:5403
        Ring ID: 1.abc
        Membership node list: 1, 2
'''
BOOT_A = '11111111-1111-4111-8111-111111111111'
BOOT_B = '22222222-2222-4222-8222-222222222222'
RUN_A = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
RUN_B = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'


def observation(quory=False):
    return dict(failed=raw('old.service loaded failed failed Old fixture\n'),
                addresses=raw('[{"ifname":"lo","addr_info":[{"family":"inet6","local":"::1"}]},'
                              '{"ifname":"eth0","addr_info":[]}]'),
                sysctls={name: dict(value=str(value), error='')
                         for name, value in dict(all=1, default=1, lo=0, eth0=1).items()},
                boot=dict(value='btime 100\n', error=''), boot_id=dict(value=BOOT_A, error=''),
                kernel=raw('fixture-kernel\n'),
                qnetd=raw(QNETD) if quory else None)


class GuardTests(unittest.TestCase):
    def test_listing_requires_real_content_and_root_read_without_diagnostics(self):
        self.assertTrue(guard.listing_ok(raw(LISTING)))
        for bad in ('', 'Version: dracut-110\ndracut modules:\n',
                    LISTING + 'systemd-networkd\n', LISTING + 'zzzz-dracut-default\n',
                    LISTING.replace('99-ubuntu-ipv6-disable.conf', 'other.conf'),
                    LISTING.replace('-rw-r--r--', 'lrwxrwxrwx'),
                    LISTING.replace('Version: dracut-110-fixture', 'Version: unknown')):
            self.assertFalse(guard.listing_ok(raw(bad)), bad)
        for bad in (raw(LISTING, rc=1), raw(LISTING, stderr='Permission denied'), {}, None):
            self.assertFalse(guard.listing_ok(bad))

    def test_qnetd_two_distinct_connections_memberships_and_ring(self):
        self.assertTrue(guard.qnetd_ok(raw(QNETD)))
        self.assertTrue(guard.qnetd_ok(raw(QNETD.replace('Node ID: 1', 'Node ID 1:').replace('Node ID: 2', 'Node ID 2:'))))
        for text in ('', QNETD.split('    Node ID: 2')[0], QNETD + QNETD,
                     QNETD.replace('Node ID: 2', 'Node ID: 1'),
                     QNETD.replace('fixture-two', 'fixture-one'),
                     QNETD.replace('Ring ID: 1.abc', 'Ring ID: 2.def', 1),
                     QNETD.replace('Membership node list: 1, 2', 'Membership node list: 1', 1),
                     QNETD.replace('Ring ID:', 'Unknown field:'),
                     QNETD.replace('1, 2', '1, 2, 3'), QNETD.replace('1, 2', '1,,2'),
                     QNETD.replace('1.abc', 'unknown')):
            self.assertFalse(guard.qnetd_ok(raw(text)), text)
        self.assertFalse(guard.qnetd_ok(raw(QNETD, rc=1)))
        self.assertFalse(guard.qnetd_ok(raw(QNETD, stderr='error')))

    def test_sensor_rejects_command_failure_empty_and_missing_evidence(self):
        for field in ('failed', 'addresses', 'kernel', 'qnetd'):
            value = observation(True)
            value[field]['rc'] = 1
            with self.assertRaises(AnsibleFilterError):
                guard.observation(value)
        for field in ('addresses', 'kernel', 'qnetd'):
            value = observation(True)
            value[field]['stdout'] = ''
            with self.assertRaises(AnsibleFilterError):
                guard.observation(value)
        for field in observation():
            value = observation()
            del value[field]
            with self.assertRaises(AnsibleFilterError):
                guard.observation(value)
        for value in (dict(value='', error=''), dict(value='btime 100\n', error='denied')):
            fixture = observation()
            fixture['boot'] = value
            with self.assertRaises(AnsibleFilterError):
                guard.observation(fixture)
        for value in (dict(value='2', error=''), dict(value='1', error='denied')):
            fixture = observation()
            fixture['sysctls']['eth0'] = value
            with self.assertRaises(AnsibleFilterError):
                guard.observation(fixture)
        for text in ('[]', '', 'not-json', '[{}]'):
            fixture = observation()
            fixture['addresses']['stdout'] = text
            with self.assertRaises(AnsibleFilterError):
                guard.observation(fixture)

    def test_failed_units_empty_is_valid_but_unparseable_is_not(self):
        value = observation()
        value['failed'] = raw('')
        self.assertEqual(guard.observation(value)['failed'], [])
        value['failed'] = raw('cannot list units')
        with self.assertRaises(AnsibleFilterError):
            guard.observation(value)

    def test_post_accepts_only_new_boot_ipv6_loopback_and_no_new_failed_units(self):
        before = guard.observation(observation(True))
        after = copy.deepcopy(before)
        after['boot'] += 1
        after['boot_id'] = BOOT_B
        self.assertTrue(guard.post_ok(before, after, 'quory'))
        after['failed'] = []
        self.assertTrue(guard.post_ok(before, after, 'quory'))
        mutations = [dict(boot=100), dict(boot=99), dict(failed=['new.service']),
                     dict(addresses=[]), dict(qnetd=raw('')), dict(sysctls={})]
        for delta in mutations:
            self.assertFalse(guard.post_ok(before, dict(after, **delta), 'quory'), delta)
        for name in ('all', 'default', 'eth0'):
            bad = copy.deepcopy(after)
            bad['sysctls'][name] = 0
            self.assertFalse(guard.post_ok(before, bad, 'quory'))
        bad = copy.deepcopy(after)
        bad['addresses'][1]['addr_info'] = [dict(family='inet6', local='::1')]
        self.assertFalse(guard.post_ok(before, bad, 'quory'))
        bad['addresses'][1]['addr_info'] = []
        bad['addresses'][0]['addr_info'][0]['local'] = 'invalid-address'
        self.assertFalse(guard.post_ok(before, bad, 'quory'))
        for field in before:
            bad = dict(before)
            del bad[field]
            if field != 'qnetd':
                self.assertFalse(guard.post_ok(bad, after, 'quory'), field)

    def test_retained_record_must_exist_match_node_and_schema(self):
        before = guard.observation(observation(True))
        after = dict(before, boot=101, boot_id=BOOT_B)
        attempt = dict(schema=1, node='quory', run_id=RUN_A)
        record = dict(schema=2, node='quory', before=before, status='reserved', run_id=RUN_A,
                      reservation=dict(epoch=100.5, boot_id=BOOT_A))
        self.assertTrue(guard.record_ok(record, after, 'quory', attempt))
        for bad in (None, {}, dict(record, schema=1), dict(record, node='other'),
                    dict(record, before={}), dict(record, before=None)):
            self.assertFalse(guard.record_ok(bad, after, 'quory', attempt))
        for bad in (None, {}, dict(attempt, node='other'), dict(attempt, run_id=RUN_B)):
            self.assertFalse(guard.record_ok(record, after, 'quory', bad))
        for bad in (dict(record, run_id=RUN_B), dict(record, status='started'),
                    dict(record, reservation={}), dict(record, reservation=dict(epoch=101, boot_id=BOOT_A)),
                    dict(record, reservation=dict(epoch=102, boot_id=BOOT_A)),
                    dict(record, reservation=dict(epoch=100.5, boot_id=BOOT_B)),
                    dict(record, reservation=dict(epoch=float('nan'), boot_id=BOOT_A))):
            self.assertFalse(guard.record_ok(bad, after, 'quory', attempt))

    def test_boot_change_requires_valid_distinct_id_even_when_wall_clock_advances(self):
        before = guard.observation(observation(True))
        for boot_id in (BOOT_A, '', None, 'unknown'):
            self.assertFalse(guard.post_ok(before, dict(before, boot=200, boot_id=boot_id), 'quory'))
        self.assertTrue(guard.post_ok(before, dict(before, boot=200, boot_id=BOOT_B), 'quory'))
        for value in (dict(value='', error=''), dict(value=BOOT_A, error='denied')):
            fixture = observation()
            fixture['boot_id'] = value
            with self.assertRaises(AnsibleFilterError):
                guard.observation(fixture)

    def test_settle_accepts_completed_running_or_degraded_only(self):
        self.assertTrue(guard.settled_ok(raw('running\n')))
        self.assertTrue(guard.settled_ok(raw('degraded\n', rc=1)))
        for bad in (raw(''), raw('starting'), raw('maintenance', rc=1), raw('running', rc=124),
                    raw('degraded', rc=0), raw('running', stderr='error'), {}, None):
            self.assertFalse(guard.settled_ok(bad))


if __name__ == '__main__':
    unittest.main()
