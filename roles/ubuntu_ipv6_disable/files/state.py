#!/usr/bin/python3
"""IPv6 observations, isolated netplan plan, and recoverable transactions.

inspect/plan only read target configuration (plan writes a temporary root).
Health decisions and report persistence belong to Ansible and its filters.
Mutation commands are installed only after Ansible's preflight has passed.
"""

import argparse
import base64
import copy
import fcntl
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone, timedelta

import yaml

STATE = Path('/var/lib/ubuntu-ipv6-disable')
RUNTIME = Path('/run/ubuntu-ipv6-disable')
BOOT_ID_FILE = Path('/proc/sys/kernel/random/boot_id')
NETPLAN = Path('/etc/netplan')
SYSCTL = Path('/etc/sysctl.d/99-ubuntu-ipv6-disable.conf')
CLOUD = Path('/etc/cloud/cloud.cfg.d/99-ubuntu-ipv6-disable.cfg')
MANAGED = NETPLAN / '99-ubuntu-ipv6-disable.yaml'
PROC_CONF = Path('/proc/sys/net/ipv6/conf')
EXTRA_NETPLAN_DIRS = ('/run/netplan', '/lib/netplan')
SECTIONS = ('ethernets', 'wifis', 'bonds', 'bridges', 'vlans', 'vrfs',
            'dummy-devices', 'virtual-ethernets')
JST = timezone(timedelta(hours=9))
RECOVERY_DELAYS = (15, 60, 300, 900)
MAX_RECOVERY_ATTEMPTS = len(RECOVERY_DELAYS) + 1
RECOVERY_HALTED_EXIT = 75
RETRY_PROPERTIES = ['--property=Restart=on-failure', '--property=RestartSec=15s',
                    '--property=StartLimitIntervalSec=0',
                    '--property=RestartPreventExitStatus=' + str(RECOVERY_HALTED_EXIT)]


class RecoveryHalted(RuntimeError):
    """Exit without systemd restarting the recovery service."""


class RecoveryDeferred(RuntimeError):
    """Keep the recovery service retryable without consuming another attempt."""


def recovery_now():
    return time.time()


def current_boot_id():
    value = BOOT_ID_FILE.read_text().strip()
    if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value):
        raise ValueError('Cannot identify the current boot')
    return value


def prepare_runtime():
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if RUNTIME.is_symlink() or RUNTIME.stat().st_uid != os.geteuid() or RUNTIME.stat().st_mode & 0o077:
        raise ValueError('Recovery runtime directory must be private and owned by the executing identity')
    with tempfile.TemporaryFile(dir=RUNTIME) as probe:
        probe.write(b'emergency-guard-ready')
        probe.flush()
        os.fsync(probe.fileno())


def emergency_path(token):
    return RUNTIME / ('emergency-' + token + '.json')


def emergency_observation(token):
    path = emergency_path(token)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return dict(status='claimed', detail='Emergency marker unreadable; explicit retry required')


def require_recovery_authority(pending):
    if pending.get('boot_id') != current_boot_id():
        raise RecoveryHalted('Pending transaction belongs to another or unknown boot; explicit retry required')
    if emergency_path(pending['token']).exists():
        raise RecoveryHalted('Emergency recovery already claimed in this boot; explicit retry required')


def run(argv, timeout=30):
    try:
        result = subprocess.run(argv, text=True, capture_output=True, timeout=timeout,
                                env={**os.environ, 'LC_ALL': 'C'})
    except OSError as error:
        return dict(rc=127, stdout='', stderr=str(error))
    except subprocess.TimeoutExpired:
        return dict(rc=124, stdout='', stderr=f'{argv[0]} timed out')
    return dict(rc=result.returncode, stdout=result.stdout, stderr=result.stderr)


def require(argv, timeout=30):
    result = run(argv, timeout)
    if result['rc']:
        raise RuntimeError(f"{argv[0]} failed: {result['stderr']}")
    return result['stdout']


