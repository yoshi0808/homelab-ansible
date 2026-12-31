#!/usr/bin/env python3
"""Offline checks for catalog §12: IPv6 state, apt-policy, help, alloy, quory snapshot.

The dispatches run from a temporary copy: /usr/local paths point nowhere and
the commands they call are replaced by stubs, so nothing real is queried.
"""

import itertools
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

import jinja2
import yaml


ROLES = pathlib.Path(__file__).resolve().parents[2]
ROLE = ROLES / "recovery_exec"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
TARGETS = {target["name"]: target for target in DEFAULTS["recovery_exec_targets"]}
CAPTURE = yaml.safe_load((ROLES / "incident_capture/defaults/main.yml").read_text())
QUORY_WRAPPER = ROLE / "files/homelab-investigate-quory"
HOSTS = ("quory", "authy", "monnie", "pve")
IPV6_HOSTS = ("quory", "authy", "monnie")
STUBBED = (
    "sudo", "journalctl", "systemctl", "curl", "ss", "resolvectl", "getfacl",
    "sha256sum", "dpkg-query", "ip", "apt-cache",
)
# One accepted value for each free-form operand that help prints.
SAMPLES = {
    "<semaphore-N>": "semaphore-1", "<playbook>": "fixture", "<filename.json>": "fixture.json",
    "<unit>": "semaphore.service", "<n|id>": "1", "<package>": "bash", "<text>": "kicked",
    "<YYYY-MM-DDTHH:MM>": "2026-12-01T00:00", "<vmid>": "100", "<vmid-N>": "100-0",
    "<limit": "1", "<storage>": "local", "<UPID>": "UPID:pve1:00000001:00000002:00000003:qmstart:100:root@pam:",
    "<request-id>": "req-20260101T000000+0900-0123456789abcdef",
}
POLICY = """\
other:
  Installed: 9
  Candidate: 9
  Version table:
 *** 9 500
        500 https://wrong.example stable/main amd64 Packages
demo:
  Installed: 1.0-1
  Candidate: 1:2.0-1
  Package pin: 1:2.0-1
  Version table:
     3.0-1 -1
         -1 https://newest.example stable/main amd64 Packages
     1:2.0-1 500
        500 https://someuser:s3cret@apt.example.com:8443/private/path stable/main amd64 Packages
        500 https://apt.example.com/second stable/main amd64 Packages
        500 http://mirror.example.org/ubuntu resolute/main amd64 Packages
        500 file:/srv/local/repo ./ Packages
 *** 1.0-1 100
        100 /var/lib/dpkg/status
"""


def dispatch_source(host):
    if host == "quory":
        return (ROLES / "dev_investigate/files/recovery-investigate-dispatch-quory.sh").read_text()
    environment = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROLE / "templates")), trim_blocks=True)
    name = "recovery-investigate-dispatch-pve.sh.j2" if host == "pve" else "recovery-investigate-dispatch.sh.j2"
    return environment.get_template(name).render(target_item=TARGETS.get(host), inventory_hostname=host)


def arms(source):
    body = re.split(r'^case "\$(?:check|cmd)" in$', source, flags=re.M)[-1]
    names = [match.group(1).split("|")[0] for match in re.finditer(r"^  ([a-z][^\s()]*(?:\\ \*)?)\)$", body, re.M)]
    return names


def inner_values(source):
    """Map each check to the literal operand values its arm accepts."""
    body = re.split(r'^case "\$(?:check|cmd)" in$', source, flags=re.M)[-1]
    values, name = {}, None
    for line in body.splitlines():
        arm = re.match(r"^  ([a-z][^\s()]*(?:\\ \*)?)\)$", line)
        if arm:
            name = arm.group(1).split("|")[0]
        inner = re.match(r"^ {4,}([A-Za-z0-9@._|-]+)\)", line)
        if inner and name:
            values.setdefault(name, set()).update(inner.group(1).split("|"))
    return values


