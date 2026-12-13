"""Read-only sensor; emit raw evidence, never make acceptance decisions."""
import json
from pathlib import Path
import subprocess
import sys


def command(argv):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=30,
                                env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'})
        return dict(rc=result.returncode, stdout=result.stdout, stderr=result.stderr)
    except (OSError, subprocess.SubprocessError) as error:
        return dict(rc=-1, stdout='', stderr=str(error))


def read(path):
    try:
        return dict(value=Path(path).read_text(), error='')
    except OSError as error:
        return dict(value=None, error=str(error))


request = json.load(sys.stdin)
print(json.dumps(dict(
    failed=command(['systemctl', '--failed', '--plain', '--no-legend', '--no-pager', 'list-units']),
    addresses=command(['ip', '-j', '-6', 'addr', 'show']),
    sysctls={p.parent.name: read(p) for p in Path('/proc/sys/net/ipv6/conf').glob('*/disable_ipv6')},
    boot=read('/proc/stat'), boot_id=read('/proc/sys/kernel/random/boot_id'),
    kernel=command(['uname', '-r']),
    qnetd=command(['corosync-qnetd-tool', '-l', '-v']) if request['quory'] else None)))
