"""Grafana provisioning journal checks and bounded, content-free diagnostics."""

from collections import Counter
import re
import shlex


# Logger names are code identifiers; reject paths, free text and oversized values.
LOGGER_NAME = re.compile(r'[A-Za-z][A-Za-z0-9._-]{0,63}')
KNOWN_LEVELS = frozenset({'debug', 'info', 'warn', 'error', 'fatal', 'critical'})


def _fields(line):
    """Read logfmt fields in either cat or journal's default output format."""
    try:
        tokens = shlex.split(line)
    except ValueError:
        # Malformed logfmt must not gain a low-severity exemption.
        return [], []
    # Grafana always writes msg=. Without it, a level= is text inside an
    # unstructured failure, not the severity of the line.
    if not any(token.startswith('msg=') for token in tokens):
        return [], []
    loggers, levels = [], []
    for token in tokens:
        key, separator, value = token.partition('=')
        if separator and key == 'logger':
            loggers.append(value)
        elif separator and key == 'level':
            levels.append(value.lower())
    return loggers, levels


def grafana_provisioning_summary(lines):
    """Keep the broad provision + error/fatal check, with two exemptions.

    Only debug/info-only lines and retrying warnings are exempt. In particular,
    warn failures, unstructured failures and mixed info/error lines still fail.
    Return only counts, validated logger names and allowlisted level labels;
    never return source lines.
    """
    groups = Counter()
    for line in lines:
        lowered = line.lower()
        if 'provision' not in lowered or not any(word in lowered for word in ('error', 'fatal')):
            continue
        loggers, levels = _fields(line)
        severities = set(levels)
        if severities and severities <= {'debug', 'info'}:
            continue
        if 'warn' in severities and severities <= {'debug', 'info', 'warn'} and '; retrying' in lowered:
            continue
        logger_labels = tuple(sorted({value if LOGGER_NAME.fullmatch(value) else '<other>' for value in loggers})) or ('<missing>',)
        level_labels = tuple(sorted({value if value in KNOWN_LEVELS else '<other>' for value in levels})) or ('<missing>',)
        groups[logger_labels, level_labels] += 1
    return {
        'count': sum(groups.values()),
        'groups': [{'count': count, 'logger': list(logger), 'level': list(level)}
                   for (logger, level), count in sorted(groups.items())],
    }


class FilterModule:
    """Ansible filter entry point."""

    def filters(self):
        return {'grafana_provisioning_summary': grafana_provisioning_summary}
