"""Synthetic inputs; defaults are loaded from the role's source of truth."""
from pathlib import Path
import importlib.util
import yaml

ROOT = Path(__file__).resolve().parents[3]
DEFAULTS = yaml.safe_load((ROOT / 'roles/syslog_weekly_digest/defaults/main.yml').read_text())
BUDGET = DEFAULTS['syslog_weekly_digest_error_char_budget']
RETENTION = DEFAULTS['syslog_weekly_digest_retention_days']
_SPEC = importlib.util.spec_from_file_location(
    '_digest_collector', ROOT / 'roles/syslog_weekly_digest/files/syslog-weekly-digest-collect.py')
_COLLECTOR = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_COLLECTOR)
MAX_LINE_LENGTH = _COLLECTOR.MAX_LINE_LENGTH
ERROR_QUERY_LIMIT = _COLLECTOR.ERROR_QUERY_LIMIT


def entry(line, host='quory', job='ubuntu-nodes', ts='2026-12-01T21:07:04+09:00'):
    return dict(ts=ts, job=job, host=host, line=line)


def data(entries=None):
    entries = entries or []
    return {
        'max_line_length': MAX_LINE_LENGTH,
        'window': dict(since='2026-11-30T09:00:11+09:00', until='2026-12-07T09:00:11+09:00', days=7),
        'ok': True,
        'series': dict(ok=True, error=None, rows=[], total_count=0, truncated=False, limit=500),
        'error_total': dict(ok=True, error=None, count=len(entries)),
        'error_entries': dict(ok=True, error=None, entries=entries, hit_query_limit=False, query_limit=ERROR_QUERY_LIMIT),
    }


def cef(number):
    return (f'2026-12-{number % 6 + 1:02}T14:20:30+09:00 Cloud Key Gen2 Plus SSD '
            f'CEF:0|Ubiquiti|UniFi Protect|7.3.74|2161|smartAudioDetect|7|'
            f'UNIFIcategory=detection eventId={number:024x} eventType=smartAudioDetect '
            f'category=detection severity=7 timestamp={1796102394594 + number} msg="G5 P...')


def sample89():
    entries = [entry(cef(i), 'uckg2', 'unifi') for i in range(38)]
    entries += [entry(f'canonical-livepatch.canonical-livepatchd[{1074+i}] daemon shutting down', 'ansy') for i in range(16)]
    entries += [entry(f"pvescheduler[{3714602+i}] VM 2000 qga command failed - VM 2000 qga command 'guest-ping' failed - got timeout", 'pve2', 'pve-nodes') for i in range(11)]
    entries += [entry(f'sshd-session[{171304+i}] error: bind [[ip-redacted]]:{61655+i}: Address already in use') for i in range(8)]
    types = [
        'systemd[1] Failed to start worktree-sync.service - Sync quory working tree with origin/main (git pull --ff-only).',
        'sshd-session[171304] error: channel_setup_fwd_listener_tcpip: cannot listen to port: 61655',
        'daemon shutting down', 'kernel: device unavailable', 'agent: connection refused',
        'service: timeout waiting for worker', 'storage: volume unavailable',
        'worker: request rejected', 'backup: job failed', 'sync: peer unavailable',
    ]
    for line, count in zip(types, [3, 3, 2, 2, 1, 1, 1, 1, 1, 1]):
        entries += [entry(line) for _ in range(count)]
    result = data(entries)
    result['series']['rows'] = [
        dict(job='pve-nodes', host='pve2', level='info', count=114355),
        dict(job='pve-nodes', host='pve2', level='warning', count=4),
        dict(job='pve-nodes', host='pve2', level='error', count=11),
        dict(job='network-devices', host='u7-1f', level='(no level label)', count=28340),
        dict(job='unifi', host='uckg2', level='error', count=38),
        dict(job='ubuntu-nodes', host='ansy', level='error', count=16),
        dict(job='ubuntu-nodes', host='quory', level='error', count=24),
    ]
    result['series']['total_count'] = len(result['series']['rows'])
    return result


def first_run_sample():
    """Dummy URL, journal and colonless kernel messages for requirement _010."""
    livepatch = 'snap.canonical-livepatch.canonical-livepatchd.service'
    entries = [entry(f'canonical-livepatch.canonical-livepatchd[{pid}] failed to refresh {url}', 'ansy')
               for pid, url in ((1074, 'https://updates.example.invalid/a?attempt=123456'),
                                (2156, 'http://mirror.example.invalid/b?attempt=234567'))]
    entries += [dict(entry('daemon shutting down', 'monnie'), unit=livepatch, journal=True),
                dict(entry('shpchp: controller unavailable', 'monnie'), unit='', journal=True),
                dict(entry('kernel shpchp controller unavailable', 'ansy'), unit='', journal=False)]
    value = data(entries)
    value['window'].update(since='2026-12-07T09:00:00+09:00', until='2026-12-14T09:00:00+09:00')
    value['series']['rows'] = [dict(job='ubuntu-nodes', host=host, level='error', count=count)
                               for host, count in (('ansy', 3), ('monnie', 2))]
    value['series']['total_count'] = len(value['series']['rows'])
    return value
