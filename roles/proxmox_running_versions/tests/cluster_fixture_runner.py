"""Run Ansible's real orchestration with command execution replaced in memory."""
import json
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import types
from pathlib import Path
from unittest import mock

from ansible.cli.playbook import PlaybookCLI
from ansible.plugins.action import ActionBase
from ansible.plugins.loader import PluginLoader


def collector_observation(node, case):
    """Exercise actual collector guards/timeouts without any host reads."""
    spec = importlib.util.spec_from_file_location("fixture_collect", Path(__file__).parents[1] / "files/collect.py")
    collect = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collect)

    def command(argv, **kwargs):
        assert kwargs["timeout"] == collect.COMMAND_TIMEOUT_SECONDS
        if argv == ("pveversion",):
            value = "not-pve" if case == "all_not_pve" or (case == "not_pve" and node == "fixture-first") else "pve-manager/9.0.1"
            return subprocess.CompletedProcess(argv, 0, value)
        if argv[0] == "pvesh":
            if case == "all_timeout" or (case == "timeout" and node == "fixture-first"):
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
            return subprocess.CompletedProcess(argv, 0, "[]")
        assert argv == ("hostname", "-s")
        return subprocess.CompletedProcess(argv, 0, node)

    with mock.patch.object(collect.subprocess, "run", side_effect=command), \
            mock.patch.object(collect.Path, "is_dir", return_value=True), \
            mock.patch.object(collect, "node_config_texts", return_value=[]), \
            mock.patch.object(collect, "service_state", return_value="inactive"), \
            mock.patch.object(collect, "ceph_configured", return_value="no"), \
            mock.patch.object(collect, "firewall_enabled", return_value="0"), \
            mock.patch.object(collect, "host_log_levels", return_value="none"), \
            mock.patch.object(sys, "argv", ["collect.py", "pve", "--cluster"]), \
            contextlib.redirect_stdout(io.StringIO()) as output:
        collect.main()
    return output.getvalue()


def mock_cluster(self, tmp=None, task_vars=None):
    """Return observations without starting a connection or a subprocess."""
    if self._task.args.get("argv") != ["python3", "-", "pve", "--cluster"]:
        return {"failed": True, "msg": "fixture refuses non-cluster command"}
    node = self._task.delegate_to
    if os.environ.get("PRV_ASSERT_SSH"):
        if self._connection.transport != "ssh" or self._play_context.remote_addr != node + ".invalid":
            raise AssertionError("fixture delegate must select ssh to the decoy host")
    case = os.environ["PRV_CLUSTER_FIXTURE"]
    result = {"changed": False, "warnings": ["fixture-attempt-" + node]}
    if case in ("timeout", "all_timeout", "not_pve", "all_not_pve"):
        result.update(rc=0, stdout=collector_observation(node, case))
    elif case == "unreachable" or (case == "fallback" and node == "fixture-first"):
        result["unreachable"] = True
    elif case == "malformed" and node == "fixture-first":
        result.update(rc=0, stdout="not-json")
    else:
        result.update(rc=0, stdout=json.dumps({"ok": True, "values": {"collected_on": node}}))
    return result


if __name__ == "__main__":
    original_get = PluginLoader.get

    def fixture_plugin(plugin_loader, name, *args, **kwargs):
        plugin = original_get(plugin_loader, name, *args, **kwargs)
        if plugin_loader.package == "ansible.plugins.connection" and not kwargs.get("class_only") and plugin:
            # Selection is real; even an unexpected action cannot open a
            # connection or copy files to a delegate in this fixture.
            for method in ("_connect", "exec_command", "put_file", "fetch_file"):
                setattr(plugin, method, refuse_module)
        if plugin_loader.package == "ansible.plugins.action" and name.endswith(".command") and not kwargs.get("class_only"):
            plugin.run = types.MethodType(mock_cluster, plugin)
        if (os.environ.get("PRV_ASSERT_SSH") and plugin_loader.package == "ansible.plugins.action"
                and name.endswith(".debug") and not kwargs.get("class_only")):
            if plugin._connection.transport != "local":
                raise AssertionError("fixture localhost must select its inventory local connection")
        return plugin

    def refuse_module(*args, **kwargs):
        raise AssertionError("fixture must never execute a module")

    PluginLoader.get = fixture_plugin
    ActionBase._execute_module = refuse_module
    sys.exit(PlaybookCLI(args=["ansible-playbook", *sys.argv[1:]]).run())
