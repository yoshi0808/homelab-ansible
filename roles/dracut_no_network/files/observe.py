"""Read-only sensor; policy decisions belong to the controller-side filter."""
import json
from pathlib import Path
import subprocess
import sys


def collect(config_path, root=Path('/'), run=subprocess.run):
    """Collect raw evidence; root/run injection is for local unit fixtures only."""
    errors = []

    def read(path, optional=False):
        try:
            return path.read_text(encoding='utf-8')
        except FileNotFoundError as exc:
            # A dangling symlink is not an absent optional configuration.
            if optional and not path.is_symlink():
                return None
            errors.append(f'{path}: {exc}')
        except (OSError, UnicodeError) as exc:
            errors.append(f'{path}: {exc}')
        return None

    def command(argv):
        try:
            result = run(argv, capture_output=True, text=True, check=False, timeout=30)
            return dict(rc=result.returncode, stdout=result.stdout, stderr=result.stderr)
        except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
            return dict(rc=-1, stdout='', stderr=str(exc))

    directory = root / 'etc/dracut.conf.d'
    configs = {}
    try:
        is_dir = directory.is_dir()
        # iterdir surfaces permission/I/O failures instead of treating them as
        # an empty glob, which would hide unobserved configuration.
        paths = sorted(path for path in directory.iterdir() if path.name.endswith('.conf')) if is_dir else []
        paths.insert(0, root / 'etc/dracut.conf')
        for path in paths:
            if path == root / config_path.lstrip('/'):
                continue
            value = read(path, optional=path == root / 'etc/dracut.conf')
            if value is not None:
                configs[str(path)] = value
    except OSError as exc:
        is_dir = False
        errors.append(f'{directory}: {exc}')
    return dict(
        errors=errors,
        cmdline=read(root / 'proc/cmdline'),
        root_fstype=command(['/usr/bin/findmnt', '--noheadings', '--output', 'FSTYPE', '--target', '/']),
        packages=command(['/usr/bin/dpkg-query', '-W', '-f=${binary:Package}\t${db:Status-Status}\n']),
        config_dir_is_dir=is_dir,
        crypttab=read(root / 'etc/crypttab', optional=True),
        configs=configs,
    )


if __name__ == '__main__':
    print(json.dumps(collect(json.load(sys.stdin)['config_path'])))
