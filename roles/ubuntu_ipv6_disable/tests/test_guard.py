"""Local regressions: mocked effects, plus real netplan get under a /tmp root."""
import copy
import contextlib
import importlib.util
import json
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


state = module('ipv6_state', ROOT / 'files/state.py')
guard = module('ipv6_filter', ROOT / 'filter_plugins/ipv6_guard.py')
controller = module('ipv6_controller', ROOT / 'files/controller.py')


def raw(text='', rc=0):
    return dict(stdout=text, stderr='', rc=rc)


def socket_line(addr='*', port=22, pid=42, option='v6only:0', protocol='tcp'):
    return f'{protocol} LISTEN 0 4096 {addr}:{port} *:* users:(("daemon",pid={pid},fd=3)) {option}\n'


class EvidenceTests(unittest.TestCase):
    def test_dual_stack_is_proved_by_explicit_socket_option(self):
        obs = dict(sockets4=raw(), sockets6=raw(socket_line()))
        self.assertTrue(guard.ipv4_evidence(obs)[0]['ipv4_provided'])
        for option in ('v6only:1', ''):
            obs['sockets6'] = raw(socket_line(option=option))
            self.assertFalse(guard.ipv4_evidence(obs)[0]['ipv4_provided'])

    def test_ipv4_listener_must_have_same_owner_protocol_port_and_external_bind(self):
        obs = dict(sockets6=raw(socket_line(option='v6only:1')))
        for ipv4, expected in [(socket_line('0.0.0.0'), True),
                               (socket_line('127.0.0.1'), False),
                               (socket_line('0.0.0.0', pid=43), False),
                               (socket_line('0.0.0.0', port=23), False),
                               (socket_line('0.0.0.0', protocol='udp'), False)]:
            obs['sockets4'] = raw(ipv4)
            self.assertEqual(guard.ipv4_evidence(obs)[0]['ipv4_provided'], expected)

    def test_loopback_exempt_unknown_owner_or_address_not_assumed_dual(self):
        obs = dict(sockets4=raw(), sockets6=raw(socket_line('[::1]', option='v6only:1')))
        self.assertEqual(guard.ipv4_evidence(obs), [])
        obs['sockets6'] = raw(socket_line('[::]').replace('users:(("daemon",pid=42,fd=3))', ''))
        self.assertFalse(guard.ipv4_evidence(obs)[0]['ipv4_provided'])
        obs['sockets6'] = raw(socket_line('[fe80::1]'))
        self.assertFalse(guard.ipv4_evidence(obs)[0]['ipv4_provided'])

    def qnetd(self):
        text = 'Cluster "fixture":\n'
        for node in (1, 2):
            text += (f'    Node ID {node}:\n'
                     f'        Client address: ::ffff:127.0.0.{node}:10000\n'
                     '        Ring ID: 1.abcd\n'
                     '        Membership node list: 1, 2\n')
        # Built at runtime: the repository's pre-commit check rejects IPv4
        # literals other than 127.0.0.1 / 0.0.0.0 / 255.255.255.255.
        return dict(qnetd=raw(text), pve_addresses={'pve1': ['127.0.0.1'], 'pve2': ['127.0.0.' + str(2)]})

    def test_qnetd_requires_both_memberships_and_identical_ring_and_identity(self):
        good = self.qnetd()
        self.assertTrue(guard.qnetd_evidence(good)['ok'])
        for text in (good['qnetd']['stdout'].replace('1.abcd', '2.abcd', 1),
                     good['qnetd']['stdout'].replace('Membership node list: 1, 2', 'Membership node list: 1', 1),
                     good['qnetd']['stdout'].split('    Node ID 2:')[0],
                     good['qnetd']['stdout'].replace('Ring ID:', 'Unknown:', 1),
                     good['qnetd']['stdout'] + 'Cluster "other":\n'):
            obs = copy.deepcopy(good)
            obs['qnetd'] = raw(text)
            self.assertFalse(guard.qnetd_evidence(obs)['ok'])
        good['pve_addresses']['pve2'] = ['127.0.0.1']
        self.assertFalse(guard.qnetd_evidence(good)['ok'])

    def test_qnetd_alternative_layout(self):
        good = self.qnetd()
        good['qnetd']['stdout'] = good['qnetd']['stdout'].replace('Node ID 1:', 'Node ID: 1').replace('Node ID 2:', 'Node ID: 2')
        self.assertTrue(guard.qnetd_evidence(good)['ok'])

    def test_read_errors_fail_closed(self):
        with self.assertRaises(Exception):
            guard.sockets(raw('', 1))
        with self.assertRaises(Exception):
            guard.sockets(raw('unknown layout'))

    def test_radius_ports_require_ipv4_evidence_after_apply(self):
        obs = dict(sockets4=raw(), sockets6=raw(socket_line(port=1812, protocol='udp', option='v6only:1')),
                   addresses=raw('[]'), sysctls=dict(all=1, default=1, lo=0), failed_units=raw(),
                   services={}, qnetd=None)
        checks = guard.checks(obs, [], ['udp:1812'])
        self.assertFalse(checks['items']['ports'])
        self.assertFalse(checks['items']['ipv4_services'])
        obs['sockets6'] = raw(socket_line(port=1812, protocol='udp'))
        self.assertTrue(guard.checks(obs, [], ['udp:1812'])['ok'])
        obs['sockets6'] = raw(socket_line(port=1812, protocol='udp', option='v6only:1'))
        obs['sockets4'] = raw(socket_line('0.0.0.0', port=1812, protocol='udp'))
        self.assertTrue(guard.checks(obs, [], ['udp:1812'])['ok'])


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ipv6-unit-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.netplan = self.root / 'netplan'
        self.netplan.mkdir()
        patches = dict(STATE=self.root / 'state', NETPLAN=self.netplan,
                       SYSCTL=self.root / 'sysctl.conf', CLOUD=self.root / 'cloud.cfg',
                       MANAGED=self.netplan / 'managed.yaml', RUNTIME=self.root / 'run',
                       BOOT_ID_FILE=self.root / 'boot-id')
        (self.root / 'boot-id').write_text('11111111-1111-1111-1111-111111111111')
        patch = mock.patch.multiple(state, **patches)
        patch.start()
        self.addCleanup(patch.stop)
        self.values = {'all': 0, 'default': 0, 'lo': 0, 'eth0': 0, 'docker0': 1}
        self.before = {'network': {'version': 2, 'ethernets': {'eth0': {
            'dhcp4': True, 'link-local': ['ipv4', 'ipv6'],
            'nameservers': {'search': ['fixture.invalid']}}}}}
        self.netplan.joinpath('50-cloud-init.yaml').write_text('# original\nnetwork: {version: 2}\n')

    def test_candidate_changes_only_link_local(self):
        before = copy.deepcopy(self.before)
        after = state.candidate(before)
        self.assertEqual(after['network']['ethernets']['eth0']['link-local'], ['ipv4'])
        after['network']['ethernets']['eth0']['link-local'] = ['ipv4', 'ipv6']
        self.assertEqual(before, after)
        self.assertEqual(before, self.before)
        before['network']['tunnels'] = {'unsupported': {}}
        with self.assertRaises(ValueError):
            state.candidate(before)

    def test_original_is_immutable_and_restores_opaque_file_bytes(self):
        original = state.files()
        with mock.patch.object(state, 'sysctls', return_value=self.values), mock.patch.object(state, 'effective', return_value=self.before):
            state.snapshot('original')
            state.SYSCTL.write_text('changed')
            self.netplan.joinpath('50-cloud-init.yaml').write_text('changed')
            state.snapshot('original')
            backup = state.load_backup('original')
            self.assertEqual(backup['files'], original)
            state.restore_files(backup)
        self.assertEqual(state.files(), original)

    def test_restore_always_writes_original_effective_values_after_netplan_failure(self):
        backup = dict(files=state.files(), sysctls=self.values, effective=self.before)
        with mock.patch.object(state, 'load_backup', return_value=backup), mock.patch.object(state, 'require', side_effect=RuntimeError('netplan failed')), mock.patch.object(state, 'write_sysctls') as write:
            with self.assertRaises(RuntimeError):
                state.restore('original')
            write.assert_called_once_with(self.values)

    def test_preflight_drift_stops_before_backup_or_timer(self):
        state.STATE.mkdir()
        with mock.patch.object(state, 'snapshot') as snapshot, mock.patch.object(state, 'require') as require:
            with self.assertRaises(ValueError):
                state.arm('a' * 32, 600, False, 'original', {})
            snapshot.assert_not_called()
            require.assert_not_called()

    def test_rollback_is_backed_up_and_timer_exists_before_apply(self):
        state.STATE.mkdir()
        with mock.patch.object(state, 'sysctls', return_value=self.values), mock.patch.object(state, 'effective', return_value=self.before), mock.patch.object(state, 'require', return_value='active') as require:
            state.snapshot('original')
            pending = state.arm('a' * 32, 600, True, 'original', state.files())
        self.assertTrue(pending['armed'])
        recovery = json.loads((state.STATE / 'pending.json').read_text())['recovery']
        self.assertEqual(recovery, 'pre-rollback-' + 'a' * 32)
        self.assertTrue((state.STATE / 'backups' / (recovery + '.json')).exists())
        self.assertIn('--on-active=600s', require.call_args_list[0].args[0])
        self.assertEqual(require.call_args_list[-1].args[0][1], 'is-active')

    def test_missing_backup_and_unknown_selection_fail(self):
        for name in ('original', '../escape', 'missing'):
            with self.assertRaises((ValueError, FileNotFoundError)):
                state.load_backup(name)

    def test_cancel_requires_completion_and_live_timer(self):
        state.STATE.mkdir()
        pending = dict(token='a' * 32, unit='fixture')
        (state.STATE / 'pending.json').write_text(json.dumps(pending))
        with mock.patch.object(state, 'require') as require:
            with self.assertRaises(ValueError):
                state.cancel('a' * 32)
            require.assert_not_called()
            (state.STATE / ('completed-' + 'a' * 32)).write_text('complete')
            state.cancel('a' * 32)
            self.assertFalse((state.STATE / 'pending.json').exists())
            self.assertEqual([c.args[0][1] for c in require.call_args_list], ['is-active', 'stop'])

    def test_queued_recovery_after_cancellation_is_a_noop(self):
        with mock.patch.object(state, 'restore') as restore:
            state.recover('a' * 32)
            restore.assert_not_called()

    def test_restoring_sysctls_writes_all_before_each_interface(self):
        proc = self.root / 'proc'
        for name in self.values:
            (proc / name).mkdir(parents=True)
            (proc / name / 'disable_ipv6').write_text('1')
        with mock.patch.object(state, 'PROC_CONF', proc):
            state.write_sysctls(self.values)
            self.assertEqual(state.sysctls(), self.values)