def blob(path):
    if path.is_symlink():
        raise ValueError(f'Symlink configuration is unsupported: {path}')
    if not path.exists():
        return None
    stat = path.stat()
    if not path.is_file():
        raise ValueError(f'Not a regular file: {path}')
    return dict(data=base64.b64encode(path.read_bytes()).decode(),
                mode=stat.st_mode & 0o777, uid=stat.st_uid, gid=stat.st_gid)


def files():
    return {str(p): blob(p) for p in sorted(NETPLAN.glob('*.yaml')) + [SYSCTL, CLOUD]}


def effective(root=None):
    argv = ['netplan', 'get']
    if root:
        argv += ['--root-dir', str(root)]
    value = yaml.safe_load(require(argv))
    if not isinstance(value, dict) or not value.get('network'):
        raise ValueError('netplan get did not return a nonempty network mapping')
    return value


def candidate(before):
    """Change only per-device link-local; reject unhandled network definitions."""
    after = copy.deepcopy(before)
    network = after['network']
    unknown = set(network) - set(SECTIONS) - {'version', 'renderer'}
    if unknown:
        raise ValueError(f'Unsupported netplan sections: {sorted(unknown)}')
    count = 0
    for section in SECTIONS:
        for name, device in network.get(section, {}).items():
            if not isinstance(device, dict):
                raise ValueError(f'Invalid netplan device: {name}')
            # Preserve IPv4 link-local if explicitly enabled; remove only IPv6.
            device['link-local'] = [v for v in device.get('link-local', ['ipv6'])
                                    if v == 'ipv4']
            count += 1
    if not count:
        raise ValueError('No supported netplan managed interfaces')
    return after


def plan():
    # Consolidation avoids sequence concatenation and shadowing. Do not silently
    # delete configuration owned by /run or /lib generators.
    for directory in EXTRA_NETPLAN_DIRS:
        if list(Path(directory).glob('*.yaml')):
            raise ValueError(f'Additional netplan sources in {directory}; stop for review')
    for path in sorted(CLOUD.parent.glob('*.cfg')):
        if path.name > CLOUD.name:
            network = (yaml.safe_load(path.read_text()) or {}).get('network')
            if network is not None and network.get('config') != 'disabled':
                raise ValueError('Later cloud-init network configuration would override suppression')
    if (STATE / 'backups/original.json').exists():
        load_backup('original')
    source = files()
    before = effective()
    wanted = candidate(before)
    with tempfile.TemporaryDirectory(prefix='ubuntu-ipv6-plan-') as temp:
        root = Path(temp)
        dest = root / 'etc/netplan'
        dest.mkdir(parents=True)
        path = dest / MANAGED.name
        path.write_text(yaml.safe_dump(wanted, sort_keys=False))
        path.chmod(0o600)
        # `netplan get` uses libnetplan's parser and validated State. Do not
        # call CLI generate: some versions reload the real udev daemon even
        # when --root-dir is supplied.
        after = effective(root)
    if candidate(before) != after:
        raise ValueError('Merged candidate differs beyond the requested link-local edit')
    if files() != source or effective() != before:
        raise ValueError('Configuration changed while planning')
    return dict(before=before, after=after, source=source,
                yaml=yaml.safe_dump(wanted, sort_keys=False))


def sysctls():
    return {p.parent.name: int(p.read_text().strip()) for p in
            sorted(PROC_CONF.glob('*/disable_ipv6'))}


def latest_completed():
    completed = sorted((p for p in STATE.glob('completed-*')
                        if not (STATE / p.name.replace('completed-', 'recovered-', 1)).exists()),
                       key=lambda p: p.stat().st_mtime_ns)
    return completed[-1].read_text() if completed else None


