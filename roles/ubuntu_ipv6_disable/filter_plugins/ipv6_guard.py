"""Pure parsers and evidence comparisons used by the Ansible role."""
import ipaddress
import json
import re

from ansible.errors import AnsibleFilterError
from ansible import constants
from ansible.plugins.loader import connection_loader


def ssh_option(name):
    # local execution (ansy) has not loaded the ssh plugin. Load its option
    # definitions before asking the config manager; no connection is opened.
    if name not in ('ssh_args', 'ssh_common_args', 'ssh_extra_args'):
        raise AnsibleFilterError('Unknown SSH option')
    connection_loader.get('ssh', class_only=True)
    return constants.config.get_config_value(name, plugin_type='connection', plugin_name='ssh')


def sockets(raw):
    if raw['rc'] != 0:
        raise AnsibleFilterError('ss collection failed: ' + raw['stderr'])
    result = []
    for line in raw['stdout'].splitlines():
        parts = line.split()
        if len(parts) < 6 or parts[0] not in ('tcp', 'udp'):
            raise AnsibleFilterError('Unrecognized ss record: ' + line)
        address, port = parts[4].rsplit(':', 1)
        address = address.strip('[]').split('%')[0]
        result.append(dict(protocol=parts[0], address=address, port=int(port),
                           owners=re.findall(r'"([^"]+)",pid=(\d+)', line),
                           v6only=re.findall(r'\bv6only:([01])\b', line), raw=line))
    return result


def is_external(address):
    return address == '*' or not ipaddress.ip_address(address).is_loopback


def validate_outbound_udp(rules):
    """Reject incomplete exclusions rather than silently broadening a match."""
    if not isinstance(rules, list):
        raise AnsibleFilterError('Outbound UDP exclusions must be a list')
    for rule in rules:
        if (not isinstance(rule, dict) or set(rule) != {'process', 'port_range', 'reason'}
                or not isinstance(rule['process'], str) or not rule['process'].strip()
                or not isinstance(rule['reason'], str) or not rule['reason'].strip()
                or not isinstance(rule['port_range'], list) or len(rule['port_range']) != 2
                or any(not isinstance(port, int) or isinstance(port, bool) for port in rule['port_range'])
                or not 1024 <= rule['port_range'][0] < rule['port_range'][1] <= 65535):
            raise AnsibleFilterError('Outbound UDP exclusion requires process, nonprivileged port_range, and reason')


def outbound_udp_match(entry, rule, address):
    owners = set(map(tuple, entry['owners']))
    return (entry['protocol'] == 'udp' and entry['raw'].split()[1] == 'UNCONN'
            and entry['address'] in address and len(owners) == 1
            and next(iter(owners))[0] == rule['process']
            and rule['port_range'][0] <= entry['port'] <= rule['port_range'][1])


def ipv4_evidence(observation, outbound_udp=None):
    rules = [] if outbound_udp is None else outbound_udp
    validate_outbound_udp(rules)
    ipv4 = sockets(observation['sockets4'])
    result = []
    for entry in sockets(observation['sockets6']):
        if not is_external(entry['address']):
            continue
        peers = [peer for peer in ipv4 if peer['protocol'] == entry['protocol']
                 and peer['port'] == entry['port'] and is_external(peer['address'])
                 and set(map(tuple, peer['owners'])) & set(map(tuple, entry['owners']))]
        dual = entry['address'] in ('::', '*') and entry['v6only'] == ['0']
        evidence = dict(**entry, ipv4_provided=bool(entry['owners']) and (dual or bool(peers)),
                        ipv4_peers=peers)
        for rule in rules:
            if not outbound_udp_match(entry, rule, ('::', '*')):
                continue
            sender_peers = [peer for peer in ipv4 if outbound_udp_match(peer, rule, ('0.0.0.0',))
                            and set(map(tuple, peer['owners'])) == set(map(tuple, entry['owners']))]
            if sender_peers:
                evidence.update(excluded=True, exclusion_reason=rule['reason'],
                                exclusion_rule=rule, ipv4_sender_peers=sender_peers)
                break
        result.append(evidence)
    return result


