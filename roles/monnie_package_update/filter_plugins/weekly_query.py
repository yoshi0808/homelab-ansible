"""Validate the existing query's pipe rows; unknown data is a closed gate."""
from datetime import datetime
import time
import re


def parse_start(value):
    """Normalize RFC3339 nanoseconds/Z for Python 3.8's ISO parser."""
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})', value)
    if not match:
        raise ValueError('invalid task timestamp')
    seconds, fraction, offset = match.groups()
    fraction = (fraction or '').ljust(6, '0')[:6]
    return datetime.fromisoformat(seconds + '.' + fraction + ('+00:00' if offset == 'Z' else offset))


def gate(results):
    try:
        for result in results:
            if result.get('rc') != 0 or len(result['stdout_lines']) >= 200:
                return False
            operation = result['item']
            for line in result['stdout_lines']:
                row = line.split('|')
                if len(row) != 5 or not row[0].isdigit() or not all(row[1:4]):
                    return False
                _, _, playbook, status, start = row
                if operation == 'running':
                    if playbook in ['playbooks/proxmox_patch_weekly_full.yml', 'playbooks/ubuntu_vm_full_upgrade.yml']:
                        return False
                else:
                    if status not in ['error', 'stopped']:
                        return False
                    if playbook == 'playbooks/proxmox_patch_weekly_full.yml':
                        stamp = parse_start(start)
                        if time.time() - stamp.timestamp() <= 86400:
                            return False
        return len(results) == 2
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


class FilterModule:
    def filters(self):
        return {'monnie_package_update_weekly_gate': gate}
