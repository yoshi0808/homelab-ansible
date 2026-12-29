#!/usr/bin/env python3
"""Offline checks for the sudo investigation checks added on 2026-12-29.

pve: corosync-links, corosync-quorum, ha-config, zpool-status, node-tasks.
authy / monnie: ports-process.

Each check must reach sudo with exactly the argv the sudoers file allows, and
every argv the dispatch can build must match a sudoers line (and nothing the
dispatch rejects may match one).
"""

import base64
import fnmatch
import os
import pathlib
import re
import stat
import subprocess
import tempfile
import unittest

import jinja2


ROLE_DIR = pathlib.Path(__file__).resolve().parents[1]
TEMPLATES_DIR = ROLE_DIR / "templates"

PVE_FIXED = {
    "corosync-links": "/usr/sbin/corosync-cfgtool -s",
    "corosync-quorum": "/usr/sbin/corosync-quorumtool -s",
    "ha-config": "/usr/sbin/ha-manager config",
    "zpool-status": "/usr/sbin/zpool status",
}
VALID_LIMITS = ("1", "9", "10", "99", "100", "500", "999")
INVALID_LIMITS = ("0", "01", "007", "1000", "2000", "-1", "a", "1a", "*", "1 2", "$(id)")


def _environment():
    environment = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)))
    environment.filters["b64decode"] = lambda value: base64.b64decode(value).decode("utf-8")
    environment.globals["lookup"] = lambda kind, name: "ssh-ed25519 FIXTURE"
    return environment


def _render(template_name, target_name="monnie"):
    target = {
        "name": target_name,
        "host": "fixture.internal",
        "investigate_services": [],
        "investigate_extra": [],
        "action_services": [],
    }
    return _environment().get_template(template_name).render(
        target=target,
        target_item=target,
        inventory_hostname="fixture",
        recovery_exec_user="recovery-exec",
        recovery_exec_investigate_key="/fixture/recovery-key",
        recovery_exec_investigate_pve_key="/fixture/recovery-pve-key",
        recovery_exec_ssh_dir="/fixture/recovery-ssh",
        recovery_exec_operator_user="yoshi",
        recovery_exec_operator_investigate_key="/fixture/operator-key",
        recovery_exec_operator_investigate_pve_key="/fixture/operator-pve-key",
        recovery_exec_operator_ssh_dir="/fixture/operator-ssh",
    )


def _sudoers_commands(template_name, target_name="monnie"):
    commands = []
    for line in _render(template_name, target_name).splitlines():
        match = re.match(r"^recovery-exec ALL\s*=\s*(?:\(root\)\s*)?NOPASSWD:\s*(.+)$", line)
        if match:
            commands.append(match.group(1).strip())
    return commands


def _sudoers_allows(commands, argv_string):
    # Classic sudo matches the space-joined argument string with fnmatch;
    # Python's fnmatchcase follows the same rules for `[...]` and `*`.
    return any(fnmatch.fnmatchcase(argv_string, pattern) for pattern in commands)


