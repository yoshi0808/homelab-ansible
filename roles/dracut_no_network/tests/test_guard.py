"""Policy regressions using captured raw evidence; never inspect real hosts."""
import hashlib
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest


ROLE = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = load('dracut_guard', ROLE / 'filter_plugins/dracut_guard.py')
sensor = load('dracut_sensor', ROLE / 'files/observe.py')


def raw(text, rc=0):
    return dict(rc=rc, stdout=text, stderr='')


def safe():
    return dict(errors=[], cmdline='BOOT_IMAGE=/vmlinuz root=UUID=fixture ro console=tty1 console=ttyS0',
                root_fstype=raw('ext4\n'), config_dir_is_dir=True, crypttab=None, configs={},
                packages=raw('dracut\tinstalled\ndracut-core\tinstalled\ndracut-install\tinstalled\n'
                             'dracut-network\tinstalled\nopen-iscsi\tinstalled\n'))


class GuardTests(unittest.TestCase):
    def test_ansy_and_sandbox_equivalent_evidence_is_safe(self):
        for packages in (safe()['packages'], raw('dracut-core\tinstalled\ndracut-network\tinstalled\n')):
            obs = safe()
            obs['packages'] = packages
            self.assertEqual(guard.dracut_no_network_reasons(obs), [])
        self.assertIsInstance(guard.dracut_no_network_reasons(safe()), list)

    def test_r4a_network_boot_tokens_including_explicit_zero(self):
        for token in ('ip=dhcp', 'ip=', 'netroot=iscsi:fixture', 'nfsroot=fixture', 'rd.iscsi',
                      'rd.iscsi=0', 'rd.iscsi.initiator=fixture', 'rd.neednet=0', 'rd.neednet',
                      'root=nfs:fixture', 'root=nfs4:fixture', 'root=iscsi:fixture', 'root=/dev/nfs'):
            with self.subTest(token=token):
                obs = safe()
                obs['cmdline'] += ' ' + token
                self.assertTrue(any(r.startswith('R4a:') for r in guard.dracut_no_network_reasons(obs)))
        obs = safe()
        obs['cmdline'] += ' skip=dhcp notrd.neednet=1 rd.iscsix=1 root=/dev/mapper/local'
        self.assertEqual(guard.dracut_no_network_reasons(obs), [])

    def test_r4b_all_network_filesystems(self):
        for fstype in ('nfs', 'nfs4', 'cifs', 'smb3'):
            obs = safe()
            obs['root_fstype'] = raw(fstype)
            self.assertTrue(any(r.startswith('R4b:') for r in guard.dracut_no_network_reasons(obs)))

    def test_r4c_installed_packages_and_crypttab(self):
        for name in ('clevis', 'clevis-initramfs', 'clevis-luks:amd64', 'dropbear-initramfs'):
            obs = safe()
            obs['packages']['stdout'] += name + '\tinstalled\n'
            self.assertTrue(any(r.startswith('R4c:') for r in guard.dracut_no_network_reasons(obs)))
        obs = safe()
        obs['packages']['stdout'] += 'clevis\tconfig-files\ndropbear-initramfs\tnot-installed\n'
        obs['crypttab'] = '# encrypted none none _netdev\nlocal UUID=fixture none luks\n'
        self.assertEqual(guard.dracut_no_network_reasons(obs), [])
        obs['crypttab'] += 'remote UUID=fixture none luks,_netdev,discard # comment\n'
        self.assertTrue(any(r.startswith('R4c:') for r in guard.dracut_no_network_reasons(obs)))
        for entry in ('_netdev', 'remote UUID=fixture none _netdev,discard'):
            obs = safe()
            obs['crypttab'] = entry
            self.assertTrue(guard.dracut_no_network_reasons(obs))

    def test_r4d_all_modules_both_assignment_names_and_operators(self):
        for name in sorted(guard.NETWORK_MODULES | {'clevis', 'clevis-luks'}):
            for variable in ('add_dracutmodules', 'force_add_dracutmodules'):
                for operator in ('=', '+='):
                    obs = safe()
                    obs['configs'] = {'fixture.conf': f'{variable}{operator}" local {name} "\n'}
                    self.assertTrue(any(r.startswith('R4d:') for r in guard.dracut_no_network_reasons(obs)), name)

    def test_literal_config_comments_continuations_and_unrelated_names(self):
        obs = safe()
        obs['configs'] = {'fixture.conf': '# add_dracutmodules="nfs"\n'
                          'hostonly="yes"\nadd_dracutmodules+=" crypt ' + '\\' + '\n'
                          ' lvm "; force_add_dracutmodules=" kernel-modules " # nfs\n'
                          'omit_dracutmodules+=" net-lib systemd-networkd "\n'}
        self.assertEqual(guard.dracut_no_network_reasons(obs), [])

    def test_r4e_missing_dracut_directory_and_command_failures(self):
        variants = [dict(config_dir_is_dir=False), dict(errors=['read denied']),
                    dict(packages=raw('dracut-network\tinstalled\n')),
                    dict(packages=raw('dracut-core\tconfig-files\n'))]
        for key in ('root_fstype', 'packages'):
            malformed = 'ext4\nnfs\n' if key == 'root_fstype' else 'garbled\n'
            variants.extend([{key: raw('', 1)}, {key: raw('')}, {key: raw(malformed)}])
        for variant in variants:
            obs = dict(safe(), **variant)
            self.assertTrue(any(r.startswith('R4e:') for r in guard.dracut_no_network_reasons(obs)), variant)
        for key in safe():
            obs = safe()
            del obs[key]
            self.assertTrue(guard.dracut_no_network_reasons(obs), key)
        self.assertTrue(guard.dracut_no_network_reasons(None))
        for state in ('half-configured', 'unpacked', 'unknown'):
            obs = safe()
            obs['packages']['stdout'] += 'clevis\t' + state + '\n'
            self.assertTrue(any(r.startswith('R4e:') for r in guard.dracut_no_network_reasons(obs)))

    def test_r4e_dynamic_or_malformed_config_never_sourced(self):
        for text in ('add_dracutmodules+="$extra"', 'add_dracutmodules="$(echo nfs)"',
                     'add_dracutmodules="`echo nfs`"', 'source /tmp/fixture',
                     'if true; then add_dracutmodules="nfs"; fi', 'add_dracutmodules="unterminated'):
            obs = safe()
            obs['configs'] = {'fixture.conf': text}
            self.assertTrue(any(r.startswith('R4e:') for r in guard.dracut_no_network_reasons(obs)), text)

    def test_all_reasons_accumulate(self):
        obs = safe()
        obs.update(cmdline='ip=dhcp', root_fstype=raw('nfs4'), config_dir_is_dir=False,
                   crypttab='remote UUID=fixture none _netdev', configs={'fixture': 'add_dracutmodules="nfs"'})
        self.assertEqual({r[:3] for r in guard.dracut_no_network_reasons(obs)}, {'R4a', 'R4b', 'R4c', 'R4d', 'R4e'})

    def test_configuration_bytes_match_requirement(self):
        content = (ROLE / 'files/90-no-network.conf').read_bytes()
        self.assertEqual(len(content), 170)
        self.assertEqual(hashlib.sha256(content).hexdigest(),
                         '824e06c388bcee70e8f4b614566d13cab62f494e488d5edeebdf6ca5565d0056')