def inspect(services):
    pending = json.loads((STATE / 'pending.json').read_text()) if (STATE / 'pending.json').exists() else None
    observation = dict(
        collected_at=datetime.now(JST).isoformat(),
        latest_operation_completed_at=latest_completed(),
        os_release=Path('/etc/os-release').read_text(),
        sysctls=sysctls(),
        addresses=run(['ip', '-j', '-6', 'addr', 'show']),
        sockets4=run(['ss', '-H', '-O', '-4', '-lntup', '-e', '--inet-sockopt']),
        sockets6=run(['ss', '-H', '-O', '-6', '-lntup', '-e', '--inet-sockopt']),
        failed_units=run(['systemctl', '--failed', '--no-legend', '--plain']),
        services={s: run(['systemctl', 'is-active', s]) for s in services},
        qnetd=run(['corosync-qnetd-tool', '-l', '-v']) if 'corosync-qnetd' in services else None,
        pve_addresses={}, pve_resolution_errors={},
        backups=sorted(p.name for p in (STATE / 'backups').glob('*.json')),
        pending={k: v for k, v in pending.items() if k != 'source'} if pending else None,
        emergency_recovery=emergency_observation(pending['token']) if pending else None,
        retry_required_after_boot=bool(pending and pending.get('boot_id') != current_boot_id()),
        recovery=recovery_state(pending['token']) if pending else None)
    if 'corosync-qnetd' in services:
        for name in ('pve1', 'pve2'):
            try:
                observation['pve_addresses'][name] = sorted({item[4][0] for item in
                    socket.getaddrinfo(name + '.internal', None, socket.AF_INET)})
            except socket.gaierror as error:
                observation['pve_addresses'][name] = []
                observation['pve_resolution_errors'][name] = str(error)
    return observation


