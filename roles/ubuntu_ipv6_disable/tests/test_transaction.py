"""Run real role transactions with the real engine against /tmp only.

The copied role changes filesystem destinations/owners and DNS observation;
external command names resolve to the stubs below. The controller fixture
checks actual completion/recovery markers, never SSH. No production escape
hatch is added. PID1 scheduling is simulated, not claimed as an integration
test of systemd itself.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

import yaml

from test_playbook import ROLE, REPO, prepare_dracut_definition


STUB = r'''#!/usr/bin/python3
import json,os,sys,subprocess,time
from pathlib import Path
import yaml
root=Path(os.environ['IPV6_FIXTURE_ROOT'])
name=Path(sys.argv[0]).name
args=sys.argv[1:]
fault=os.environ.get('IPV6_FIXTURE_FAULT','')
state=root/'state'
units=root/'units'
units.mkdir(exist_ok=True)
def emit(value):
    print(value)
def unitpath(name):
    return units/(name.removesuffix('.timer').removesuffix('.service')+'.json')
def save(path,data):
    temp=path.with_suffix('.tmp-'+str(os.getpid()))
    temp.write_text(json.dumps(data))
    temp.replace(path)
def once(label):
    path=root/label
    if path.exists(): return False
    path.write_text('used')
    return True
if args and args[0]=='--worker':
    path=Path(args[1])
    data=json.loads(path.read_text())
    retry='--property=Restart=on-failure' in data['options']
    prevented={int(a.split('=',2)[-1]) for a in data['options'] if a.startswith('--property=RestartPreventExitStatus=')}
    attempts=0
    while True:
        attempts+=1
        result=subprocess.run(data['command'],capture_output=True,text=True)
        (root/(path.stem+'.stderr')).write_text(result.stderr)
        data.update(rc=result.returncode,attempts=attempts)
        save(path,data)
        if result.returncode==0 or result.returncode in prevented or not retry or attempts>=10: break
        progress=list(state.glob('recovery-*.json'))
        if progress:
            due=json.loads(progress[0].read_text()).get('next_attempt_at',0)
            (root/'clock').write_text(str(max(float((root/'clock').read_text())+15,due)))
        time.sleep(0.05)
    sys.exit(0)
if name=='systemd-run':
    unit=next(a.split('=',1)[1] for a in args if a.startswith('--unit='))
    cmd=args[args.index('/usr/bin/python3'):]
    data=dict(options=args,command=cmd,active=True)
    path=unitpath(unit)
    save(path,data)
    if not any(a.startswith('--on-active=') for a in args):
        subprocess.Popen(['/usr/bin/python3',str(root/'bin/stub.py'),'--worker',str(path)],
                         stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
elif name=='systemctl':
    if args[0]=='--failed':
        if fault=='verify_failure' and (root/'proc/all/disable_ipv6').read_text()=='1':
            emit('fixture.failed loaded failed failed')
    elif args[0]=='is-active':
        path=unitpath(args[1])
        active=path.exists() and json.loads(path.read_text())['active']
        emit('active' if active else 'inactive')
        sys.exit(0 if active else 3)
    elif args[0]=='show':
        emit('loaded' if unitpath(args[-1]).exists() else 'not-found')
    elif args[0]=='stop':
        if fault=='cancel_failure' and once('cancel-failure-used'):
            sys.exit(1)
        path=unitpath(args[1])
        if path.exists():
            data=json.loads(path.read_text()); data['active']=False; save(path,data)
        else:
            sys.exit(5)
    elif args[0]=='start':
        path=unitpath(args[-1]); data=json.loads(path.read_text())
        if data.get('rc',1)!=0:
            subprocess.Popen(['/usr/bin/python3',str(root/'bin/stub.py'),'--worker',str(path)],
                             stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    elif args[0]!='reset-failed':
        raise RuntimeError('Unexpected systemctl request: '+repr(args))
elif name=='netplan':
    if args[0]=='get':
        base=Path(args[args.index('--root-dir')+1])/'etc/netplan' if '--root-dir' in args else root/'etc/netplan'
        paths=list(base.glob('*.yaml'))
        assert len(paths)==1,paths
        emit(paths[0].read_text())
    elif args==['apply']:
        with (root/'netplan-applies.log').open('a') as stream: stream.write('apply\n')
        if fault=='permanent_failure': sys.exit(1)
        if fault in ('apply_failure','recover_retry','counter_write_failure') and once('apply-failure-used'):
            sys.exit(1)
        if fault=='recover_retry' and once('recover-failure-used'):
            sys.exit(1)
    else:
        raise RuntimeError('Forbidden netplan invocation: '+repr(args))
elif name=='ip':
    emit(json.dumps([dict(ifname='lo',addr_info=[dict(family='inet6',local='::1')])]))
elif name=='ss':
    pass
elif name=='corosync-qnetd-tool':
    emit('fixture: qnetd unavailable'); sys.exit(1)
else:
    raise RuntimeError('Unstubbed command '+name)
'''

CONTROLLER = r'''
import json,os,subprocess,sys,time
from pathlib import Path
root=Path(os.environ['IPV6_FIXTURE_ROOT'])
data=json.load(sys.stdin)
with (root/'controller-calls.jsonl').open('a') as stream: stream.write(json.dumps(data)+'\n')
marker=data.get('marker')
if data.get('recover_token'):
    token=data['recover_token']
    result=subprocess.run(['/usr/bin/python3',str(root/'state/state.py'),'resume','--token',token],
                          capture_output=True,text=True)
    if result.returncode:
        print(json.dumps(dict(ssh=dict(rc=result.returncode),error=result.stderr)))
        sys.exit(0)
    marker=str(root/'state'/('recovered-'+token))
if marker:
    assert Path(marker).is_relative_to(root),marker
    deadline=time.monotonic()+5
    while not Path(marker).exists() and time.monotonic()<deadline: time.sleep(0.02)
rc=0 if not marker or Path(marker).exists() else 1
print(json.dumps(dict(address='127.0.0.1',ssh=dict(rc=rc),http=[])))
'''


class TransactionPlaybookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ipv6-transaction-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.role = self.root / 'roles/ubuntu_ipv6_disable'
        shutil.copytree(ROLE, self.role, ignore=shutil.ignore_patterns('__pycache__'))
        prepare_dracut_definition(self.root)
        self.state = self.root / 'state'
        (self.root / 'clock').write_text('1700000000')
        (self.root / 'boot-id').write_text('11111111-1111-1111-1111-111111111111')
        self.proc = self.root / 'proc'
        for name in ('all', 'default', 'lo', 'fixture0', 'veth_old'):
            path = self.proc / name / 'disable_ipv6'
            path.parent.mkdir(parents=True)
            path.write_text('0')
        netplan = self.root / 'etc/netplan'
        netplan.mkdir(parents=True)
        (netplan / '50-cloud-init.yaml').write_text('network:\n  version: 2\n  ethernets:\n    fixture0: {dhcp4: true}\n')
        (self.root / 'os-release').write_text('ID=ubuntu\n')
        # Change destinations in the disposable copy only; no live-root writes.
        replacements = {
            '/var/lib/ubuntu-ipv6-disable': str(self.state),
            '/run/ubuntu-ipv6-disable': str(self.root / 'run'),
            '/proc/sys/kernel/random/boot_id': str(self.root / 'boot-id'),
            '/etc/netplan': str(netplan),
            '/etc/sysctl.d/99-ubuntu-ipv6-disable.conf': str(self.root / 'etc/sysctl.d/guard.conf'),
            '/etc/cloud/cloud.cfg.d/99-ubuntu-ipv6-disable.cfg': str(self.root / 'etc/cloud/cloud.cfg.d/guard.cfg'),
            '/proc/sys/net/ipv6/conf': str(self.proc),
            '/etc/os-release': str(self.root / 'os-release'),
        }
        engine = self.role / 'files/state.py'
        text = engine.read_text()
        for old, new in replacements.items():
            text = text.replace(old, new)
        text = text.replace("EXTRA_NETPLAN_DIRS = ('/run/netplan', '/lib/netplan')", 'EXTRA_NETPLAN_DIRS = ()')
        text = text.replace('return time.time()', 'return float(Path(' + repr(str(self.root / 'clock')) + ').read_text())')
        text = text.replace("if __name__ == '__main__':", '''
_fixture_save_recovery = save_recovery
def save_recovery(token, progress, status):
    if os.environ.get('IPV6_FIXTURE_FAULT') == 'counter_write_failure':
        raise OSError('fixture counter storage unavailable')
    return _fixture_save_recovery(token, progress, status)

if __name__ == '__main__':''')
        text = text.replace("if __name__ == '__main__':", "socket.getaddrinfo = lambda *args: [(2, 1, 6, '', ('127.0.0.1', 0))]\n\nif __name__ == '__main__':")
        engine.write_text(text)
        for task in (self.role / 'tasks').glob('*.yml'):
            task.write_text(task.read_text().replace('/var/lib/ubuntu-ipv6-disable', str(self.state))
                            .replace('owner: root', 'owner: "' + str(os.getuid()) + '"')
                            .replace('group: root', 'group: "' + str(os.getgid()) + '"'))
        (self.role / 'files/controller.py').write_text(CONTROLLER)
        binary = self.root / 'bin'
        binary.mkdir()
        (binary / 'stub.py').write_text(STUB)
        (binary / 'stub.py').chmod(0o755)
        for name in ('systemd-run', 'systemctl', 'netplan', 'ip', 'ss', 'corosync-qnetd-tool'):
            (binary / name).symlink_to(binary / 'stub.py')
        self.inventory = self.root / 'inventory.yml'
        self.inventory.write_text(yaml.safe_dump(dict(all=dict(children=dict(sandbox_nodes=dict(hosts=dict(
            decoy_tx=dict(ansible_connection='local', ansible_user='fixture', ansible_become=False))))))))
        config = self.root / 'ansible.cfg'
        config.write_text('[defaults]\nroles_path=' + str(self.root / 'roles')
                          + '\nlocal_tmp=' + str(self.root / 'local-tmp')
                          + '\nremote_tmp=' + str(self.root / 'remote-tmp')
                          + '\ninterpreter_python=/usr/bin/python3\n'
                          + 'action_plugins=' + str(self.root / 'actions') + '\n')
        self.env = {**os.environ, 'ANSIBLE_CONFIG': str(config), 'PYTHONDONTWRITEBYTECODE': '1',
                    'IPV6_FIXTURE_ROOT': str(self.root), 'PATH': str(binary) + os.pathsep + os.environ['PATH']}
        self.env.pop('ANSIBLE_ROLES_PATH', None)
        self.env.pop('ANSIBLE_LOG_PATH', None)

    def execute(self, fault='', rollback=False, services=None, mode='apply'):
        self.env['IPV6_FIXTURE_FAULT'] = fault
        variables = dict(target_host='decoy_tx', rollback=rollback, ubuntu_ipv6_disable_mode=mode,
                         ubuntu_ipv6_disable_report_dir=str(self.root / 'reports'),
                         ubuntu_ipv6_disable_recovery_evidence=dict(method='guest-exec', path='fixture-only', completed=True,
                                                                    rc=0, checked_at='2026-12-08T00:00:00+09:00'))
        if services:
            variables['ubuntu_ipv6_disable_services'] = {'decoy_tx': services}
        result = subprocess.run(['ansible-playbook', '-i', str(self.inventory),
                                 str(REPO / 'playbooks/ubuntu_ipv6_disable.yml'), '-e', json.dumps(variables)],
                                env=self.env, capture_output=True, text=True, timeout=45)
        (self.root / 'playbook.log').write_text(result.stdout + result.stderr)
        reports = [json.loads(p.read_text()) for p in (self.root / 'reports').glob('*.json')]
        report = max(reports, key=lambda r: r['collected_at']) if reports else {}
        return result, report

    def test_apply_then_rollback_after_interface_churn_with_unhealthy_qnetd(self):
        result, report = self.execute()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(report['status'], 'applied')
        self.assertTrue(report['arm_acknowledged'])
        self.assertFalse((self.state / 'pending.json').exists())
        shutil.rmtree(self.proc / 'veth_old')
        (self.proc / 'veth_new').mkdir()
        (self.proc / 'veth_new/disable_ipv6').write_text('1')
        result, report = self.execute(rollback=True, services=['corosync-qnetd'])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(report['status'], 'rolled_back')
        self.assertTrue(report['restore_comparison']['ok'])
        self.assertEqual(report['restore_comparison']['disappeared'], ['veth_old'])
        self.assertEqual(report['restore_comparison']['added'], ['veth_new'])
        self.assertFalse(report['checks']['qnetd']['ok'])
        self.assertEqual((self.proc / 'veth_new/disable_ipv6').read_text(), '0')
        self.assertFalse((self.state / 'pending.json').exists())

    def test_apply_failure_rescues_and_records_recovery(self):
        self.check_failure('apply_failure')

    def test_verify_failure_rescues_and_records_recovery(self):
        self.check_failure('verify_failure')

    def test_cancel_failure_rescues_and_records_recovery(self):
        self.check_failure('cancel_failure')

    def test_recovery_service_retries_a_failed_restore(self):
        self.check_failure('recover_retry')
        jobs = [json.loads(p.read_text()) for p in (self.root / 'units').glob('ubuntu-ipv6-retry-*.json')]
        self.assertTrue(any(j.get('attempts', 0) >= 2 for j in jobs))

    def test_permanent_failure_stops_at_engine_limit_and_is_reported(self):
        result, report = self.execute('permanent_failure')
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        progress_files = list(self.state.glob('recovery-*.json'))
        self.assertEqual(len(progress_files), 1)
        progress = json.loads(progress_files[0].read_text())
        self.assertEqual(progress['status'], 'exhausted')
        self.assertEqual(progress['attempts'], progress['limit'])
        self.assertEqual(progress['limit'], 5)
        self.assertTrue((self.state / 'pending.json').exists())
        self.assertFalse(list(self.state.glob('recovered-*')))
        jobs = [json.loads(p.read_text()) for p in (self.root / 'units').glob('ubuntu-ipv6-retry-*.json')]
        self.assertTrue(any(j.get('rc') == 75 and j.get('attempts') == progress['limit'] for j in jobs))
        stderr = ''.join(p.read_text() for p in self.root.glob('ubuntu-ipv6-retry-*.stderr'))
        self.assertIn('Recovery halted: exhausted', stderr)
        calls = (self.root / 'netplan-applies.log').read_text().splitlines()
        self.assertEqual(len(calls), 1 + progress['limit'])
        token = progress['token']
        for action in ('resume', 'recover'):
            stopped = subprocess.run(['/usr/bin/python3', str(self.state / 'state.py'), action, '--token', token],
                                     env=self.env, capture_output=True, text=True, timeout=10)
            self.assertEqual(stopped.returncode, 75)
        self.assertEqual((self.root / 'netplan-applies.log').read_text().splitlines(), calls)
        result, report = self.execute('permanent_failure', mode='verify')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(report['before']['recovery']['status'], 'exhausted')

    def test_counter_write_failure_tries_once_and_new_boot_requires_retry(self):
        result, report = self.execute('counter_write_failure')
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(report['status'], 'failed')
        pending = json.loads((self.state / 'pending.json').read_text())
        token = pending['token']
        marker = self.root / 'run' / ('emergency-' + token + '.json')
        self.assertEqual(json.loads(marker.read_text())['status'], 'succeeded')
        self.assertEqual(len((self.root / 'netplan-applies.log').read_text().splitlines()), 2)
        jobs = [json.loads(p.read_text()) for p in (self.root / 'units').glob('ubuntu-ipv6-retry-*.json')]
        self.assertTrue(any(j.get('rc') == 75 and j.get('attempts') == 1 for j in jobs))
        result, report = self.execute('counter_write_failure', mode='verify')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(report['before']['emergency_recovery']['status'], 'succeeded')
        for rebooted in (False, True):
            if rebooted:
                marker.unlink()
                (self.root / 'boot-id').write_text('22222222-2222-2222-2222-222222222222')
            for action in ('recover', 'resume'):
                stopped = subprocess.run(['/usr/bin/python3', str(self.state / 'state.py'), action, '--token', token],
                                         env=self.env, capture_output=True, text=True, timeout=10)
                self.assertEqual(stopped.returncode, 75)
        self.assertEqual(len((self.root / 'netplan-applies.log').read_text().splitlines()), 2)
        self.env['IPV6_FIXTURE_FAULT'] = ''  # Storage repaired; explicit operator action.
        retry = subprocess.run(['/usr/bin/python3', str(self.state / 'state.py'), 'retry', '--token', token],
                               env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        deadline = time.monotonic() + 5
        while (self.state / 'pending.json').exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse((self.state / 'pending.json').exists())
        self.assertTrue((self.state / ('recovered-' + token)).exists())

    def check_failure(self, fault):
        result, report = self.execute(fault)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(report['status'], 'failed')
        self.assertTrue(report['arm_acknowledged'])
        self.assertEqual(report['automatic_recovery']['ssh']['rc'], 0, result.stdout)
        self.assertFalse((self.state / 'pending.json').exists())
        self.assertEqual((self.proc / 'all/disable_ipv6').read_text(), '0')
        self.assertTrue(list(self.state.glob('recovered-*')))

    def test_unreachable_arm_does_not_claim_armed_or_start_application(self):
        actions = self.root / 'actions'
        actions.mkdir()
        (actions / 'fixture_unreachable.py').write_text(
            'from ansible.plugins.action import ActionBase\n'
            'class ActionModule(ActionBase):\n'
            '    def run(self, tmp=None, task_vars=None):\n'
            '        return dict(unreachable=True,msg="fixture arm acknowledgement lost")\n')
        transaction = self.role / 'tasks/transaction.yml'
        tasks = yaml.safe_load(transaction.read_text())
        arm = next(t for t in tasks[0]['block'] if t['name'].startswith('Snapshot initial'))
        arm['fixture_unreachable'] = arm.pop('ansible.builtin.command')
        transaction.write_text(yaml.safe_dump(tasks, allow_unicode=True, sort_keys=False))
        result, report = self.execute()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(report['arm_unreachable'])
        self.assertFalse(report['arm_acknowledged'])
        self.assertEqual(report['automatic_recovery'], {})
        self.assertFalse(list((self.root / 'units').glob('ubuntu-ipv6-apply-*.json')))

    def test_rollback_resumes_pending_recovery_when_timer_has_been_lost(self):
        result, report = self.execute()
        self.assertEqual(result.returncode, 0, result.stdout)
        # Reconstruct a saved pending transaction with no corresponding unit,
        # as after an intervening reboot. Its immutable recovery is original.
        token = 'c' * 32
        pending = dict(token=token, unit='ubuntu-ipv6-deadman-' + token,
                       recovery='original', selected='original', rollback=False, source={},
                       boot_id=(self.root / 'boot-id').read_text())
        (self.state / 'pending.json').write_text(json.dumps(pending))
        result, report = self.execute(rollback=True, services=['corosync-qnetd'])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(report['status'], 'rolled_back')
        self.assertEqual(report['pending_recovery']['ssh']['rc'], 0)
        self.assertTrue((self.state / ('recovered-' + token)).exists())
        self.assertFalse((self.state / 'pending.json').exists())


if __name__ == '__main__':
    unittest.main()