def _run(script_text, environment_extra, arguments=()):
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        script = root / "script"
        script.write_text(script_text.replace("/usr/bin/id -un", "id -un"), encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        fake_bin = root / "bin"
        fake_bin.mkdir()
        (fake_bin / "sudo").write_text("#!/bin/sh\nshift\nprintf 'SUDO %s\\n' \"$*\"\n", encoding="utf-8")
        (fake_bin / "ssh").write_text("#!/bin/sh\nfor a; do last=$a; done\nprintf 'SSH %s\\n' \"$last\"\n", encoding="utf-8")
        (fake_bin / "id").write_text("#!/bin/sh\nprintf 'yoshi\\n'\n", encoding="utf-8")
        for path in fake_bin.iterdir():
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        environment = os.environ | {"PATH": f"{fake_bin}:{os.environ['PATH']}"} | environment_extra
        return subprocess.run([str(script), *arguments], capture_output=True, text=True, env=environment, check=False)


class PveDispatchTests(unittest.TestCase):
    def setUp(self):
        self.dispatch = _render("recovery-investigate-dispatch-pve.sh.j2")
        self.sudoers = _sudoers_commands("sudoers-recovery-exec-pve-target.j2")

    def _dispatch(self, command):
        return _run(self.dispatch, {"SSH_ORIGINAL_COMMAND": command})

    def test_fixed_checks_run_exact_sudoers_command(self):
        for check, expected in PVE_FIXED.items():
            with self.subTest(check=check):
                result = self._dispatch(check)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), f"SUDO {expected}")
                self.assertIn(expected, self.sudoers)

    def test_fixed_checks_reject_any_operand(self):
        for check in PVE_FIXED:
            for extra in ("x", "-v", "1 2"):
                with self.subTest(check=check, extra=extra):
                    result = self._dispatch(f"{check} {extra}")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("denied:", result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_node_tasks_valid_limits_match_sudoers(self):
        for limit in VALID_LIMITS:
            with self.subTest(limit=limit):
                result = self._dispatch(f"node-tasks {limit}")
                self.assertEqual(result.returncode, 0, result.stderr)
                argv = f"/usr/bin/pvenode task list --limit {limit}"
                self.assertEqual(result.stdout.strip(), f"SUDO {argv}")
                self.assertTrue(_sudoers_allows(self.sudoers, argv))

    def test_node_tasks_invalid_limits_are_denied(self):
        for limit in INVALID_LIMITS:
            with self.subTest(limit=limit):
                result = self._dispatch(f"node-tasks {limit}")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
        for command in ("node-tasks", "node-tasks 5 6"):
            with self.subTest(command=command):
                result = self._dispatch(command)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_sudoers_node_tasks_lines_are_fixed_to_digits(self):
        lines = [c for c in self.sudoers if c.startswith("/usr/bin/pvenode task list --limit ")]
        self.assertEqual(lines, [
            "/usr/bin/pvenode task list --limit [1-9]",
            "/usr/bin/pvenode task list --limit [1-9][0-9]",
            "/usr/bin/pvenode task list --limit [1-9][0-9][0-9]",
        ])
        for argv_tail in ("0", "1000", "5 --vmid 100", "5 --userfilter root", "a", "05"):
            with self.subTest(argv_tail=argv_tail):
                # Against the whole file, so older wildcard lines are covered too.
                self.assertFalse(_sudoers_allows(self.sudoers, f"/usr/bin/pvenode task list --limit {argv_tail}"))

    def test_fixed_sudoers_lines_reject_extra_operands(self):
        for argv in (
            "/usr/sbin/zpool status -v",
            "/usr/sbin/zpool status -x extra",
            "/usr/sbin/zpool status tank",
            "/usr/sbin/ha-manager config x",
            "/usr/sbin/corosync-cfgtool -s x",
            "/usr/sbin/corosync-cfgtool -e",
            "/usr/sbin/corosync-quorumtool -s x",
        ):
            with self.subTest(argv=argv):
                self.assertFalse(_sudoers_allows(self.sudoers, argv))

    def test_star_wildcards_are_only_the_existing_ones(self):
        # The lines with `*` predate this change; a new one must be reviewed here.
        star_lines = [c for c in self.sudoers if "*" in c]
        self.assertEqual(len(star_lines), 13, star_lines)


class PveWrapperTests(unittest.TestCase):
    def setUp(self):
        self.wrapper = _render("homelab-investigate-pve.sh.j2")

    def test_wrapper_forwards_new_checks(self):
        for check in PVE_FIXED:
            with self.subTest(check=check):
                result = _run(self.wrapper, {}, [check])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), f"SSH {check}")
        result = _run(self.wrapper, {}, ["node-tasks", "50"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "SSH node-tasks 50")

    def test_wrapper_rejects_bad_node_tasks_limits(self):
        for limit in INVALID_LIMITS:
            with self.subTest(limit=limit):
                result = _run(self.wrapper, {}, ["node-tasks", limit])
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")


class UbuntuTargetTests(unittest.TestCase):
    def test_ports_process_runs_fixed_sudo_command(self):
        for target in ("authy", "monnie"):
            with self.subTest(target=target):
                dispatch = _render("recovery-investigate-dispatch.sh.j2", target)
                sudoers = _sudoers_commands("sudoers-recovery-exec-target.j2", target)
                result = _run(dispatch, {"SSH_ORIGINAL_COMMAND": "ports-process"})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "SUDO /usr/bin/ss -ltnup")
                self.assertIn("/usr/bin/ss -ltnup", sudoers)
                for argv in ("/usr/bin/ss -ltnup -K", "/usr/bin/ss -K", "/usr/bin/ss"):
                    self.assertFalse(_sudoers_allows(sudoers, argv), argv)

    def test_ports_process_rejects_operands(self):
        dispatch = _render("recovery-investigate-dispatch.sh.j2")
        for command in ("ports-process -a", "ports-process x"):
            with self.subTest(command=command):
                result = _run(dispatch, {"SSH_ORIGINAL_COMMAND": command})
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_existing_ports_check_still_runs_without_sudo(self):
        dispatch = _render("recovery-investigate-dispatch.sh.j2")
        self.assertRegex(dispatch, r"\n  ports\)\n    ss -ltnup\n")

    def test_wrapper_forwards_ports_process(self):
        wrapper = _render("homelab-investigate.sh.j2")
        result = _run(wrapper, {}, ["ports-process"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "SSH ports-process")


if __name__ == "__main__":
    unittest.main()
