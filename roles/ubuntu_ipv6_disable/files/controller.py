#!/usr/bin/python3
"""IPv4 observations on the controller or via the existing Ansible connection."""
import http.client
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


def http_opener():
    # Never follow redirects to DNS/IPv6 or use environment proxies.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def observe_http(address, endpoints, location):
    result = []
    opener = http_opener()
    for endpoint in endpoints:
        entry = dict(endpoint=endpoint, location=location, status=0)
        try:
            with opener.open('http://' + address + ':' + endpoint, timeout=8) as response:
                entry['status'] = response.status
        except urllib.error.HTTPError as error:
            entry['status'] = error.code
        except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException) as error:
            entry['error'] = type(error).__name__ + ': ' + str(error)
        result.append(entry)
    return result


def match_syslog(address, evidence, location):
    result = dict(evidence, query_location=location, matched_lines=0)
    if not evidence.get('sent'):
        result['error'] = evidence.get('error', 'Syslog test line was not sent')
        return result
    token = evidence['token']
    query = '{job=~".+"} |= "' + token + '"'
    url = 'http://' + address + ':3100/loki/api/v1/query_range?' + urllib.parse.urlencode(
        dict(query=query, start=str(time.time_ns() - 60_000_000_000), limit='20'))
    opener = http_opener()
    for attempt in range(15):
        try:
            with opener.open(url, timeout=5) as response:
                payload = json.load(response)
            matches = [line for stream in payload['data']['result']
                       for _, line in stream['values'] if token in line]
            result['matched_lines'] = len(matches)
            if matches:
                break
        except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError, http.client.HTTPException) as error:
            # A failed query is evidence, even if an earlier HTTP probe worked.
            result['error'] = type(error).__name__ + ': ' + str(error)
            break
        if attempt < 14:
            time.sleep(2)
    return result


def observe_target(data):
    address = data['address']
    # The address was resolved by the controller, just like fresh SSH. Require
    # an IPv4 literal; target-side DNS and loopback are not fallback routes.
    socket.inet_pton(socket.AF_INET, address)
    result = dict(address=address, http=observe_http(address, data['http'], 'target'))
    if data.get('syslog') is not None:
        result['syslog'] = match_syslog(address, data['syslog'], 'target')
    return result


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
        try:
            ssh = subprocess.run(argv + [command], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as error:
            # Recovery/preflight callers have no HTTP request list. Keep
            # their existing exception and retry behavior unchanged.
            if 'http' not in data:
                raise
            ssh = subprocess.CompletedProcess(argv, 1, stderr=str(error))
        if ssh.returncode == 0 or time.monotonic() >= deadline:
            break
        time.sleep(2)
    result = dict(address=address, ssh=dict(rc=ssh.returncode, stderr=ssh.stderr), http=[])
    result['http'] = observe_http(address, data.get('http', []), 'controller')
    if data.get('syslog'):
        evidence = dict(token='ubuntu-ipv6-disable-' + uuid.uuid4().hex,
                        send_location='controller', sent=False, matched_lines=0)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.sendto(('<14>1 - ipv6-guard ipv6-probe - - - ' + evidence['token']).encode(), (address, 514))
            evidence['sent'] = True
        except OSError as error:
            evidence['error'] = str(error)
        result['syslog'] = (match_syslog(address, evidence, 'controller')
                            if data.get('loki_location', 'controller') == 'controller' else evidence)
    print(json.dumps(result))


if __name__ == '__main__':
    request = json.load(sys.stdin)
    if request.get('action') == 'target':
        print(json.dumps(observe_target(request)))
    else:
        observe(request)