class VocabularyTests(unittest.TestCase):
    def run_dispatch(self, host, command, stubs=None, ipv6=None):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            conf = root / "conf"
            if ipv6 != "no-ipv6":
                conf.mkdir()
                for name, value in ({"all": "1", "lo": "0"} if ipv6 is None else ipv6).items():
                    (conf / name).mkdir()
                    if value is None:
                        # Reading a directory fails even for root.
                        (conf / name / "disable_ipv6").mkdir()
                    else:
                        (conf / name / "disable_ipv6").write_text(value + "\n")
            source = dispatch_source(host).replace("/usr/local/", f"{root}/absent/")
            source = source.replace("/proc/sys/net/ipv6/conf", str(conf))
            script = root / "dispatch"
            script.write_text(source)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            for name in STUBBED:
                body = (stubs or {}).get(name, "exit 0")
                (fake_bin / name).write_text(f"#!/bin/sh\n{body}\n")
                (fake_bin / name).chmod(0o755)
            return subprocess.run(
                ["bash", str(script)], capture_output=True, text=True, check=False, timeout=20,
                stdin=subprocess.DEVNULL,
                env={**os.environ, "PATH": f"{fake_bin}:/usr/bin:/bin", "SSH_ORIGINAL_COMMAND": command},
            )

    def help_lines(self, host):
        result = self.run_dispatch(host, "help")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return [line for line in result.stdout.split("units:")[0].splitlines() if line]

    def test_help_names_match_the_accepted_checks(self):
        for host in HOSTS:
            with self.subTest(host=host):
                accepted = arms(dispatch_source(host))
                listed = [line.split()[0] for line in self.help_lines(host)]
                self.assertGreater(len(accepted), 20)
                self.assertEqual(sorted(listed), sorted(accepted))

    def test_every_operand_value_in_help_is_accepted(self):
        for host in HOSTS:
            for line in self.help_lines(host):
                name, _, rest = line.partition(" ")
                required = re.findall(r"<[^>]*>", rest)
                choices = []
                for operand in required:
                    sample = SAMPLES.get(operand) or SAMPLES.get(operand.split()[0])
                    choices.append([sample] if sample else operand[1:-1].split("|"))
                # Vary one operand at a time; the others keep their first value.
                first = [values[0] for values in choices]
                variants = {tuple(first)}
                for position, values in enumerate(choices):
                    variants |= {tuple(first[:position] + [value] + first[position + 1:]) for value in values}
                for operands in variants:
                    command = " ".join((name, *operands))
                    with self.subTest(host=host, command=command):
                        self.assertNotIn("denied", self.run_dispatch(host, command).stderr)

    def test_help_lists_every_fixed_operand_value(self):
        for host in HOSTS:
            values = inner_values(dispatch_source(host))
            self.assertIn("journal-ssh", values)
            for line in self.help_lines(host):
                name, _, rest = line.partition(" ")
                listed = set()
                for operand in re.findall(r"<[^>]*>", rest):
                    if operand not in SAMPLES and operand.split()[0] not in SAMPLES:
                        listed |= set(operand[1:-1].split("|"))
                with self.subTest(host=host, check=name):
                    self.assertEqual(listed, values.get(name, set()))

    def test_help_takes_no_operand(self):
        for host in HOSTS:
            result = self.run_dispatch(host, "help me")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("denied", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_quory_help_lists_the_units_the_dispatch_accepts(self):
        units = self.run_dispatch("quory", "help").stdout.split("units:\n")[1].split()
        self.assertIn("recovery-io.service", units)
        for unit in units:
            self.assertNotIn("denied", self.run_dispatch("quory", f"unit-cat {unit}").stderr)
        self.assertIn("denied", self.run_dispatch("quory", "unit-cat ssh.service").stderr)

    def test_network_reports_ipv6_state_without_the_route_itself(self):
        route = 'case "$*" in "-6 route show default") echo "default via fixture-gateway dev eth0";; esac'
        for host in IPV6_HOSTS:
            with self.subTest(host=host):
                present = self.run_dispatch(host, "network", {"ip": route})
                self.assertEqual(present.returncode, 0, present.stderr)
                self.assertTrue(present.stdout.endswith(
                    "disable_ipv6 all: 1\ndisable_ipv6 lo: 0\nipv6-default-route: present\n"))
                self.assertNotIn("fixture-gateway", present.stdout)
                self.assertIn("ipv6-default-route: absent", self.run_dispatch(host, "network").stdout)

    def test_network_does_not_report_a_failed_lookup_as_absent(self):
        failing = 'case "$*" in "-6 route show default") exit 2;; esac'
        for host in IPV6_HOSTS:
            with self.subTest(host=host):
                result = self.run_dispatch(host, "network", {"ip": failing})
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("ipv6-default-route", result.stdout)
                self.assertIn("error:", result.stderr)
                missing = self.run_dispatch(host, "network", ipv6="no-ipv6")
                self.assertEqual(missing.returncode, 0, missing.stderr)
                self.assertIn("ipv6: not available", missing.stdout)
                for unreadable in ({}, {"all": "1", "eth0": None}):
                    result = self.run_dispatch(host, "network", ipv6=unreadable)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("error:", result.stderr)
                    self.assertNotIn("ipv6-default-route", result.stdout)

    def test_apt_policy_prints_versions_and_host_names_only(self):
        stub = {"apt-cache": f"cat <<'EOF'\n{POLICY}EOF"}
        for host in IPV6_HOSTS:
            with self.subTest(host=host):
                result = self.run_dispatch(host, "apt-policy demo", stub)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), [
                    "package: demo",
                    "installed: 1.0-1",
                    "installed-sources: (none)",
                    "candidate: 1:2.0-1",
                    "candidate-sources: apt.example.com, mirror.example.org, (not a network source)",
                ])

    def test_apt_policy_ignores_other_packages_and_reports_failures(self):
        for host in IPV6_HOSTS:
            with self.subTest(host=host):
                other = self.run_dispatch(host, "apt-policy de.o", {"apt-cache": f"cat <<'EOF'\n{POLICY}EOF"})
                self.assertEqual(other.stdout, "package: de.o\nresult: not known to apt on this host\n")
                for code in (100, 0):
                    leaky = f"echo 'E: https://someuser:s3cret@apt.example.com/private' >&2; exit {code}"
                    failed = self.run_dispatch(host, "apt-policy demo", {"apt-cache": leaky})
                    self.assertNotIn("s3cret", failed.stdout + failed.stderr)
                    self.assertNotIn("private", failed.stdout + failed.stderr)
                    if code:
                        self.assertNotEqual(failed.returncode, 0)
                        self.assertEqual(failed.stdout, "")
                        self.assertIn("error:", failed.stderr)
                foreign = POLICY.replace("demo:", "demo:i386:")
                result = self.run_dispatch(host, "apt-policy demo", {"apt-cache": f"cat <<'EOF'\n{foreign}EOF"})
                self.assertEqual(result.stdout.splitlines()[:2], ["package: demo:i386", "installed: 1.0-1"])
                odd = self.run_dispatch(host, "apt-policy demo", {"apt-cache": "echo demo:"})
                self.assertNotEqual(odd.returncode, 0)

    def test_apt_policy_rejects_bad_operands_before_running_apt(self):
        stub = {"apt-cache": "echo CALLED"}
        bad = ("", "a b", "-o", "--config", "A", "a/b", "a*", "$(id)", "a;id", "a|b", "a" * 65, "a:i386", "../x")
        for host, operand in itertools.product(IPV6_HOSTS, bad):
            with self.subTest(host=host, operand=operand):
                result = self.run_dispatch(host, f"apt-policy {operand}".strip(), stub)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("denied", result.stderr)
                self.assertNotIn("CALLED", result.stdout)
        self.assertIn("denied", self.run_dispatch("pve", "apt-policy bash", stub).stderr)

    def test_alloy_is_readable_but_not_restartable(self):
        self.assertIn("alloy", TARGETS["monnie"]["investigate_services"])
        self.assertNotIn("alloy", TARGETS["monnie"]["action_services"])
        for check in ("alloy", "journal-alloy", "journal-alloy-24h", "unit-cat alloy"):
            self.assertNotIn("denied", self.run_dispatch("monnie", check).stderr)
            self.assertIn("denied", self.run_dispatch("authy", check).stderr)

    def test_quory_snapshot_uses_only_fixed_checks_without_logs(self):
        operations = CAPTURE["incident_capture_failure_snapshot_ops"]["quory"]
        self.assertEqual(operations, ["services", "failed", "disk"])
        wrapper = QUORY_WRAPPER.read_text()
        accepted = re.search(r"^  (boot\|[a-z|]+)\) ;;$", wrapper, re.M).group(1).split("|")
        self.assertLessEqual(set(operations), set(accepted))
        self.assertNotIn("journalctl", wrapper)


if __name__ == "__main__":
    unittest.main()