class SensorTests(unittest.TestCase):
    def test_collect_only_requested_sources_excludes_managed_file_and_vendor_dir(self):
        with tempfile.TemporaryDirectory(prefix='dracut-sensor-') as tmp:
            root = Path(tmp)
            directory = root / 'etc/dracut.conf.d'
            directory.mkdir(parents=True)
            (root / 'proc').mkdir()
            (root / 'proc/cmdline').write_text(safe()['cmdline'])
            (directory / '90-no-network.conf').write_text('add_dracutmodules="nfs"')
            (directory / 'local.conf').write_text('add_dracutmodules="lvm"')
            (root / 'etc/dracut.conf').write_text('hostonly=yes')
            vendor = root / 'usr/lib/dracut/dracut.conf.d'
            vendor.mkdir(parents=True)
            (vendor / 'vendor.conf').write_text('add_dracutmodules="nfs"')
            calls = []

            def run(argv, **kwargs):
                calls.append(argv)
                text = 'ext4\n' if 'findmnt' in argv[0] else safe()['packages']['stdout']
                return subprocess.CompletedProcess(argv, 0, text, '')

            before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
            obs = sensor.collect('/etc/dracut.conf.d/90-no-network.conf', root, run)
            self.assertEqual(guard.dracut_no_network_reasons(obs), [])
            self.assertEqual(len(obs['configs']), 2)
            self.assertEqual(len(calls), 2)
            self.assertEqual(before, {p: p.read_bytes() for p in root.rglob('*') if p.is_file()})
            (directory / 'local.conf').write_bytes(b'\xff')
            self.assertTrue(sensor.collect('/etc/dracut.conf.d/90-no-network.conf', root, run)['errors'])

    def test_failed_commands_and_missing_proc_become_stop_reasons(self):
        with tempfile.TemporaryDirectory(prefix='dracut-sensor-') as tmp:
            def run(argv, **kwargs):
                raise OSError('fixture command unavailable')
            obs = sensor.collect('/etc/dracut.conf.d/90-no-network.conf', Path(tmp), run)
            self.assertTrue(obs['errors'])
            self.assertTrue(guard.dracut_no_network_reasons(obs))


if __name__ == '__main__':
    unittest.main()