def write(path, content, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content.encode() if isinstance(content, str) else content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def snapshot(name):
    path = STATE / 'backups' / (name + '.json')
    if path.exists():
        # The original backup is immutable, including on a resumed apply.
        return
    data = dict(files=files(), sysctls=sysctls(), effective=effective(),
                created_at=datetime.now(JST).isoformat())
    validate_backup(data)
    write(path, json.dumps(data))


def load_backup(name):
    if not re.fullmatch(r'(original|pre-rollback-[a-f0-9]{32})', name):
        raise ValueError('Unknown backup identifier')
    return validate_backup(json.loads((STATE / 'backups' / (name + '.json')).read_text()))


def validate_backup(data):
    if (not {'all', 'default', 'lo'} <= set(data['sysctls'])
            or any(not re.fullmatch(r'[\w.:-]+', k) or v not in (0, 1) for k, v in data['sysctls'].items())
            or not isinstance(data.get('files'), dict)
            or not {str(SYSCTL), str(CLOUD)} <= set(data['files'])
            or not data.get('effective', {}).get('network')):
        raise ValueError('Incomplete sysctl backup')
    for name, entry in data['files'].items():
        if name not in {str(SYSCTL), str(CLOUD)} and not (Path(name).parent == NETPLAN and name.endswith('.yaml')):
            raise ValueError('Invalid backup path')
        if entry is not None:
            base64.b64decode(entry['data'], validate=True).decode()
            if not (0 <= entry['mode'] <= 0o777 and entry['uid'] >= 0 and entry['gid'] >= 0):
                raise ValueError('Invalid backup metadata')
    return data


def restore_files(data):
    allowed = {str(SYSCTL), str(CLOUD)}
    for name in data['files']:
        if name not in allowed and not (Path(name).parent == NETPLAN and name.endswith('.yaml')):
            raise ValueError('Invalid backup path')
    for path in NETPLAN.glob('*.yaml'):
        if str(path) not in data['files']:
            path.unlink()
    for name, entry in data['files'].items():
        path = Path(name)
        if entry is None:
            path.unlink(missing_ok=True)
        else:
            # Files are opaque, preserving comments and original cloud-init data.
            write(path, base64.b64decode(entry['data']).decode(), entry['mode'])
            os.chown(path, entry['uid'], entry['gid'])


def write_sysctls(values):
    # all first: writing it affects every interface. Explicit per-interface
    # writes afterwards recover heterogeneous original values, including lo.
    # New links have no saved per-link value; use the saved default explicitly.
    values = {name: values.get(name, values['default']) for name in set(values) | set(sysctls())}
    for name in ['all', 'default'] + sorted(set(values) - {'all', 'default'}):
        path = PROC_CONF / name / 'disable_ipv6'
        if path.exists():
            path.write_text(str(values[name]))
        elif name in ('all', 'default', 'lo'):
            raise ValueError(f'Missing required sysctl {name}')


def restore_comparison(saved, current):
    required_missing = sorted({'all', 'default', 'lo'} - set(current))
    mismatches = {k: dict(expected=saved.get(k, saved['default']), actual=v)
                  for k, v in current.items() if v != saved.get(k, saved['default'])}
    return dict(ok=not required_missing and not mismatches, mismatches=mismatches,
                required_missing=required_missing, disappeared=sorted(set(saved) - set(current)),
                added=sorted(set(current) - set(saved)))


def compare(name):
    data = load_backup(name)
    result = restore_comparison(data['sysctls'], sysctls())
    result['netplan_matches'] = effective() == data['effective']
    result['ok'] = result['ok'] and result['netplan_matches']
    return result


def restore(name):
    data = load_backup(name)
    restore_files(data)
    # Restore sysctls even when netplan apply fails, and report that failure.
    try:
        require(['netplan', 'apply'], timeout=90)
    finally:
        write_sysctls(data['sysctls'])
    if not compare(name)['ok']:
        raise ValueError('Restored values differ from backup (existing links and netplan)')


def arm(token, seconds, rollback, selected, expected):
    if (STATE / 'pending.json').exists():
        raise ValueError('Unfinished transaction: allow timer recovery or use explicit rollback')
    if files() != expected:
        raise ValueError('Configuration changed after preflight')
    prepare_runtime()
    boot_id = current_boot_id()
    if rollback:
        load_backup(selected)
        recovery = 'pre-rollback-' + token
        snapshot(recovery)
    else:
        snapshot('original')
        load_backup('original')
        recovery = 'original'
    unit = 'ubuntu-ipv6-deadman-' + token
    pending = dict(token=token, unit=unit, recovery=recovery, selected=selected,
                   rollback=rollback, source=expected, boot_id=boot_id)
    try:
        require(['systemd-run', '--unit=' + unit, '--on-active=' + str(seconds) + 's',
                 '--timer-property=AccuracySec=1s'] + RETRY_PROPERTIES + ['/usr/bin/python3',
                 str(STATE / 'state.py'), 'recover', '--token', token])
        require(['systemctl', 'is-active', unit + '.timer'])
        # The caller holds flock. A timer firing here waits until pending is
        # committed, and application still cannot begin before this succeeds.
        write(STATE / 'pending.json', json.dumps(pending))
    except Exception:
        run(['systemctl', 'stop', unit + '.timer'])
        raise
    return dict(armed=True, token=token, unit=unit)


def pending_for(token):
    pending = json.loads((STATE / 'pending.json').read_text())
    if pending['token'] != token:
        raise ValueError('Transaction token mismatch')
    return pending


def apply(token):
    pending = pending_for(token)
    require(['systemctl', 'is-active', pending['unit'] + '.timer'])
    if files() != pending['source']:
        raise ValueError('Configuration changed after timer was armed')
    if pending['rollback']:
        restore(pending['selected'])
    else:
        proposal = plan()
        # Timer already armed before any network/cloud-init/sysctl mutation.
        write(CLOUD, 'network: {config: disabled}\n')
        for path in NETPLAN.glob('*.yaml'):
            path.unlink()
        write(MANAGED, proposal['yaml'])
        if effective() != proposal['after']:
            raise ValueError('Actual merged configuration differs from preflight')
        write(SYSCTL, 'net.ipv6.conf.all.disable_ipv6 = 1\n'
              'net.ipv6.conf.default.disable_ipv6 = 1\n'
              'net.ipv6.conf.lo.disable_ipv6 = 0\n', 0o644)
        require(['netplan', 'apply'], timeout=90)
        write_sysctls({name: (0 if name == 'lo' else 1) for name in sysctls()})
    write(STATE / ('completed-' + token), datetime.now(JST).isoformat())


def recover(token):
    # A timer service queued just before cancellation may acquire the lock
    # after cancel removed pending.json. It must exit without restoring.
    if not (STATE / 'pending.json').exists():
        return
    pending = json.loads((STATE / 'pending.json').read_text())
    if pending['token'] != token:
        return  # A stale service must not restore a subsequent transaction.
    require_recovery_authority(pending)
    progress = recovery_state(token)
    require_recovery_budget(progress)
    due = progress.get('next_attempt_at', 0)
    now = recovery_now()
    if due - now > max(RECOVERY_DELAYS):
        # Every legitimate interval is at most 900s. A larger remaining wait
        # indicates a clock rollback; make this attempt due now. The normal
        # attempt save below persists the next schedule without another wait.
        due = now
        print('Recovery clock rollback detected; retrying now', file=sys.stderr, flush=True)
    if now < due:
        raise RecoveryDeferred('Recovery deferred until ' + datetime.fromtimestamp(due, JST).isoformat())
    # Persist before netplan apply. The common flock and counter bound attempts
    # across both timer and resume services, including process interruption.
    progress['attempts'] += 1
    progress['next_attempt_at'] = (recovery_now() + RECOVERY_DELAYS[progress['attempts'] - 1]
                                   if progress['attempts'] < MAX_RECOVERY_ATTEMPTS else 0)
    try:
        save_recovery(token, progress, 'retrying')
    except OSError as error:
        emergency_recover(pending, error)
    try:
        restore(pending['recovery'])
        # Clear only our failed apply unit; retain its journal for diagnosis.
        run(['systemctl', 'reset-failed', 'ubuntu-ipv6-apply-' + token + '.service'])
        stop_timer(pending['unit'])
        write(STATE / ('recovered-' + token), datetime.now(JST).isoformat())
        save_recovery(token, progress, 'succeeded')
        (STATE / 'pending.json').unlink()
    except Exception as error:
        progress['last_error_type'] = type(error).__name__
        if progress['attempts'] >= MAX_RECOVERY_ATTEMPTS:
            save_recovery(token, progress, 'exhausted')
            # Even if timer cleanup fails, all later recover calls check the
            # persisted budget before touching configuration.
            try:
                stop_timer(pending['unit'])
            except Exception:
                print('Recovery timer cleanup failed; persisted budget still blocks recovery', file=sys.stderr)
            raise RecoveryHalted(recovery_message(progress)) from error
        # Wait the full interval after a failed/timed-out apply as well.
        progress['next_attempt_at'] = recovery_now() + RECOVERY_DELAYS[progress['attempts'] - 1]
        save_recovery(token, progress, 'retrying')
        raise


def emergency_recover(pending, counter_error):
    """Try once without persistent accounting, with a boot-local O_EXCL fence."""
    require_recovery_authority(pending)
    token = pending['token']
    path = emergency_path(token)
    claim = dict(token=token, boot_id=current_boot_id(), status='attempting',
                 counter_error_type=type(counter_error).__name__, attempted_at=datetime.now(JST).isoformat())
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError as error:
        raise RecoveryHalted('Cannot claim the boot-local emergency guard; explicit retry required') from error
    with os.fdopen(fd, 'w') as stream:
        json.dump(claim, stream)
        stream.flush()
        os.fsync(stream.fileno())
    # The claim precedes restore and survives process/service restarts. Even
    # a killed or failing worker cannot grant itself a second attempt.
    try:
        restore(pending['recovery'])
        claim['status'] = 'succeeded'
    except Exception as error:
        claim.update(status='failed', restore_error_type=type(error).__name__)
    try:
        stop_timer(pending['unit'])
    except Exception:
        claim['timer_stop_failed'] = True
    try:
        write(path, json.dumps(claim))
    except OSError:
        pass  # The original claim still fences every later worker.
    raise RecoveryHalted('Emergency recovery attempted once: ' + claim['status']
                         + '; token=' + token + '; pending retained; explicit retry required')


def recovery_state(token):
    path = STATE / ('recovery-' + token + '.json')
    if not path.exists():
        return dict(token=token, status='ready', attempts=0, limit=MAX_RECOVERY_ATTEMPTS)
    try:
        value = json.loads(path.read_text())
        if (value['token'] != token or type(value['attempts']) is not int
                or value['attempts'] < 0 or value['limit'] != MAX_RECOVERY_ATTEMPTS
                or type(value.get('next_attempt_at', 0)) not in (int, float)
                or not math.isfinite(value.get('next_attempt_at', 0))
                or value.get('next_attempt_at', 0) < 0
                or (value['attempts'] > 0 and value['status'] == 'retrying' and 'next_attempt_at' not in value)
                or value['status'] not in ('ready', 'retrying', 'paused', 'exhausted', 'succeeded')):
            raise ValueError('Invalid recovery marker')
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise RecoveryHalted('Invalid recovery marker; pending retained; inspect before retry') from error
    return value


def save_recovery(token, progress, status):
    progress.update(status=status, updated_at=datetime.now(JST).isoformat())
    write(STATE / ('recovery-' + token + '.json'), json.dumps(progress))


def recovery_message(progress):
    return (f"Recovery halted: {progress['status']}; attempts={progress['attempts']}/"
            f"{progress['limit']}; token={progress['token']}; pending retained; inspect before explicit retry")


def require_recovery_budget(progress):
    if progress['status'] in ('paused', 'exhausted') or progress['attempts'] >= MAX_RECOVERY_ATTEMPTS:
        if progress['attempts'] >= MAX_RECOVERY_ATTEMPTS and progress['status'] != 'paused':
            # Also covers a worker killed during its last permitted attempt.
            progress['status'] = 'exhausted'
            try:
                save_recovery(progress['token'], progress, 'exhausted')
            except OSError:
                pass  # Journal still records the halt; never touch netplan.
        raise RecoveryHalted(recovery_message(progress))


def stop_unit(unit):
    result = run(['systemctl', 'stop', unit])
    loaded = run(['systemctl', 'show', '--property=LoadState', '--value', unit]) if result['rc'] else None
    if result['rc'] and loaded['stdout'].strip() != 'not-found':
        raise RuntimeError('Could not stop recovery unit ' + unit)


def stop_timer(unit):
    stop_unit(unit + '.timer')


def pause(token):
    """Stop automatic recovery while retaining the pending transaction."""
    pending = pending_for(token)
    try:
        progress = recovery_state(token)
    except RecoveryHalted:
        stop_recovery_workers(pending)
        raise
    save_recovery(token, progress, 'paused')
    # The caller holds flock: no recovery can be changing network state now.
    # Record paused first so queued or restarted workers cannot apply again.
    stop_recovery_workers(pending)
    return dict(paused=True, token=token)


def stop_recovery_workers(pending):
    stop_timer(pending['unit'])
    stop_unit(pending['unit'] + '.service')
    stop_unit('ubuntu-ipv6-retry-' + pending['token'] + '.service')


def retry(token):
    """An explicit operator action grants a fresh budget after inspection."""
    pending = pending_for(token)
    needs_authority = pending.get('boot_id') != current_boot_id() or emergency_path(token).exists()
    load_backup(pending['recovery'])
    stamp = datetime.now(JST).strftime('%Y%m%dT%H%M%S%f%z')
    try:
        progress = recovery_state(token)
    except RecoveryHalted:
        # Only this explicit action may replace an invalid counter. Preserve
        # exact bytes (including malformed UTF-8) before writing a fresh one.
        stop_recovery_workers(pending)
        raw = (STATE / ('recovery-' + token + '.json')).read_bytes()
        write(STATE / ('recovery-corrupt-' + token + '-' + stamp + '.json'), raw)
    else:
        if (not needs_authority and progress['status'] not in ('paused', 'exhausted')
                and progress['attempts'] < MAX_RECOVERY_ATTEMPTS):
            raise ValueError('Pause recovery before requesting a fresh retry budget')
        pause(token)
        write(STATE / ('recovery-history-' + token + '-' + stamp + '.json'), json.dumps(progress))
    progress = dict(token=token, attempts=0, limit=MAX_RECOVERY_ATTEMPTS)
    save_recovery(token, progress, 'ready')
    # Only explicit retry may authorize the new boot or clear an emergency
    # claim. Archive it first; a failed write keeps the old fence in place.
    prepare_runtime()
    if emergency_path(token).exists():
        write(STATE / ('recovery-emergency-' + token + '-' + stamp + '.json'), emergency_path(token).read_bytes())
    pending['boot_id'] = current_boot_id()
    write(STATE / 'pending.json', json.dumps(pending))
    emergency_path(token).unlink(missing_ok=True)
    return resume(token)


def resume(token):
    """Restart recoverable work within its authorized boot after timer loss."""
    pending = pending_for(token)
    require_recovery_authority(pending)
    require_recovery_budget(recovery_state(token))
    load_backup(pending['recovery'])
    unit = 'ubuntu-ipv6-retry-' + token
    loaded = run(['systemctl', 'show', '--property=LoadState', '--value', unit + '.service'])
    if loaded['stdout'].strip() == 'not-found':
        require(['systemd-run', '--unit=' + unit, '--no-block'] + RETRY_PROPERTIES
                + ['/usr/bin/python3', str(STATE / 'state.py'), 'recover', '--token', token])
    else:
        if loaded['rc'] or loaded['stdout'].strip() != 'loaded':
            raise RuntimeError('Cannot determine recovery service state')
        require(['systemctl', 'start', '--no-block', unit + '.service'])
    return dict(recovery_scheduled=True, token=token)


def cancel(token):
    pending = pending_for(token)
    if not (STATE / ('completed-' + token)).exists():
        raise ValueError('Application has not completed')
    require(['systemctl', 'is-active', pending['unit'] + '.timer'])
    require(['systemctl', 'stop', pending['unit'] + '.timer'])
    # flock excludes a recovery already in progress. If it was queued while we
    # held the lock it will find no pending token, and cannot restore later.
    (STATE / 'pending.json').unlink()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['inspect', 'plan', 'sources', 'arm', 'apply', 'recover', 'resume',
                                         'pause', 'retry', 'cancel', 'backup', 'compare'])
    parser.add_argument('--token', default='')
    args = parser.parse_args()
    if args.action == 'inspect':
        result = inspect(json.load(sys.stdin).get('services', []))
    elif args.action == 'plan':
        result = plan()
    elif args.action == 'sources':
        result = dict(source=files())
    elif args.action in ('backup', 'compare'):
        selected = json.load(sys.stdin)['selected']
        result = load_backup(selected) if args.action == 'backup' else compare(selected)
    else:
        if not re.fullmatch('[a-f0-9]{32}', args.token):
            raise ValueError('Invalid transaction token')
        if not STATE.exists():
            STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Existing lock needs only read access, so a read-only state filesystem
        # does not prevent entering the emergency restoration path.
        lock_path = STATE / 'lock'
        with lock_path.open('rb' if lock_path.exists() else 'xb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.action == 'arm':
                result = arm(args.token, **json.load(sys.stdin))
            elif args.action == 'apply':
                apply(args.token)
                result = dict(completed=True)
            elif args.action == 'recover':
                recover(args.token)
                result = dict(recovered=True)
            elif args.action == 'resume':
                result = resume(args.token)
            elif args.action == 'pause':
                result = pause(args.token)
            elif args.action == 'retry':
                result = retry(args.token)
            else:
                cancel(args.token)
                result = dict(cancelled=True)
    print(json.dumps(result))


if __name__ == '__main__':
    try:
        main()
    except RecoveryHalted as error:
        print(str(error), file=sys.stderr, flush=True)
        sys.exit(RECOVERY_HALTED_EXIT)
    except RecoveryDeferred as error:
        print(str(error), file=sys.stderr, flush=True)
        sys.exit(1)
