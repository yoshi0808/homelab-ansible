"""Fail-closed pure evidence parsing and comparisons."""
import ipaddress
import json
import math
import re

from ansible.errors import AnsibleFilterError


def valid_uuid(value):
    return isinstance(value, str) and bool(re.fullmatch(
        r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value))


def settled_ok(raw):
    return (isinstance(raw, dict) and type(raw.get('rc')) is int
            and isinstance(raw.get('stdout'), str) and isinstance(raw.get('stderr'), str)
            and not raw['stderr'].strip()
            and ((raw.get('rc') == 0 and raw.get('stdout', '').strip() == 'running')
                 or (raw.get('rc') == 1 and raw.get('stdout', '').strip() == 'degraded')))


def output(raw, allow_empty=False):
    if (not isinstance(raw, dict) or type(raw.get('rc')) is not int or raw['rc'] != 0
            or not isinstance(raw.get('stdout'), str)
            or not isinstance(raw.get('stderr'), str) or raw['stderr'].strip()
            or (not allow_empty and not raw['stdout'].strip())):
        raise ValueError('command failed, empty output or stderr')
    return raw['stdout']


def listing_ok(raw):
    try:
        text = output(raw)
        return (bool(re.search(r'(?m)^\s*Version:\s*dracut-\S+', text))
                and 'dracut modules:' in text
                and not re.search(r'systemd-networkd|zzzz-dracut-default', text)
                and bool(re.search(
                    r'(?m)^-[-rwxstST]{9}\s+.*\s(?:\./)?etc/sysctl.d/99-ubuntu-ipv6-disable\.conf\s*$', text)))
    except (ValueError, TypeError, KeyError):
        return False


def qnetd_ok(raw):
    try:
        text = output(raw)
        if len(re.findall(r'(?m)^Cluster\s+"', text)) != 1:
            return False
        chunks = re.split(r'(?m)^\s*Node ID\s*(?::\s*(\d+)|(\d+):)\s*$', text)
        nodes = []
        for index in range(1, len(chunks), 3):
            block = chunks[index + 2]
            fields = [re.findall(pattern, block, re.M) for pattern in (
                r'^\s*Client address:\s*(\S+)\s*$',
                r'^\s*Ring ID:\s*(\d+\.[0-9a-fA-F]+)\s*$',
                r'^\s*Membership node list:\s*(\d+(?:\s*,\s*\d+)*)\s*$')]
            if any(len(field) != 1 for field in fields):
                return False
            nodes.append((chunks[index] or chunks[index + 1], fields[0][0], fields[1][0],
                          re.findall(r'\d+', fields[2][0])))
        ids = {node[0] for node in nodes}
        return (len(nodes) == 2 and len(ids) == 2 and len({n[1] for n in nodes}) == 2
                and len({n[2] for n in nodes}) == 1
                and all(len(n[3]) == 2 and set(n[3]) == ids for n in nodes))
    except (ValueError, TypeError, KeyError):
        return False


def observation(raw):
    try:
        failed_text = output(raw['failed'], allow_empty=True)
        failed = []
        for line in failed_text.splitlines():
            parts = line.split()
            if len(parts) < 4 or parts[2] != 'failed' or '.' not in parts[0]:
                raise ValueError('unrecognized failed unit row')
            failed.append(parts[0])
        boot_raw = raw['boot']
        if boot_raw['error']:
            raise ValueError('boot time read failed')
        boot = re.findall(r'(?m)^btime (\d+)$', boot_raw['value'])
        if len(boot) != 1 or int(boot[0]) <= 0:
            raise ValueError('boot time missing or ambiguous')
        boot_id = raw['boot_id']['value'].strip()
        if raw['boot_id']['error'] or not valid_uuid(boot_id):
            raise ValueError('boot ID missing or invalid')
        kernel = output(raw['kernel']).strip()
        if not re.fullmatch(r'[A-Za-z0-9_.+\-]+', kernel):
            raise ValueError('invalid running kernel')
        addresses = json.loads(output(raw['addresses']))
        if (not isinstance(addresses, list) or not addresses
                or any(not isinstance(a, dict) or not a.get('ifname')
                       or not isinstance(a.get('addr_info'), list) for a in addresses)):
            raise ValueError('incomplete address inventory')
        sysctls = raw['sysctls']
        if not {'all', 'default', 'lo'} <= set(sysctls) or len(sysctls) < 4:
            raise ValueError('incomplete IPv6 sysctls')
        parsed = {}
        for name, value in sysctls.items():
            if value['error'] or value['value'].strip() not in ('0', '1'):
                raise ValueError('unreadable IPv6 sysctl')
            parsed[name] = int(value['value'].strip())
        if not {a['ifname'] for a in addresses} <= set(parsed):
            raise ValueError('address interface has no sysctl evidence')
        qnetd = raw['qnetd']
        if qnetd is not None and not qnetd_ok(qnetd):
            raise ValueError('qnetd must have two connected members with the same ring')
        return dict(failed=sorted(set(failed)), boot=int(boot[0]), boot_id=boot_id, kernel=kernel,
                    sysctls=parsed, addresses=addresses, qnetd=qnetd)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise AnsibleFilterError('Incomplete initramfs evidence: ' + str(error)) from error


