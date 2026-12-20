"""Validate actual Loki stream rows, never metadata or a serialized response."""


def alloy_loki_has_marker(payload, marker):
    """Treat missing or malformed responses as no arrival yet."""
    if not isinstance(payload, dict) or payload.get('status') != 'success':
        return False
    data = payload.get('data')
    if not isinstance(data, dict) or data.get('resultType') != 'streams':
        return False
    results = data.get('result')
    if not isinstance(results, list) or not isinstance(marker, str) or not marker:
        return False
    for result in results:
        if not isinstance(result, dict):
            continue
        labels = result.get('stream')
        if not isinstance(labels, dict) or labels.get('job') != 'ubuntu-nodes' or labels.get('host') != 'monnie':
            continue
        rows = result.get('values')
        if not isinstance(rows, list):
            continue
        for row in rows:
            if (isinstance(row, list) and len(row) == 2
                    and isinstance(row[0], str) and row[0].isdigit()
                    and isinstance(row[1], str) and row[1].strip() == marker):
                return True
    return False


class FilterModule:
    """Ansible filters for deployment verification."""

    def filters(self):
        return {'alloy_loki_has_marker': alloy_loki_has_marker}
