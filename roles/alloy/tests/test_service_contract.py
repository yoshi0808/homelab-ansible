"""Execute the production apt contract with local unit/wrapper read fixtures.

Other existing contract observations are supplied as facts; no service,
package, or installed Alloy binary is operated. Only the unit read argv and
wrapper slurp source are relocated in temporary copies of production tasks.
"""
import copy
from importlib.machinery import SourceFileLoader
from pathlib import Path
import tempfile

h = SourceFileLoader('alloy_tests', str(Path(__file__).with_name('run-tests.py'))).load_module()
# Coordinator-supplied packaging/systemd/alloy-wrapper, upstream v1.22.0.
WRAPPER = r'''#!/bin/sh
set -euf

ALLOY_BIN="${ALLOY_BIN:-/usr/bin/alloy}"

otel_mode=""
case "$(printf '%s' "${ALLOY_OTEL_MODE:-}" | tr '[:upper:]' '[:lower:]')" in
  # check against truthy values
  1 | true | yes | on) otel_mode="1" ;;
esac

# OTEL_CUSTOM_ARGS is intentionally unquoted so a file with multiple arguments
# word-splits into separate argv entries.
if [ -n "$otel_mode" ]; then
  echo "Alloy starting in OTel Engine mode" >&2
  OTEL_CONFIG_FILE="${OTEL_CONFIG_FILE:-/etc/alloy/config.yaml}"
  # shellcheck disable=SC2086
  exec "$ALLOY_BIN" otel --config="$OTEL_CONFIG_FILE" ${OTEL_CUSTOM_ARGS:-}
else
  echo "Alloy starting in Default Engine mode" >&2
  # If operator sets CONFIG_FILE then use this, else use the default /etc/alloy/config.alloy file
  CONFIG_FILE="${CONFIG_FILE:-/etc/alloy/config.alloy}"
  # shellcheck disable=SC2086
  exec "$ALLOY_BIN" run ${CUSTOM_ARGS:-} --storage.path=/var/lib/alloy/data "$CONFIG_FILE"
fi
'''

names = [
    'Inspect the installed Alloy service unit',
    'Identify the executable from the Alloy unit ExecStart',
    'Read the installed Alloy wrapper when used by the unit',
    'Read the wrapper default engine command and render the managed environment',
    'Require the expected apt service contract before cutover',
]
main = h.read('main.yml')
production = [next(t for t in main if t['name'] == name) for name in names]
with tempfile.TemporaryDirectory(prefix='alloy-service-contract-') as tmp:
    folder = Path(tmp)
    fixtures = [
        ('old-unit', '/usr/bin/alloy run $CUSTOM_ARGS --storage.path=/var/lib/alloy/data $CONFIG_FILE', WRAPPER, False),
        ('new-unit', '/usr/lib/alloy/alloy-wrapper', WRAPPER, False),
        ('missing-storage', '/usr/lib/alloy/alloy-wrapper', WRAPPER.replace('--storage.path=/var/lib/alloy/data ', ''), True),
        ('other-binary', '/usr/lib/alloy/alloy-wrapper', WRAPPER.replace('ALLOY_BIN:-/usr/bin/alloy', 'ALLOY_BIN:-/usr/bin/other'), True),
        ('unknown-exec', '/usr/bin/unknown', WRAPPER, True),
    ]
    variables = {
        'role_path': str(h.ROLE),
        'alloy_binary_before': {'stat': {'exists': True}},
        'alloy_service_properties': {'stdout': 'User=alloy'},
        'alloy_validate_help': {'rc': 0},
        'alloy_run_help': {'rc': 0, 'stdout': '--server.http.listen-addr', 'stderr': ''},
    }
    for name, executable, wrapper, failed in fixtures:
        unit_file = folder / (name + '.service')
        unit_file.write_text('[Service]\nEnvironmentFile=/etc/default/alloy\nExecStart=' + executable + '\n')
        wrapper_file = folder / (name + '-wrapper')
        # For non-wrapper cases slurp must skip, even with no fixture file.
        if executable == h.DEFAULTS['alloy_wrapper_path']:
            wrapper_file.write_text(wrapper)
        tasks = copy.deepcopy(production)
        next(t for t in tasks if t['name'] == names[0])['ansible.builtin.command']['argv'] = ['/usr/bin/cat', str(unit_file)]
        next(t for t in tasks if 'ansible.builtin.slurp' in t)['ansible.builtin.slurp']['src'] = str(wrapper_file)
        if not failed:
            tasks.append({'name': 'Require a nonempty rendered environment string',
                          'ansible.builtin.assert': {'that': ['alloy_candidate_environment is string', 'alloy_candidate_environment | length > 0']}})
        h.run(folder, 'service-contract-' + name, tasks, variables, failed,
              contains=['Installed Alloy package contract differs'] if failed else [])
        if not failed:
            h.run(folder, 'service-contract-' + name + '-check', tasks, variables, check=True)