def qnetd_evidence(observation):
    raw = observation['qnetd']
    if raw is None:
        return dict(required=False, ok=True)
    text = raw['stdout']
    nodes = []
    # Both released output layouts exist. Require a single unambiguous cluster.
    chunks = re.split(r'(?m)^\s*Node ID\s*(?::\s*(\d+)|(\d+):)\s*$', text)
    for index in range(1, len(chunks), 3):
        node_id = chunks[index] or chunks[index + 1]
        block = chunks[index + 2]
        address = re.findall(r'(?m)^\s*Client address:\s*(\S+)\s*$', block)
        ring = re.findall(r'(?m)^\s*Ring ID:\s*(\S+)\s*$', block)
        membership = re.findall(r'(?m)^\s*Membership node list:\s*([\d, ]+)\s*$', block)
        if len(address) != 1 or len(ring) != 1 or len(membership) != 1:
            return dict(required=True, ok=False, reason='missing or duplicate qnetd fields', raw=text)
        try:
            ip = ipaddress.ip_address(address[0].strip('[]').rsplit(':', 1)[0].strip('[]'))
            ip = str(ip.ipv4_mapped or ip) if isinstance(ip, ipaddress.IPv6Address) else str(ip)
        except ValueError:
            return dict(required=True, ok=False, reason='unknown client address format', raw=text)
        names = [name for name, addresses in observation['pve_addresses'].items() if ip in addresses]
        nodes.append(dict(id=node_id, names=names, ring=ring[0],
                          membership=membership[0].replace(' ', '').split(',')))
    ids = {n['id'] for n in nodes}
    ok = (raw['rc'] == 0 and len(re.findall(r'(?m)^Cluster\s+"', text)) == 1
          and len(nodes) == 2 and len(ids) == 2
          and sorted(n['names'] for n in nodes) == [['pve1'], ['pve2']]
          and len({n['ring'] for n in nodes}) == 1
          and all(re.fullmatch(r'\d+\.[0-9a-fA-F]+', n['ring']) for n in nodes)
          and all(ids <= set(n['membership']) for n in nodes))
    return dict(required=True, ok=ok, nodes=nodes, raw=text)


def checks(observation, expected_services, expected_ports, disabled=True, outbound_udp=None):
    evidence = ipv4_evidence(observation, outbound_udp)
    ipv4_sockets = sockets(observation['sockets4']) + [s for s in evidence if s['ipv4_provided']]
    provided = {f"{s['protocol']}:{s['port']}" for s in ipv4_sockets if is_external(s['address'])}
    if observation['addresses']['rc'] != 0:
        raise AnsibleFilterError('ip -6 addr failed')
    addresses = json.loads(observation['addresses']['stdout'])
    unexpected = [dict(interface=interface['ifname'], address=address['local'])
                  for interface in addresses for address in interface['addr_info']
                  if address['family'] == 'inet6'
                  and not (interface['ifname'] == 'lo' and address['local'] == '::1')]
    values = observation['sysctls']
    result = dict(
        failed_units=(observation['failed_units']['rc'] == 0
                      and not observation['failed_units']['stdout'].strip()),
        services=all(observation['services'][s]['rc'] == 0
                     and observation['services'][s]['stdout'].strip() == 'active' for s in expected_services),
        ports=set(expected_ports) <= provided,
        ipv4_services=all(s['ipv4_provided'] for s in evidence if not s.get('excluded', False)),
        qnetd=qnetd_evidence(observation)['ok'])
    if disabled:
        result.update(ipv6_addresses=not unexpected,
                      sysctls=bool(values) and {'all', 'default', 'lo'} <= set(values)
                      and all(v == (0 if k == 'lo' else 1) for k, v in values.items()))
    return dict(items=result, ok=all(result.values()), unexpected_ipv6=unexpected,
                ipv4_services=evidence, qnetd=qnetd_evidence(observation))


def network_plan(endpoints, locations, loki_location):
    result = dict(controller=[], target=[], loki_location=loki_location)
    if loki_location not in ('controller', 'target'):
        raise AnsibleFilterError('Unknown Loki observation location')
    for endpoint in endpoints:
        location = locations.get(endpoint, 'controller')
        if location not in ('controller', 'target'):
            raise AnsibleFilterError('Unknown HTTP observation location: ' + endpoint)
        result[location].append(endpoint)
    return result


def network_result(raw, endpoints, location, syslog=None):
    """Keep partial results; represent unavailable/missing observations as failure."""
    error = raw.get('stderr') or raw.get('msg') or 'Collector returned incomplete evidence'
    if raw.get('rc', 0) != 0:
        error = 'rc=' + str(raw['rc']) + ': ' + error
    try:
        result = json.loads(raw.get('stdout', ''))
        if not isinstance(result, dict):
            raise ValueError('Collector result is not an object')
    except (ValueError, TypeError):
        result = {}
    entries = result.get('http', [])
    result['http'] = [next((dict(entry, location=location) for entry in entries
                                if entry.get('endpoint') == endpoint),
                               dict(endpoint=endpoint, location=location, status=0, error=error))
                      for endpoint in endpoints]
    result.setdefault('ssh', dict(rc=1, stderr=error))
    if syslog is not None and 'syslog' not in result:
        result['syslog'] = dict(syslog, matched_lines=0, error=error, query_location=location)
    return result


class FilterModule:
    def filters(self):
        return dict(ubuntu_ipv6_ipv4_evidence=ipv4_evidence,
                    ubuntu_ipv6_qnetd=qnetd_evidence, ubuntu_ipv6_checks=checks,
                    ubuntu_ipv6_ssh_option=ssh_option,
                    ubuntu_ipv6_network_plan=network_plan,
                    ubuntu_ipv6_network_result=network_result)
