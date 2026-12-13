"""Translate raw observations into explicit reasons to refuse placement."""
import re
import shlex


NETWORK_MODULES = frozenset({
    'network', 'network-manager', 'network-legacy', 'systemd-networkd',
    'net-lib', 'nfs', 'iscsi', 'nbd', 'fcoe', 'crypt-ssh',
})


def _modules(text):
    """Parse literal shell assignments without sourcing host configuration.

    Dynamic shell constructs cannot be resolved safely: refuse rather than
    assume a module list. Literal assignments, +=, comments, semicolons and
    backslash-newline continuations cover ordinary dracut drop-ins.
    """
    lexer = shlex.shlex(text.replace('\\\n', ''), posix=True, punctuation_chars=';\n')
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    modules = []
    for token in lexer:
        if not token.strip(';\n'):
            continue
        match = re.fullmatch(r'([A-Za-z_][A-Za-z0-9_]*)(?:\+)?=(.*)', token, re.S)
        if not match or any(char in token for char in '$`()<>|&'):
            raise ValueError('configuration is not a sequence of literal assignments')
        if match[1] in ('add_dracutmodules', 'force_add_dracutmodules'):
            names = match[2].split()
            if any(not re.fullmatch(r'[A-Za-z0-9_+-]+', name) for name in names):
                raise ValueError('module names are not literal names')
            modules.extend(names)
    return modules


def dracut_no_network_reasons(observation):
    """Return a list (including for empty/invalid evidence), never None."""
    reasons = []
    if not isinstance(observation, dict):
        return ['R4e: invalid observation object']
    errors = observation.get('errors')
    if not isinstance(errors, list):
        reasons.append('R4e: missing observation errors list')
    else:
        reasons.extend(f'R4e: observation failed: {error}' for error in errors)
    if observation.get('config_dir_is_dir') is not True:
        reasons.append('R4e: dracut configuration directory is missing or not a directory')

    cmdline = observation.get('cmdline')
    try:
        if not isinstance(cmdline, str) or not cmdline.strip():
            raise ValueError('missing cmdline')
        for token in shlex.split(cmdline):
            key, _, value = token.partition('=')
            if (key in ('ip', 'netroot', 'nfsroot', 'rd.neednet', 'rd.iscsi')
                    or key.startswith('rd.iscsi.')
                    or (key == 'root' and (value.startswith(('nfs', 'iscsi')) or value == '/dev/nfs'))):
                reasons.append(f'R4a: network boot token {token}')
    except ValueError as exc:
        reasons.append(f'R4e: cannot parse cmdline: {exc}')

    def output(name):
        raw = observation.get(name)
        if (not isinstance(raw, dict) or raw.get('rc') != 0
                or not isinstance(raw.get('stdout'), str) or not raw['stdout'].strip()):
            reasons.append(f'R4e: {name} observation failed or is empty: {raw}')
            return None
        return raw['stdout']

    fstype = output('root_fstype')
    if fstype is not None:
        if not re.fullmatch(r'[A-Za-z0-9_.+-]+', fstype.strip()):
            reasons.append('R4e: ambiguous root filesystem observation')
        elif fstype.strip() in ('nfs', 'nfs4', 'cifs', 'smb3'):
            reasons.append(f'R4b: network root filesystem {fstype.strip()}')

    packages = output('packages')
    installed = set()
    if packages is not None:
        for line in packages.splitlines():
            fields = line.split('\t')
            if len(fields) != 2 or not re.fullmatch(r'[a-z0-9][a-z0-9+.:\-]*', fields[0]) or not fields[1]:
                reasons.append('R4e: malformed package observation')
                continue
            if fields[1] not in ('installed', 'config-files', 'not-installed'):
                reasons.append(f'R4e: uncertain package state {fields[0]}: {fields[1]}')
            if fields[1] == 'installed':
                installed.add(fields[0].split(':')[0])
        if 'dracut-core' not in installed:
            reasons.append('R4e: dracut-core is not installed')
        for name in sorted(installed):
            if name.startswith('clevis') or name == 'dropbear-initramfs':
                reasons.append(f'R4c: early network package {name}')

    crypttab = observation.get('crypttab')
    if 'crypttab' not in observation or (crypttab is not None and not isinstance(crypttab, str)):
        reasons.append('R4e: missing or malformed crypttab observation')
    elif crypttab is not None:
        try:
            for line in crypttab.splitlines():
                fields = shlex.split(line, comments=True)
                if any('_netdev' in field.split(',') for field in fields):
                    reasons.append('R4c: crypttab requires _netdev')
                if fields and not 2 <= len(fields) <= 4:
                    reasons.append('R4e: malformed crypttab entry')
        except ValueError as exc:
            reasons.append(f'R4e: cannot parse crypttab: {exc}')

    configs = observation.get('configs')
    if not isinstance(configs, dict):
        reasons.append('R4e: missing dracut configuration observations')
    else:
        for path, text in sorted(configs.items()):
            try:
                if not isinstance(text, str):
                    raise ValueError('missing configuration text')
                for name in _modules(text):
                    if name in NETWORK_MODULES or name.startswith('clevis'):
                        reasons.append(f'R4d: {path} adds network module {name}')
            except ValueError as exc:
                reasons.append(f'R4e: cannot interpret {path}: {exc}')
    return reasons


class FilterModule:
    def filters(self):
        return {'dracut_no_network_reasons': dracut_no_network_reasons}