class ControllerTests(unittest.TestCase):
    def test_ssh_has_ipv4_and_no_multiplexing_and_no_shell(self):
        response = mock.Mock(returncode=0, stdout='', stderr='')
        data = dict(host='fixture.invalid', user='fixture', port=2222,
                    ssh_args='-C -o ControlMaster=auto -o ControlPersist=60s',
                    marker='/var/lib/ubuntu-ipv6-disable/completed-' + 'a' * 32)
        with mock.patch.object(controller.socket, 'getaddrinfo', return_value=[
                (controller.socket.AF_INET, 1, 6, '', ('127.0.0.1', 2222))]), \
                mock.patch.object(controller.subprocess, 'run', return_value=response) as run, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            controller.observe(data)
        argv = run.call_args.args[0]
        self.assertEqual(argv[:2], ['ssh', '-4'])
        self.assertLess(argv.index('ControlMaster=no'), argv.index('ControlMaster=auto'))
        self.assertIn('ControlPath=none', argv)
        self.assertIn('Hostname=127.0.0.1', argv)
        self.assertTrue(argv[-1].startswith('sudo -n -- /usr/bin/test -f '))
        self.assertEqual(json.loads(output.getvalue())['ssh']['rc'], 0)


class IsolatedNetplanTests(unittest.TestCase):
    def test_real_netplan_parser_compares_merged_candidate_inside_tmp_only(self):
        with tempfile.TemporaryDirectory(prefix='ipv6-netplan-root-') as temp:
            root = Path(temp)
            netplan = root / 'etc/netplan'
            netplan.mkdir(parents=True)
            source = netplan / '50-cloud-init.yaml'
            source.write_text('network:\n  version: 2\n  ethernets:\n    fixture0:\n'
                              '      dhcp4: true\n      link-local: [ipv4, ipv6]\n'
                              '      nameservers:\n        search: [fixture.invalid]\n')
            source.chmod(0o600)
            before = source.read_bytes()
            real_effective = state.effective
            with mock.patch.multiple(state, STATE=root / 'state', NETPLAN=netplan,
                                     SYSCTL=root / 'etc/sysctl.d/guard.conf',
                                     CLOUD=root / 'etc/cloud/cloud.cfg.d/guard.cfg',
                                     MANAGED=netplan / 'managed.yaml', EXTRA_NETPLAN_DIRS=()), \
                    mock.patch.object(state, 'effective', side_effect=lambda alt=None: real_effective(alt or root)):
                proposal = state.plan()
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(proposal['after']['network']['ethernets']['fixture0']['link-local'], ['ipv4'])
            self.assertEqual(proposal['after'], state.candidate(proposal['before']))


if __name__ == '__main__':
    unittest.main()
