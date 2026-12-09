#!/usr/bin/python3
"""Controller-side IPv4 observations. No SSH multiplexing or shell expansion."""
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid


def observe(data):
    addresses = sorted({item[4][0] for item in socket.getaddrinfo(
        data['host'], None, socket.AF_INET, socket.SOCK_STREAM)})
    if len(addresses) != 1:
        raise ValueError('Require an unambiguous single management IPv4 address')
    address = addresses[0]
    options = []
    for key in ('ssh_args', 'common_args', 'extra_args'):
        options.extend(shlex.split(data.get(key) or ''))
    # Put mandatory options first: OpenSSH uses the first value of each option.
    argv = ['ssh', '-4', '-o', 'AddressFamily=inet', '-o', 'BatchMode=yes',
            '-o', 'ControlMaster=no', '-o', 'ControlPath=none', '-o', 'ControlPersist=no',
            '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'Hostname=' + address,
            '-p', str(data['port']), '-l', data['user']]
    if data.get('key'):
        argv += ['-i', os.path.expanduser(data['key'])]
    # Use inventory hostname for known_hosts lookup, IPv4 for the actual socket.
    argv += ['-o', 'HostKeyAlias=' + data['host']] + options + [address]
    marker = data.get('marker')
    if data.get('recover_token'):
        token = data['recover_token']
        if not re.fullmatch('[a-f0-9]{32}', token):
            raise ValueError('Invalid recovery token')
        request = subprocess.run(argv + ['sudo -n -- /usr/bin/python3 '
                                        '/var/lib/ubuntu-ipv6-disable/state.py resume --token ' + token],
                                 capture_output=True, text=True, timeout=15)
        if request.returncode:
            print(json.dumps(dict(recovery_requested=False, ssh=dict(rc=request.returncode,
                                                                    stderr=request.stderr))))
            return
        marker = '/var/lib/ubuntu-ipv6-disable/recovered-' + token
    command = '/bin/true' if not marker else 'sudo -n -- /usr/bin/test -f ' + shlex.quote(marker)
    deadline = time.monotonic() + data.get('wait', 10)
    while True:
        ssh = subprocess.run(argv + [command], capture_output=True, text=True, timeout=15)
        if ssh.returncode == 0 or time.monotonic() >= deadline:
            break
        time.sleep(2)
    result = dict(address=address, ssh=dict(rc=ssh.returncode, stderr=ssh.stderr), http=[])
    # Do not follow redirects to a DNS name or IPv6: record the actual IPv4 response.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    for endpoint in data.get('http', []):
        url = 'http://' + address + ':' + endpoint
        try:
            with opener.open(url, timeout=8) as response:
                status = response.status
        except urllib.error.HTTPError as error:
            status = error.code
        except (OSError, urllib.error.URLError) as error:
            result['http'].append(dict(endpoint=endpoint, status=0, error=str(error)))
            continue
        result['http'].append(dict(endpoint=endpoint, status=status))
    if data.get('syslog'):
        token = 'ubuntu-ipv6-disable-' + uuid.uuid4().hex
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(('<14>1 - ipv6-guard ipv6-probe - - - ' + token).encode(), (address, 514))
        # Query all streams: deployments may give syslog streams different jobs.
        query = '{job=~".+"} |= "' + token + '"'
        url = 'http://' + address + ':3100/loki/api/v1/query_range?' + urllib.parse.urlencode(
            dict(query=query, start=str(time.time_ns() - 60_000_000_000), limit='20'))
        matches = []
        for _ in range(15):
            with opener.open(url, timeout=5) as response:
                payload = json.load(response)
            matches = [line for stream in payload['data']['result'] for _, line in stream['values'] if token in line]
            if matches:
                break
            time.sleep(2)
        result['syslog'] = dict(token=token, matched_lines=len(matches))
    print(json.dumps(result))


if __name__ == '__main__':
    observe(json.load(sys.stdin))