def post_ok(before, after, node):
    try:
        # Validate the persisted shape as strictly as the live shape. No
        # default empty list can turn a missing baseline into a successful diff.
        for state in (before, after):
            if (type(state['boot']) is not int or state['boot'] <= 0
                    or not valid_uuid(state['boot_id'])
                    or not isinstance(state['failed'], list)
                    or any(not isinstance(unit, str) or '.' not in unit for unit in state['failed'])
                    or not isinstance(state['kernel'], str)
                    or not re.fullmatch(r'[A-Za-z0-9_.+\-]+', state['kernel'])
                    or not {'all', 'default', 'lo'} <= set(state['sysctls'])
                    or len(state['sysctls']) < 4
                    or any(type(v) is not int or v not in (0, 1) for v in state['sysctls'].values())
                    or not isinstance(state['addresses'], list) or not state['addresses']):
                return False
            for interface in state['addresses']:
                if (not isinstance(interface['ifname'], str) or not interface['ifname']
                        or not isinstance(interface['addr_info'], list)):
                    return False
                for address in interface['addr_info']:
                    if address['family'] != 'inet6':
                        return False
                    ipaddress.ip_address(address['local'])
        if (after['boot_id'] == before['boot_id'] or after['boot'] <= before['boot']
                or set(after['failed']) - set(before['failed'])):
            return False
        if any(value != 1 for name, value in after['sysctls'].items() if name != 'lo'):
            return False
        seen_loopback = False
        interfaces = set()
        for interface in after['addresses']:
            name = interface['ifname']
            interfaces.add(name)
            for address in interface['addr_info']:
                if (address['family'] != 'inet6' or name != 'lo'
                        or ipaddress.ip_address(address['local']) != ipaddress.ip_address('::1')):
                    return False
                seen_loopback = True
        if not seen_loopback or not interfaces <= set(after['sysctls']):
            return False
        if node == 'quory' and not (qnetd_ok(before['qnetd']) and qnetd_ok(after['qnetd'])):
            return False
        return True
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def record_ok(record, after, node, attempt):
    try:
        # The independently retained attempt marker changes before rebuilding.
        # A previous reservation cannot authorize post for the current attempt.
        stamp = record['reservation']
        return (type(record['schema']) is int and record['schema'] == 2
                and record['node'] == attempt['node'] == node == 'quory'
                and type(attempt['schema']) is int and attempt['schema'] == 1
                and valid_uuid(attempt['run_id']) and record['run_id'] == attempt['run_id']
                and record['status'] == 'reserved'
                and stamp['boot_id'] == record['before']['boot_id']
                and type(stamp['epoch']) in (int, float) and math.isfinite(stamp['epoch'])
                and record['before']['boot'] < stamp['epoch'] < after['boot']
                and post_ok(record['before'], after, node))
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


class FilterModule:
    def filters(self):
        return dict(initramfs_listing_ok=listing_ok, initramfs_qnetd_ok=qnetd_ok,
                    initramfs_observation=observation, initramfs_post_ok=post_ok,
                    initramfs_record_ok=record_ok, initramfs_settled_ok=settled_ok)
