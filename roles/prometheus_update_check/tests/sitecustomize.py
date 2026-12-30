"""Deny all network operations in the fixture's Python subprocesses."""
import ipaddress
import socket


def deny_network(*args, **kwargs):
    raise RuntimeError('network operations are forbidden in the Prometheus fixture')


original_getaddrinfo = socket.getaddrinfo


def numeric_address(host, port, family=0, type=0, proto=0, flags=0):
    # Ansible probes numeric address handling during import. AI_NUMERICHOST
    # permits that local calculation while preventing DNS queries.
    ipaddress.ip_address(host)
    return original_getaddrinfo(host, port, family, type, proto, flags | socket.AI_NUMERICHOST)


socket.getaddrinfo = numeric_address
socket.create_connection = deny_network
socket.socket.connect = deny_network
socket.socket.connect_ex = deny_network
socket.socket.bind = deny_network
