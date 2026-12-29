#!/usr/bin/env python3
"""Offline checks for roles/operator_test_runner.

- The sudoers rule lets Operator's user run exactly one script, as the test
  user, with exactly one 40-character lowercase hex argument.
- The fixed values in the script, the firewall table and the role defaults
  agree.
- The firewall file touches only its own table.
- The runner script, run locally against a throwaway repository with its
  paths moved into a temporary folder, runs exactly the requested commit,
  passes no environment through, refuses bad input, honours the lock and the
  time limit, and leaves no work folder behind.

Nothing here touches quory. The functional tests replace these things in a
copy of the script: the fixed paths (moved under a temp folder), the user
check (set to the current user), and the step that kills the test user's
other processes (locally that user is the developer, so it kills only
processes carrying a marker string that the tests start on purpose). The test
command in the inside script is replaced by `python3 -m unittest` because pytest is not installed
on the development host. The copied inside script replaces only the supplementary
group observation with the primary gid: the developer has additional groups,
whereas the deployed test user has none. The production group check is unchanged.
The synthesized passwd name follows the current user; the timeout and kill-after
values are shortened only in the copies.
The cleanup fixture waits for marked processes to exit and release their locks.
"""

import fnmatch
import json
import importlib.machinery
import importlib.util
import copy
import errno
import resource
import io
import stat
from unittest import mock
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import textwrap
import threading
import unittest

import jinja2
import yaml


ROLE_DIR = pathlib.Path(__file__).resolve().parents[1]
REPO = ROLE_DIR.parents[1]
SCRIPT = ROLE_DIR / "files" / "operator-test-run"
INSIDE = ROLE_DIR / "files" / "operator-test-inside"
NFT = ROLE_DIR / "files" / "firewall.nft"
UNIT = ROLE_DIR / "files" / "operator-test-runner-firewall.service"
DEFAULTS = yaml.safe_load((ROLE_DIR / "defaults" / "main.yml").read_text())
PLAYBOOK = REPO / "playbooks" / "operator_test_runner_setup.yml"
CATALOG = REPO / "roles" / "semaphore_templates" / "defaults" / "main.yml"

GOOD = "0123456789abcdef0123456789abcdef01234567"
MARK = "zzoptestreapmark"
HOLD = "import fcntl, sys, time; f = open(sys.argv[1], 'w'); fcntl.flock(f, fcntl.LOCK_EX); print('ready', flush=True); time.sleep(30)"
REAP_FIXTURE = f'''def reap_others():
    found = subprocess.run(["pgrep", "-f", "{MARK}"], capture_output=True, text=True)
    pids = [int(p) for p in found.stdout.split() if int(p) != os.getpid()]
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 5
    for pid in pids:
        while pathlib.Path(f"/proc/{{pid}}/stat").exists():
            try:
                state = pathlib.Path(f"/proc/{{pid}}/stat").read_text().rsplit(")", 1)[1].split()[0]
            except FileNotFoundError:
                break
            if state == "Z":
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("marked fixture process did not stop")
            time.sleep(0.01)
'''


def check_bwrap_available():
    if not shutil.which("bwrap"):
        raise unittest.SkipTest("bwrap is unavailable")
    command = ["/usr/bin/setpriv", "--no-new-privs", "/usr/bin/bwrap",
               "--unshare-user", "--unshare-ipc", "--unshare-pid", "--unshare-net",
               "--unshare-uts", "--unshare-cgroup", "--disable-userns",
               "--assert-userns-disabled", "--new-session", "--die-with-parent",
               "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr",
               "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
               "--", "/usr/bin/true"]
    result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    if result.returncode:
        namespace_error = result.stderr.startswith((
            "bwrap: No permissions to create a new namespace", "bwrap: Creating new namespace failed:",
            "bwrap: unshare user namespace:"))
        unavailable = ("No permissions to create a new namespace", "Operation not permitted",
                       "Permission denied", "No space left on device")
        if namespace_error and any(reason in result.stderr for reason in unavailable):
            raise unittest.SkipTest("bwrap cannot create the environment: " + result.stderr.strip())
        raise AssertionError(f"bwrap preflight failed (rc={result.returncode}): {result.stderr.strip()}")


def render_sudoers():
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(ROLE_DIR / "templates")),
        undefined=jinja2.StrictUndefined,
        keep_trailing_newline=True,
    )
    return env.get_template("sudoers.j2").render(ansible_managed="managed", **DEFAULTS)


def rule_lines(text):
    return [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith(("#", "Defaults"))]


def load_script(path):
    loader = importlib.machinery.SourceFileLoader(path.name.replace("-", "_"), str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


RUN = load_script(SCRIPT)
VERIFY = load_script(INSIDE)


def script_const(name):
    return str(getattr(RUN, name))


class SudoersRule(unittest.TestCase):
    def setUp(self):
        self.text = render_sudoers()
        self.rules = rule_lines(self.text)

    def test_single_rule_runs_as_test_user_not_root(self):
        self.assertEqual(len(self.rules), 1, self.rules)
        rule = self.rules[0]
        user, test = DEFAULTS["operator_test_runner_operator_user"], DEFAULTS["operator_test_runner_user"]
        self.assertTrue(rule.startswith(f"{user} ALL=({test}:{test}) NOPASSWD: "), rule)
        self.assertNotIn("root", rule)
        self.assertNotIn("SETENV", rule)
        self.assertNotIn("*", rule)

    def test_defaults_line(self):
        d = [l for l in self.text.splitlines() if l.startswith("Defaults")]
        self.assertEqual(d, [f"Defaults!{DEFAULTS['operator_test_runner_script']} env_reset, !setenv, use_pty"])

    def _matches(self, argv):
        cmd_pattern = self.rules[0].split("NOPASSWD: ", 1)[1]
        path, arg_pattern = cmd_pattern.split(" ", 1)
        if argv[0] != path:
            return False
        # classic sudo joins the arguments with spaces and matches them with fnmatch
        return fnmatch.fnmatchcase(" ".join(argv[1:]), arg_pattern)

    def test_accepts_only_one_lowercase_40_hex(self):
        script = DEFAULTS["operator_test_runner_script"]
        self.assertTrue(self._matches([script, GOOD]))
        bad = [
            [script],
            [script, GOOD[:-1]],
            [script, GOOD + "0"],
            [script, GOOD.upper()],
            [script, GOOD[:-1] + "g"],
            [script, GOOD, GOOD],
            [script, GOOD[:20] + " " + GOOD[21:]],
            [script, "--help"],
            [script, "--check"],
            ["/usr/bin/bash", GOOD],
        ]
        for argv in bad:
            self.assertFalse(self._matches(argv), argv)


class FixedValuesAgree(unittest.TestCase):
    def test_script_constants_match_defaults(self):
        self.assertEqual(script_const("RUNNER_USER"), DEFAULTS["operator_test_runner_user"])
        self.assertEqual(script_const("HANDOFF_DIR"), DEFAULTS["operator_test_runner_handoff_dir"])
        self.assertEqual(script_const("RUN_ROOT"), DEFAULTS["operator_test_runner_run_root"])
        self.assertEqual(script_const("LOCK_FILE"), DEFAULTS["operator_test_runner_lock_file"])
        # the lock is outside the test user's own tmpfs, in a root-owned folder
        self.assertFalse(DEFAULTS["operator_test_runner_lock_file"].startswith(DEFAULTS["operator_test_runner_run_root"] + "/"))

    def test_firewall_user_and_files_match_defaults(self):
        self.assertIn(f'meta skuid "{DEFAULTS["operator_test_runner_user"]}" counter drop', NFT.read_text())
        unit = UNIT.read_text()
        self.assertIn(f"ExecStart=/usr/sbin/nft -f {DEFAULTS['operator_test_runner_nft_file']}", unit)
        self.assertEqual(UNIT.name, DEFAULTS["operator_test_runner_nft_unit"])

    def test_paths_are_where_the_design_puts_them(self):
        work = DEFAULTS["operator_test_runner_work_root"]
        self.assertFalse(work.startswith(DEFAULTS["operator_test_runner_operator_home"]))
        self.assertFalse(pathlib.PurePath(DEFAULTS["operator_test_runner_copy_dir"]).name.startswith("operator-runtime-"))
        self.assertTrue(DEFAULTS["operator_test_runner_copy_dir"].startswith(work + "/"))
        self.assertTrue(DEFAULTS["operator_test_runner_handoff_dir"].startswith(work + "/"))


class FirewallFile(unittest.TestCase):
    def test_only_its_own_table(self):
        body = "\n".join(l for l in NFT.read_text().splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("flush", body)
        tables = set(re.findall(r"table\s+(\S+\s+\S+)", body))
        self.assertEqual(tables, {"inet operator_test_runner"})
        self.assertIn("policy accept", body)
        self.assertEqual(body.count("drop"), 1)

    def test_unit_does_not_use_the_global_nftables_service(self):
        unit = UNIT.read_text()
        body = [l for l in unit.splitlines() if not l.startswith("#")]
        # only ordered after it (so a ruleset it loads cannot wipe ours at boot); never started, wanted or required
        self.assertEqual([l for l in body if "nftables.service" in l], ["After=local-fs.target nftables.service"])
        self.assertTrue(any(l.startswith("ExecStop=-") for l in body))
        self.assertIn("ExecStop=-/usr/sbin/nft delete table inet operator_test_runner", unit)


class FirewallLoadedCheck(unittest.TestCase):
    """The last assert in tasks/main.yml, evaluated against `nft list table` output."""

    RULE = "meta skuid 995 counter packets 0 bytes 0 drop"  # as printed on quory

    def holds(self, *rules, uid="995"):
        tasks = yaml.safe_load((ROLE_DIR / "tasks" / "main.yml").read_text())
        task = next(t for t in tasks if t["name"] == "Fail unless the drop rule for the test user is present")
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.tests["search"] = lambda v, pat: re.search(pat, v) is not None
        lines = ["table inet operator_test_runner {", "\tchain output {",
                 "\t\ttype filter hook output priority filter; policy accept;",
                 *("\t\t" + r for r in rules), "\t}", "}"]
        user = DEFAULTS["operator_test_runner_user"]
        ctx = {"operator_test_runner_user": user,
               "ansible_facts": {"getent_passwd": {user: ["x", uid, uid, "", "/", "/usr/sbin/nologin"]}},
               "operator_test_runner_nft_list": {"stdout": "\n".join(lines)}}
        return all(env.compile_expression(c)(**ctx) for c in task["ansible.builtin.assert"]["that"])

    def test_accepts_the_real_output(self):
        self.assertTrue(self.holds(self.RULE))
        self.assertTrue(self.holds("meta skuid 995 counter packets 12 bytes 3456 drop"))
        self.assertTrue(self.holds(self.RULE.replace("995", "990"), uid="990"))  # the uid is not fixed

    def test_rejects_no_rule_or_no_drop(self):
        self.assertFalse(self.holds())
        self.assertFalse(self.holds("meta skuid 995 counter packets 0 bytes 0"))
        self.assertFalse(self.holds("meta skuid 995 counter packets 0 bytes 0 accept"))

    def test_rejects_another_uid(self):
        for listed, uid in (("994", "995"), ("995", "99"), ("995", "95"), ("99", "995"), ("9950", "995")):
            self.assertFalse(self.holds(self.RULE.replace("995", listed), uid=uid), (listed, uid))
        self.assertFalse(self.holds(self.RULE.replace("skuid 995", "skuid != 995")))

    def test_rejects_drop_on_another_line(self):
        self.assertFalse(self.holds("meta skuid 995 counter packets 0 bytes 0", "drop"))
        self.assertFalse(self.holds("meta skuid 995 counter packets 0 bytes 0 accept",
                                    "meta skuid 994 counter packets 0 bytes 0 drop"))

    def test_rejects_a_rule_that_drops_only_part_of_the_traffic(self):
        self.assertFalse(self.holds("meta skuid 995 tcp dport 443 counter packets 0 bytes 0 drop"))
        self.assertFalse(self.holds("tcp dport 443 meta skuid 995 counter packets 0 bytes 0 drop"))


class PlaybookAndCatalog(unittest.TestCase):
    def test_playbook_targets_quory_only(self):
        plays = yaml.safe_load(PLAYBOOK.read_text())
        self.assertEqual(len(plays), 1)
        self.assertEqual(plays[0]["hosts"], "quory")
        self.assertIn("tester-gate: check-mode-native", PLAYBOOK.read_text())

    def test_catalog_entry_is_semi_safe_without_arguments(self):
        entries = [e for e in yaml.safe_load(CATALOG.read_text())["semaphore_templates_catalog"]
                   if e["playbook"] == "playbooks/operator_test_runner_setup.yml"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["class"], "SEMI-SAFE")
        self.assertFalse(entries[0].get("arguments"))
        self.assertFalse(entries[0].get("survey_vars"))

    def test_user_is_created_before_anything_that_names_it(self):
        names = [t["name"] for t in yaml.safe_load((ROLE_DIR / "tasks" / "main.yml").read_text())]
        user = next(i for i, n in enumerate(names) if n.startswith("Create the test user"))
        for prefix in ("Create the lock file", "Look up the test user", "Mount a size-limited tmpfs",
                       "Deploy the sudoers rule", "Deploy the firewall table", "Create the hand-off folder"):
            self.assertLess(user, next(i for i, n in enumerate(names) if n.startswith(prefix)), prefix)

    def test_tmpfs_options(self):
        tasks = yaml.safe_load((ROLE_DIR / "tasks" / "main.yml").read_text())
        mount = next(t for t in tasks if "ansible.posix.mount" in t)["ansible.posix.mount"]
        for opt in ("nosuid", "nodev", "noexec", "mode=0700", "size="):
            self.assertIn(opt, mount["opts"])
        self.assertIn("getent_passwd", mount["opts"])  # numeric uid/gid

    def test_mounted_run_root_is_not_touched_by_the_file_module(self):
        # on a second run the path is the tmpfs root, owned by the test user
        tasks = yaml.safe_load((ROLE_DIR / "tasks" / "main.yml").read_text())
        paths = [t["ansible.builtin.file"]["path"] for t in tasks if "ansible.builtin.file" in t]
        self.assertTrue(paths)
        self.assertNotIn("{{ operator_test_runner_run_root }}", paths)

    def test_home_acl_checks_user_and_group(self):
        text = (ROLE_DIR / "tasks" / "main.yml").read_text()
        self.assertIn('("user:" ~ operator_test_runner_user ~ ":")', text)
        self.assertIn('("group:" ~ operator_test_runner_user ~ ":")', text)

    def test_role_writes_are_gated_in_check_mode(self):
        tasks = yaml.safe_load((ROLE_DIR / "tasks" / "main.yml").read_text())
        writers = {"ansible.builtin.apt", "ansible.builtin.user", "ansible.builtin.file",
                   "ansible.posix.mount", "ansible.builtin.copy", "ansible.builtin.template",
                   "ansible.builtin.systemd_service"}
        for t in tasks:
            mod = next((k for k in t if k in writers), None)
            if mod:
                self.assertIn("not ansible_check_mode", str(t.get("when")), t["name"])


@unittest.skipUnless(shutil.which("git") and shutil.which("setpriv") and shutil.which("flock"),
                     "needs git, setpriv, flock")
class RunnerScript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check_bwrap_available()

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="optest-"))
        self.handoff = self.tmp / "handoff"
        self.run_root = self.tmp / "run"
        self.handoff.mkdir()
        self.run_root.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        self.script = self.tmp / "operator-test-run"
        self.inside = self.tmp / "operator-test-inside"
        self.lock = self.tmp / "lock"
        text = SCRIPT.read_text()
        user = subprocess.check_output(["id", "-un"], text=True).strip()
        text = text.replace('RUNNER_USER = "operator-test"', f'RUNNER_USER = {user!r}')
        for name, path in (("HANDOFF_DIR", self.handoff), ("RUN_ROOT", self.run_root),
                           ("LOCK_FILE", self.lock), ("INSIDE", self.inside)):
            text = re.sub(rf"^{name} = .*", f"{name} = pathlib.Path({str(path)!r})", text, flags=re.M)
        text = text.replace("TEST_TIMEOUT = 600", "TEST_TIMEOUT = 60")
        text = text.replace("KILL_AFTER = 10", "KILL_AFTER = 1")
        # The developer uid is shared; cleanup may kill only our marked fixture processes.
        text = re.sub(r"def reap_others\(\):.*?\n(?=class CleanupError|def remove_run_dirs)",
                      lambda _: REAP_FIXTURE + "\n", text, flags=re.S)
        self.assertIn(f'"{MARK}"', text)
        self.assertNotIn(MARK, str(self.tmp))
        self.script.write_text(text)
        self.script.chmod(0o700)
        inside = INSIDE.read_text().replace(
            '["/usr/bin/python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]',
            '["/usr/bin/python3", "-m", "unittest", "discover", "-s", "tests", "-q"]')
        self.assertIn('"unittest", "discover"', inside)
        inside = inside.replace('f"operator-test:x:', f'f"{user}:x:')
        inside = inside.replace('set(os.getgroups()) <= {gid}', 'set([os.getgid()]) <= {gid}')
        self.inside.write_text(inside)
        self.inside.chmod(0o700)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit_tests(self, body):
        (self.repo / "tests").mkdir(exist_ok=True)
        (self.repo / "tests" / "test_x.py").write_text(textwrap.dedent(body))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def bundle(self, commit, name=None):
        out = self.handoff / f"{name or commit}.bundle"
        self.assertEqual(self.git("rev-parse", "HEAD"), commit)
        self.git("bundle", "create", "-q", str(out), "HEAD")
        return out

    def run_script(self, *args, env_extra=None):
        if env_extra and "TEST_TIMEOUT_OVERRIDE" in env_extra:
            self.script.write_text(self.script.read_text().replace(
                "TEST_TIMEOUT = 60", "TEST_TIMEOUT = " + env_extra["TEST_TIMEOUT_OVERRIDE"]))
        env = dict(os.environ, **(env_extra or {}))
        return subprocess.run([str(self.script), *args], capture_output=True, text=True, env=env, timeout=120)

    def assert_no_run_dirs(self):
        self.assertEqual([p.name for p in self.run_root.iterdir() if p.name.startswith("run.")], [])

    def test_passing_commit(self):
        c = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): pass
        """)
        self.bundle(c)
        r = self.run_script(c)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn(f"finished {c} rc=0", r.stdout)
        self.assert_no_run_dirs()

    def test_failing_commit_returns_its_code(self):
        c = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_bad(self): self.fail("no")
        """)
        self.bundle(c)
        r = self.run_script(c)
        self.assertEqual(r.returncode, 1, r.stderr + r.stdout)
        self.assert_no_run_dirs()

    def test_runs_the_named_commit_not_the_newest(self):
        first = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): pass
        """)
        second = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_bad(self): self.fail("second")
        """)
        out = self.handoff / f"{first}.bundle"
        self.git("bundle", "create", "-q", str(out), "main")  # bundle holds both
        r = self.run_script(first)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertNotEqual(first, second)

    def test_environment_is_not_passed_through(self):
        c = self.commit_tests("""
            import os, unittest
            class T(unittest.TestCase):
                def test_env(self):
                    self.assertNotIn("OPTEST_SECRET", os.environ)
                    self.assertNotIn("SSH_AUTH_SOCK", os.environ)
                    self.assertTrue(os.environ["TMPDIR"].endswith("/tmp"))
                def test_no_new_privs(self):
                    with open("/proc/self/status") as f:
                        self.assertIn("NoNewPrivs:\\t1", f.read())
        """)
        self.bundle(c)
        r = self.run_script(c, env_extra={"OPTEST_SECRET": "x", "SSH_AUTH_SOCK": "/nonexistent"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def test_git_hooks_in_the_bundle_source_do_not_run(self):
        c = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): pass
        """)
        marker = self.tmp / "hook-ran"
        hook = self.repo / ".git" / "hooks" / "post-checkout"
        hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
        hook.chmod(0o755)
        self.bundle(c)
        r = self.run_script(c)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertFalse(marker.exists())

    def test_rejects_bad_arguments(self):
        for args in ([], [GOOD.upper()], [GOOD[:-1]], [GOOD, GOOD], ["../x"]):
            r = self.run_script(*args)
            self.assertEqual(r.returncode, 2, (args, r.stderr))

    def test_missing_bundle(self):
        r = self.run_script(GOOD)
        self.assertEqual(r.returncode, 76, r.stderr)
        self.assert_no_run_dirs()

    def test_symlinked_bundle_is_refused(self):
        c = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): pass
        """)
        real = self.bundle(c, name="real")
        (self.handoff / f"{c}.bundle").symlink_to(real)
        r = self.run_script(c)
        self.assertEqual(r.returncode, 76, r.stderr)

    def test_commit_not_in_bundle(self):
        c = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): pass
        """)
        other = "f" * 40
        shutil.copy(self.bundle(c), self.handoff / f"{other}.bundle")
        r = self.run_script(other)
        self.assertEqual(r.returncode, 76, r.stderr)
        self.assert_no_run_dirs()

    def hold_lock(self, *extra):
        holder = subprocess.Popen(["python3", "-c", HOLD, str(self.lock), *extra], stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.stdout.close)
        self.assertEqual(holder.stdout.readline().strip(), "ready")
        return holder

    def test_lock_held_by_another_run_means_busy(self):
        c = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): pass
        """)
        self.bundle(c)
        holder = self.hold_lock()  # not something the reap step stops
        try:
            r = self.run_script(c)
            self.assertEqual(r.returncode, 75, r.stderr)
        finally:
            holder.kill()
            holder.wait()

    def test_leftover_lock_holder_is_stopped_first(self):
        c = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): pass
        """)
        self.bundle(c)
        holder = self.hold_lock(MARK)  # a process left behind by an earlier test
        try:
            r = self.run_script(c)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertIsNotNone(holder.wait(timeout=5))
        finally:
            if holder.poll() is None:
                holder.kill()
                holder.wait()

    def test_unremovable_leftovers_do_not_wedge_the_runner(self):
        c = self.commit_tests("""
            import os, unittest
            class T(unittest.TestCase):
                def test_lock_myself_out(self):
                    d = os.path.join(os.environ["TMPDIR"], "locked")
                    os.makedirs(os.path.join(d, "inner"))
                    os.chmod(d, 0)
        """)
        self.bundle(c)
        r1 = self.run_script(c)
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        self.assert_no_run_dirs()
        r2 = self.run_script(c)
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)

    def test_time_limit(self):
        c = self.commit_tests("""
            import time, unittest
            class T(unittest.TestCase):
                def test_slow(self): time.sleep(30)
        """)
        self.bundle(c)
        r = self.run_script(c, env_extra={"TEST_TIMEOUT_OVERRIDE": "2"})
        self.assertIn(r.returncode, (124, 137), r.stderr + r.stdout)
        self.assert_no_run_dirs()

    def test_leftover_run_dirs_are_removed_first(self):
        stale = self.run_root / "run.stale123"
        (stale / "x").mkdir(parents=True)
        c = self.commit_tests("""
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): pass
        """)
        self.bundle(c)
        r = self.run_script(c)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(stale.exists())

    def test_check_needs_no_bundle_and_removes_the_work_directory(self):
        result = self.run_script("--check")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertNotIn("testing", result.stdout)
        self.assert_no_run_dirs()

    def test_inherited_descriptor_is_closed_before_verification(self):
        fd = os.open(self.tmp / "inherited", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            result = subprocess.run([str(self.script), "--check"], pass_fds=(fd,),
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        finally:
            os.close(fd)
        self.assert_no_run_dirs()

    def test_namespace_and_mount_omissions_fail_closed(self):
        original = self.script.read_text()
        for name in ("ipc", "pid", "net", "uts", "cgroup"):
            text = original.replace('return args\n', f'args.remove("--unshare-{name}")\n    return args\n')
            self.script.write_text(text)
            result = self.run_script("--check")
            with self.subTest(namespace=name):
                self.assertEqual(result.returncode, 78, result.stderr + result.stdout)
            self.assert_no_run_dirs()
        self.script.write_text(original.replace('"--remount-ro", "/", "--",', '"--",'))
        result = self.run_script("--check")
        self.assertEqual(result.returncode, 78, result.stderr + result.stdout)
        self.assert_no_run_dirs()

    def test_work_bind_replacements_are_rejected(self):
        original = self.script.read_text()
        wrong = self.tmp / "wrong-source"
        wrong.mkdir()
        for source, dest in (("src", "/work/src"), ("home", "/work/home"), ("tmp", "/tmp")):
            text = original.replace('return args\n',
                f'index = args.index({dest!r})\n    args[index - 1] = {str(wrong)!r}\n    return args\n')
            self.script.write_text(text)
            result = self.run_script("--check")
            with self.subTest(source=source):
                self.assertEqual(result.returncode, 78, result.stderr + result.stdout)
            self.assert_no_run_dirs()

    def test_detached_child_is_removed_on_timeout(self):
        tag = "optest-child-" + self.tmp.name
        c = self.commit_tests(f"""
            import signal, subprocess, sys, time, unittest
            class T(unittest.TestCase):
                def test_slow(self):
                    code = "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
                    subprocess.Popen([sys.executable, "-c", code, {tag!r}], start_new_session=True)
                    time.sleep(30)
        """)
        self.bundle(c)
        try:
            result = self.run_script(c, env_extra={"TEST_TIMEOUT_OVERRIDE": "2"})
            self.assertIn(result.returncode, (124, 137), result.stderr + result.stdout)
            left = subprocess.run(["pgrep", "-f", tag], capture_output=True, text=True)
            self.assertEqual(left.returncode, 1, left.stdout)
            self.assert_no_run_dirs()
        finally:
            subprocess.run(["pkill", "-9", "-f", tag], check=False)


class HomeModeChange(unittest.TestCase):
    """tasks/home.yml: only the others execute bit changes, and the ACL access of
    the existing traversing users is checked before and after.

    The assert expressions are evaluated with Jinja2 plus the two Ansible tests
    they use (search, match), against fixture stat and getfacl outputs.
    """

    UIDS = {"recovery-exec": "991", "incident-inspect": "992", "dev-investigate": "993"}

    @classmethod
    def setUpClass(cls):
        cls.tasks = yaml.safe_load((ROLE_DIR / "tasks" / "home.yml").read_text())
        cls.env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        cls.env.tests["search"] = lambda v, pat: re.search(pat, v) is not None
        cls.env.tests["match"] = lambda v, pat: re.match(pat, v) is not None
        cls.env.filters["bool"] = bool

    def task(self, name, tasks=None):
        for t in tasks if tasks is not None else self.tasks:
            if t["name"] == name:
                return t
            if "block" in t:
                found = [x for x in t["block"] + t.get("rescue", []) if x["name"] == name]
                if found:
                    return found[0]
        raise KeyError(name)

    def holds(self, task_name, ctx, item=None):
        conds = self.task(task_name)["ansible.builtin.assert"]["that"]
        if item is not None:
            ctx = dict(ctx, item=item)
        return all(self.env.from_string("{{ (" + c.strip() + ") | bool }}").render(**ctx) == "True" for c in conds)

    def acl(self, mask="--x", users=("991", "992", "993"), other="--x"):
        lines = ["user::rwx"] + [f"user:{u}:--x" for u in users] + ["group::---", f"mask::{mask}", f"other::{other}"]
        return {"stdout": "\n".join(lines), "stdout_lines": lines}

    def items(self):
        return [{"item": u, "ansible_facts": {"getent_passwd": {u: ["x", uid, "1"]}}} for u, uid in self.UIDS.items()]

    def stat(self, xoth, uid=1000, gid=1000, xgrp=True):
        return {"stat": {"exists": True, "isdir": True, "xoth": xoth, "uid": uid, "gid": gid,
                         "xgrp": xgrp, "rgrp": False, "wgrp": False, "mode": "0711" if xoth else "0710"}}

    def test_only_symbolic_others_execute_is_changed(self):
        block = next(t for t in self.tasks if "block" in t)
        changes = [x for x in block["block"] if "ansible.builtin.file" in x]
        self.assertEqual(len(changes), 1)
        f = changes[0]["ansible.builtin.file"]
        self.assertEqual(f["mode"], "o-x")
        for key in ("owner", "group", "recurse"):
            self.assertNotIn(key, f)
        self.assertIn("not ansible_check_mode", str(block["when"]))
        # nothing outside the block writes
        for t in self.tasks:
            if "block" not in t:
                self.assertFalse(any(k in t for k in ("ansible.builtin.file", "ansible.posix.acl")), t["name"])

    def test_rescue_restores_the_recorded_mode_and_fails(self):
        block = next(t for t in self.tasks if "block" in t)
        restore, stop = block["rescue"]
        self.assertEqual(restore["ansible.builtin.file"]["mode"], "{{ operator_test_runner_home_before.stat.mode }}")
        self.assertIn("ansible.builtin.fail", stop)

    def test_before_check_passes_when_all_users_have_effective_traverse(self):
        ctx = {"operator_test_runner_home_acl_before": self.acl(), "operator_test_runner_operator_home": "/h"}
        for it in self.items():
            self.assertTrue(self.holds("Fail unless every traversing user can enter Operator's home before the change", ctx, it))

    def test_before_check_fails_when_a_user_or_the_mask_lacks_x(self):
        name = "Fail unless every traversing user can enter Operator's home before the change"
        missing = {"operator_test_runner_home_acl_before": self.acl(users=("991", "992")), "operator_test_runner_operator_home": "/h"}
        self.assertFalse(self.holds(name, missing, self.items()[2]))
        masked = {"operator_test_runner_home_acl_before": self.acl(mask="---"), "operator_test_runner_operator_home": "/h"}
        self.assertFalse(self.holds(name, masked, self.items()[0]))

    def after_ctx(self, **over):
        ctx = {
            "operator_test_runner_operator_home": "/h",
            "operator_test_runner_home_before": self.stat(True),
            "operator_test_runner_home_after": self.stat(False),
            "operator_test_runner_home_acl_before": self.acl(other="--x"),
            "operator_test_runner_home_acl_after": self.acl(other="---"),
        }
        ctx.update(over)
        return ctx

    def test_after_check_passes_for_711_to_710(self):
        self.assertTrue(self.holds("Fail unless only the others execute bit changed", self.after_ctx()))
        for it in self.items():
            self.assertTrue(self.holds("Fail unless every traversing user can still enter Operator's home", self.after_ctx(), it))

    def test_after_check_fails_on_any_other_change(self):
        name = "Fail unless only the others execute bit changed"
        self.assertFalse(self.holds(name, self.after_ctx(operator_test_runner_home_after=self.stat(True))))
        self.assertFalse(self.holds(name, self.after_ctx(operator_test_runner_home_after=self.stat(False, uid=0))))
        self.assertFalse(self.holds(name, self.after_ctx(operator_test_runner_home_after=self.stat(False, xgrp=False))))
        self.assertFalse(self.holds(name, self.after_ctx(operator_test_runner_home_acl_after=self.acl(mask="---", other="---"))))
        self.assertFalse(self.holds(name, self.after_ctx(operator_test_runner_home_acl_after=self.acl(users=("991", "992"), other="---"))))
        lost = self.after_ctx(operator_test_runner_home_acl_after=self.acl(mask="---", other="---"))
        self.assertFalse(self.holds("Fail unless every traversing user can still enter Operator's home", lost, self.items()[0]))

    def raw_acl(self, *lines):
        return {"stdout": "\n".join(lines), "stdout_lines": list(lines)}

    def test_effective_comments_and_default_entries_cannot_satisfy_the_checks(self):
        name = "Fail unless every traversing user can enter Operator's home before the change"
        item = self.items()[0]  # uid 991
        cases = [
            # entry present but masked out: the mask check fails
            self.raw_acl("user::rwx", "user:991:rwx\t#effective:---", "group::---", "mask::---", "other::--x"),
            # only a default entry for the user: no real entry
            self.raw_acl("user::rwx", "group::---", "mask::--x", "other::--x", "default:user:991:--x"),
            # default mask has x, the real mask does not
            self.raw_acl("user::rwx", "user:991:--x\t#effective:---", "group::---", "mask::---", "other::--x",
                         "default:mask::--x"),
            # a uid that merely starts with the same digits
            self.raw_acl("user::rwx", "user:9910:--x", "group::---", "mask::--x", "other::--x"),
        ]
        for acl in cases:
            ctx = {"operator_test_runner_home_acl_before": acl, "operator_test_runner_operator_home": "/h"}
            self.assertFalse(self.holds(name, ctx, item), acl["stdout"])

    @unittest.skipUnless(shutil.which("setfacl") and shutil.which("getfacl"), "needs setfacl/getfacl")
    def test_real_chmod_of_others_execute_keeps_acl_and_mask(self):
        uid = os.getuid()
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o711)
            probe = subprocess.run(["setfacl", "-m", f"u:{uid + 1}:--x", d], capture_output=True, text=True)
            if probe.returncode:
                self.skipTest("ACL fixture cannot be created: " + probe.stderr.strip())
            os.chmod(d, 0o711)  # mask --x, others --x
            before = subprocess.run(["getfacl", "--omit-header", "--absolute-names", "--numeric", d],
                                    check=True, capture_output=True, text=True).stdout.splitlines()
            mode = os.stat(d).st_mode
            os.chmod(d, mode & ~0o001)  # what `mode: o-x` does: clear only others execute
            after = subprocess.run(["getfacl", "--omit-header", "--absolute-names", "--numeric", d],
                                   check=True, capture_output=True, text=True).stdout.splitlines()
            self.assertEqual(oct(os.stat(d).st_mode & 0o777), "0o710")
            self.assertIn("mask::--x", after)
            self.assertIn(f"user:{uid + 1}:--x", after)
            strip = lambda ls: [l for l in ls if not l.startswith("other::")]
            self.assertEqual(strip(before), strip(after))

    def test_traverse_users_listed(self):
        self.assertEqual(set(DEFAULTS["operator_test_runner_home_traverse_users"]), set(self.UIDS))

    def test_home_change_runs_first_and_the_final_check_stays(self):
        names = [t["name"] for t in yaml.safe_load((ROLE_DIR / "tasks" / "main.yml").read_text())]
        self.assertEqual(names[0], "Close Operator's home to other users (others execute bit only)")
        self.assertIn("Assert Operator's home has no execute bit for others", names)

    def test_rollback_mentions_restoring_the_home_mode(self):
        self.assertIn("chmod o+x /home/yoshi", PLAYBOOK.read_text())


class ScriptSyntax(unittest.TestCase):
    def test_python_syntax(self):
        for path in (SCRIPT, INSIDE):
            compile(path.read_text(), str(path), "exec")


class DeploymentIsolation(unittest.TestCase):
    def setUp(self):
        self.tasks = yaml.safe_load((ROLE_DIR / "tasks" / "main.yml").read_text())

    def test_package_and_verifier_are_deployed(self):
        apt = next(t["ansible.builtin.apt"] for t in self.tasks if "ansible.builtin.apt" in t)
        self.assertIn("bubblewrap", apt["name"])
        deploy = next(t["ansible.builtin.copy"] for t in self.tasks
                      if t.get("ansible.builtin.copy", {}).get("src") == "operator-test-inside")
        self.assertEqual(deploy, {"src": "operator-test-inside", "dest": "{{ operator_test_runner_inside_script }}",
                                  "owner": "root", "group": "root", "mode": "0755"})
        self.assertEqual(str(RUN.INSIDE), DEFAULTS["operator_test_runner_inside_script"])

    def test_final_check_has_no_change_and_is_gated(self):
        check = self.tasks[-1]
        self.assertEqual(check["name"], "Verify isolation as the test user")
        self.assertEqual(check["ansible.builtin.command"]["argv"], [
            "/usr/sbin/runuser", "--user", "{{ operator_test_runner_user }}", "--group",
            "{{ operator_test_runner_user }}", "--", "{{ operator_test_runner_script }}", "--check"])
        self.assertIs(check["changed_when"], False)
        self.assertIn("not ansible_check_mode", check["when"])
        self.assertNotIn("failed_when", check)

    def test_repeated_setup_preserves_lock_times(self):
        lock = next(t["ansible.builtin.file"] for t in self.tasks
                    if t.get("ansible.builtin.file", {}).get("path") == "{{ operator_test_runner_lock_file }}")
        self.assertEqual(lock["access_time"], "preserve")
        self.assertEqual(lock["modification_time"], "preserve")


class VerifierAllowlist(unittest.TestCase):
    def mount_fixture(self, phase="test"):
        readonly = {"/", "/usr", "/usr/local", "/etc/alternatives", "/etc/passwd", "/dev", "/work/inside"}
        if phase == "clone":
            readonly.add("/work/in.bundle")
        writable = {"/proc", "/dev/pts", "/dev/shm", "/work/src", "/work/home", "/tmp"}
        fs = {"/": "tmpfs", "/usr/local": "tmpfs", "/proc": "proc", "/dev": "tmpfs",
              "/dev/pts": "devpts", "/dev/shm": "tmpfs"}
        mounts = {p: ({"ro" if p in readonly else "rw"}, fs.get(p, "ext4")) for p in readonly | writable}
        for name in ("null", "zero", "full", "random", "urandom", "tty"):
            mounts["/dev/" + name] = ({"rw"}, "tmpfs")
        return mounts

    def mounts_hold(self, mounts, phase="test", size=67108864):
        lines = [f"{i + 1} 0 0:1 / {p} {','.join(opts)} - {fs} none rw"
                 for i, (p, (opts, fs)) in enumerate(mounts.items())]
        with mock.patch.object(VERIFY.pathlib.Path, "read_text", return_value="\n".join(lines)), \
                mock.patch.object(VERIFY.os, "statvfs", return_value=mock.Mock(f_blocks=size // 4096, f_frsize=4096)):
            VERIFY.check_mounts(phase)

    def test_mount_fixture_and_clone_only_bundle(self):
        self.mounts_hold(self.mount_fixture())
        self.mounts_hold(self.mount_fixture("clone"), "clone")
        with self.assertRaises(VERIFY.IsolationError):
            self.mounts_hold(self.mount_fixture("clone"))
        with self.assertRaises(VERIFY.IsolationError):
            self.mounts_hold(self.mount_fixture(), "clone")

    def test_each_required_mount_and_mode_is_checked(self):
        original = self.mount_fixture()
        for path, (opts, fs) in original.items():
            with self.subTest(path=path):
                missing = copy.deepcopy(original)
                del missing[path]
                with self.assertRaises(VERIFY.IsolationError):
                    self.mounts_hold(missing)
                if path in {"/dev/" + name for name in ("null", "zero", "full", "random", "urandom", "tty")}:
                    continue
                wrong = copy.deepcopy(original)
                wrong[path] = ({"rw" if "ro" in opts else "ro"}, fs)
                with self.assertRaises(VERIFY.IsolationError):
                    self.mounts_hold(wrong)
        extra = copy.deepcopy(original)
        extra["/extra"] = ({"ro"}, "tmpfs")
        with self.assertRaises(VERIFY.IsolationError):
            self.mounts_hold(extra)

    def test_filesystems_and_shared_memory_size_are_checked(self):
        original = self.mount_fixture()
        for path in ("/", "/usr/local", "/proc", "/dev", "/dev/pts", "/dev/shm"):
            with self.subTest(path=path):
                wrong = copy.deepcopy(original)
                wrong[path] = (wrong[path][0], "other")
                with self.assertRaises(VERIFY.IsolationError):
                    self.mounts_hold(wrong)
        with self.assertRaises(VERIFY.IsolationError):
            self.mounts_hold(original, size=134217728)

    def test_fixed_proc_covers_are_readonly_and_allowlisted(self):
        for path in ("/proc/sys", "/proc/sysrq-trigger", "/proc/irq", "/proc/bus"):
            mounts = self.mount_fixture()
            mounts[path] = ({"ro"}, "proc")
            self.mounts_hold(mounts)
            mounts[path] = ({"rw"}, "proc")
            with self.subTest(path=path), self.assertRaises(VERIFY.IsolationError):
                self.mounts_hold(mounts)
            mounts[path] = ({"ro"}, "tmpfs")
            with self.assertRaises(VERIFY.IsolationError):
                self.mounts_hold(mounts)

    def test_stacked_mounts_are_rejected(self):
        line = "1 0 0:1 / / ro - tmpfs none rw\n"
        with mock.patch.object(VERIFY.pathlib.Path, "read_text", return_value=line * 2):
            with self.assertRaises(VERIFY.IsolationError):
                VERIFY.read_mounts()

    def layout_fixture(self, phase="test"):
        return {"/": {"usr", "bin", "sbin", "lib", "lib64", "etc", "proc", "dev", "work", "tmp"},
                "/usr/local": set(), "/etc": {"alternatives", "passwd"},
                "/work": {"src", "home", "inside"} | ({"in.bundle"} if phase == "clone" else set()),
                "/dev": {"null", "zero", "full", "random", "urandom", "tty", "fd", "stdin", "stdout",
                         "stderr", "ptmx", "pts", "shm", "core"}, "/dev/pts": {"ptmx"}}

    def layout_holds(self, layout, phase="test", bad_link=None, bad_device=None, cwd="/work/src"):
        links = {"/bin": "usr/bin", "/sbin": "usr/sbin", "/lib": "usr/lib", "/lib64": "usr/lib64",
                 "/dev/core": "/proc/kcore", "/dev/fd": "/proc/self/fd", "/dev/stdin": "/proc/self/fd/0",
                 "/dev/stdout": "/proc/self/fd/1", "/dev/stderr": "/proc/self/fd/2", "/dev/ptmx": "pts/ptmx"}
        numbers = {"null": (1, 3), "zero": (1, 5), "full": (1, 7), "random": (1, 8),
                   "urandom": (1, 9), "tty": (5, 0)}
        if bad_link:
            links[bad_link] = "unexpected"
        def device(path):
            return mock.Mock(st_mode=stat.S_IFCHR,
                             st_rdev=os.makedev(*(numbers[path.rsplit("/", 1)[1]] if path != bad_device else (0, 0))))
        with mock.patch.object(VERIFY.os, "listdir", side_effect=lambda p: list(layout[p])), \
                mock.patch.object(VERIFY.os, "readlink", side_effect=links.__getitem__), \
                mock.patch.object(VERIFY.os, "stat", side_effect=device), \
                mock.patch.object(VERIFY.os, "getcwd", return_value=cwd):
            VERIFY.check_layout(phase)

    def test_directory_allowlists_reject_every_addition_and_omission(self):
        layout = self.layout_fixture()
        self.layout_holds(layout)
        self.layout_holds(self.layout_fixture("clone"), "clone")
        for path, names in layout.items():
            for name in names | {"extra"}:
                wrong = copy.deepcopy(layout)
                wrong[path].symmetric_difference_update({name})
                with self.subTest(path=path, name=name), self.assertRaises(VERIFY.IsolationError):
                    self.layout_holds(wrong)
        with self.assertRaises(VERIFY.IsolationError):
            self.layout_holds(layout, cwd="/")

    def test_links_and_device_identities_are_checked(self):
        for path in ("/bin", "/sbin", "/lib", "/lib64", "/dev/core", "/dev/fd", "/dev/stdin", "/dev/stdout",
                     "/dev/stderr", "/dev/ptmx"):
            with self.subTest(link=path), self.assertRaises(VERIFY.IsolationError):
                self.layout_holds(self.layout_fixture(), bad_link=path)
        for name in ("null", "zero", "full", "random", "urandom", "tty"):
            with self.subTest(device=name), self.assertRaises(VERIFY.IsolationError):
                self.layout_holds(self.layout_fixture(), bad_device="/dev/" + name)

    def test_each_namespace_must_differ_and_proc_must_match(self):
        outer = ["outside:" + name for name in RUN.NAMESPACES]
        inner = {f"/proc/self/ns/{n}": "inside:" + n for n in RUN.NAMESPACES}
        inner["/proc/1/ns/pid"] = inner["/proc/self/ns/pid"]
        with mock.patch.object(VERIFY, "probe_user_namespace", return_value=0) as probe, \
                mock.patch.object(VERIFY.os, "readlink", side_effect=inner.__getitem__):
            VERIFY.check_namespaces(outer)
            for index, name in enumerate(RUN.NAMESPACES):
                wrong = outer.copy()
                wrong[index] = inner[f"/proc/self/ns/{name}"]
                with self.subTest(namespace=name), self.assertRaises(VERIFY.IsolationError):
                    VERIFY.check_namespaces(wrong)
            inner["/proc/1/ns/pid"] = "different"
            with self.assertRaises(VERIFY.IsolationError):
                VERIFY.check_namespaces(outer)
            inner["/proc/1/ns/pid"] = inner["/proc/self/ns/pid"]
            probe.return_value = 78
            with self.assertRaises(VERIFY.IsolationError):
                VERIFY.check_namespaces(outer)

    def test_uid_gid_groups_capabilities_no_new_privs_and_limits(self):
        status = {"NoNewPrivs": "1", "CapInh": "0", "CapPrm": "0", "CapEff": "0", "CapBnd": "0", "CapAmb": "0"}
        limits = {resource.RLIMIT_AS: (2147483648,) * 2, resource.RLIMIT_CPU: (900,) * 2,
                  resource.RLIMIT_NPROC: (256,) * 2, resource.RLIMIT_FSIZE: (1073741824,) * 2}
        with mock.patch.object(VERIFY.os, "getresuid", return_value=(991,) * 3) as uid, \
                mock.patch.object(VERIFY.os, "getresgid", return_value=(992,) * 3) as gid, \
                mock.patch.object(VERIFY.os, "getgroups", return_value=[992]) as groups, \
                mock.patch.object(VERIFY.pathlib.Path, "read_text", side_effect=lambda: "\n".join(f"{k}: {v}" for k, v in status.items())), \
                mock.patch.object(VERIFY.resource, "getrlimit", side_effect=limits.__getitem__):
            VERIFY.check_privileges(991, 992)
            for key, value in list(status.items()):
                status[key] = "0" if key == "NoNewPrivs" else "1"
                with self.subTest(field=key), self.assertRaises(VERIFY.IsolationError):
                    VERIFY.check_privileges(991, 992)
                status[key] = value
            for method, value, good in ((uid, (991, 0, 991), (991,) * 3),
                                        (gid, (992, 0, 992), (992,) * 3), (groups, [992, 993], [992])):
                method.return_value = value
                with self.assertRaises(VERIFY.IsolationError):
                    VERIFY.check_privileges(991, 992)
                method.return_value = good
            for key, value in list(limits.items()):
                limits[key] = (value[0], resource.RLIM_INFINITY)
                with self.subTest(limit=key), self.assertRaises(VERIFY.IsolationError):
                    VERIFY.check_privileges(991, 992)
                limits[key] = value

    def test_fd_allowlist_types_directions_and_session(self):
        stats = {0: mock.Mock(st_mode=stat.S_IFCHR, st_rdev=os.makedev(1, 3)),
                 **{n: mock.Mock(st_mode=stat.S_IFIFO) for n in (1, 2, 8)}}
        with mock.patch.object(VERIFY, "open_fds", return_value={0, 1, 2, 8}) as fds, \
                mock.patch.object(VERIFY.os, "fstat", side_effect=stats.__getitem__), \
                mock.patch.object(VERIFY.fcntl, "fcntl", return_value=os.O_WRONLY) as direction, \
                mock.patch.object(VERIFY.os, "isatty", return_value=False) as tty, \
                mock.patch.object(VERIFY.os, "getsid", return_value=1) as session:
            VERIFY.check_fds(8)
            fds.return_value = {0, 1, 2, 8, 9}
            with self.assertRaises(VERIFY.IsolationError):
                VERIFY.check_fds(8)
            fds.return_value = {0, 1, 2, 8}
            for fd in (0, 1, 2, 8):
                previous = stats[fd]
                stats[fd] = mock.Mock(st_mode=stat.S_IFREG, st_rdev=0)
                with self.subTest(fd=fd), self.assertRaises(VERIFY.IsolationError):
                    VERIFY.check_fds(8)
                stats[fd] = previous
            for item, wrong, good in ((direction, os.O_RDONLY, os.O_WRONLY), (tty, True, False),
                                      (session, 0, 1)):
                item.return_value = wrong
                with self.assertRaises(VERIFY.IsolationError):
                    VERIFY.check_fds(8)
                item.return_value = good

    def test_environment_and_passwd_fail_before_exec(self):
        argv = [str(INSIDE), "check", "-", "991", "992", "8", *("outer" for _ in range(7)), "{}"]
        passwd = "operator-test:x:991:992::/work/home:/usr/sbin/nologin\n"
        with mock.patch.object(VERIFY.sys, "argv", argv), mock.patch.dict(os.environ, VERIFY.ENVIRONMENT, clear=True), \
                mock.patch.object(VERIFY.pathlib.Path, "read_text", return_value=passwd) as text, \
                mock.patch.object(VERIFY, "check_layout", side_effect=VERIFY.IsolationError("stop")), \
                mock.patch.object(VERIFY.os, "execve") as execute:
            os.environ["EXTRA"] = "1"
            self.assertEqual(VERIFY.main(), 78)
            execute.assert_not_called()
            del os.environ["EXTRA"]
            text.return_value = passwd + passwd
            self.assertEqual(VERIFY.main(), 78)
            execute.assert_not_called()

    def test_every_verifier_failure_stops_exec_and_success_closes_the_pipe(self):
        argv = [str(INSIDE), "test", GOOD, "991", "992", "8", *("outer" for _ in range(7)), "{}"]
        names = ("check_layout", "check_mounts", "check_namespaces", "check_sources", "check_privileges", "check_fds")
        from contextlib import ExitStack
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(VERIFY.sys, "argv", argv))
            stack.enter_context(mock.patch.dict(os.environ, VERIFY.ENVIRONMENT, clear=True))
            stack.enter_context(mock.patch.object(VERIFY.pathlib.Path, "read_text",
                                                  return_value="operator-test:x:991:992::/work/home:/usr/sbin/nologin\n"))
            checks = [stack.enter_context(mock.patch.object(VERIFY, name)) for name in names]
            execute = stack.enter_context(mock.patch.object(VERIFY.os, "execve"))
            write = stack.enter_context(mock.patch.object(VERIFY.os, "write"))
            close = stack.enter_context(mock.patch.object(VERIFY.os, "close"))
            fds = stack.enter_context(mock.patch.object(VERIFY, "open_fds", return_value={0, 1, 2}))
            for name, check in zip(names, checks):
                check.side_effect = VERIFY.IsolationError(name)
                self.assertEqual(VERIFY.main(), 78)
                execute.assert_not_called()
                check.side_effect = None
            fds.return_value = {0, 1, 2, 9}
            self.assertEqual(VERIFY.main(), 78)
            execute.assert_not_called()
            fds.return_value = {0, 1, 2}
            VERIFY.main()
            write.assert_called_with(8, b"ready\n")
            close.assert_called_with(8)
            execute.assert_called_once()
            self.assertIn("pytest", execute.call_args.args[1])


class RegressionChecks(unittest.TestCase):
    def test_preflight_skips_only_namespace_unavailability(self):
        with mock.patch.object(shutil, "which", return_value="/usr/bin/bwrap"), \
                mock.patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            check_bwrap_available()
            args = run.call_args.args[0]
            for dest in ("/lib", "/lib64"):
                index = args.index(dest)
                self.assertEqual(args[index - 2:index], ["--symlink", "usr" + dest])
            for error in ("bwrap: execvp /usr/bin/true: No such file or directory",
                          "bwrap: Unknown option --invalid", "bwrap: Creating new namespace failed: Invalid argument"):
                run.return_value = subprocess.CompletedProcess([], 1, "", error)
                with self.subTest(error=error), self.assertRaises(AssertionError):
                    check_bwrap_available()
            run.return_value = subprocess.CompletedProcess([], 1, "", "bwrap: Creating new namespace failed: Operation not permitted")
            with self.assertRaises(unittest.SkipTest):
                check_bwrap_available()

    def test_native_namespace_probe_leaves_no_descriptors(self):
        code = r'''import os, runpy, sys
from unittest import mock
v = runpy.run_path(sys.argv[1])
fd = int(sys.argv[2])
expected = {0, 1, 2, fd}
assert v['open_fds']() == expected
for _ in range(3):
    assert v['probe_user_namespace']() in (0, 78)
    assert v['open_fds']() == expected
# Namespace observations are synthetic; the native probe and fd checks run for real.
links = {f'/proc/self/ns/{n}': 'inside:' + n for n in v['NAMESPACES']}
links['/proc/1/ns/pid'] = links['/proc/self/ns/pid']
with mock.patch.object(os, 'readlink', side_effect=links.__getitem__):
    try:
        v['check_namespaces'](['outside'] * 7)
    except v['IsolationError'] as exc:
        assert str(exc) == 'nested user namespaces'
        assert v['probe_user_namespace']() == 78
assert v['open_fds']() == expected
with mock.patch.object(os, 'getsid', return_value=1):
    v['check_fds'](fd)
os.close(fd)
assert v['open_fds']() == {0, 1, 2}
'''
        read_fd, write_fd = os.pipe()
        try:
            result = subprocess.run(["/usr/bin/python3", "-I", "-c", code, str(INSIDE), str(write_fd)],
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    pass_fds=(write_fd,), timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_native_probe_accepts_only_expected_denials(self):
        with mock.patch.object(VERIFY.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertEqual(VERIFY.probe_user_namespace(), 0)
            code = run.call_args.args[0][-1]
        for result, error, expected in ((-1, errno.EPERM, 0), (-1, errno.ENOSPC, 0),
                                        (-1, errno.EUSERS, 0), (0, 0, 78), (-1, errno.ENOSYS, 78)):
            prefix = ("import sys, types; sys.modules['ctypes'] = types.SimpleNamespace("
                      f"CDLL=lambda *a, **kw: types.SimpleNamespace(unshare=lambda flag: {result}), "
                      f"get_errno=lambda: {error}); ")
            child = subprocess.run(["/usr/bin/python3", "-I", "-c", prefix + code],
                                   capture_output=True, text=True, timeout=10)
            with self.subTest(result=result, error=error):
                self.assertEqual(child.returncode, expected, child.stderr)

    def test_cleanup_fixture_releases_leftover_lock_without_isolation(self):
        fixture = RunnerScript("test_leftover_lock_holder_is_stopped_first")
        fixture.setUp()
        try:
            module = load_script(fixture.script)
            holder = fixture.hold_lock(MARK)
            try:
                with mock.patch.object(module, "run_sandbox", return_value=0):
                    self.assertEqual(module.execute("--check"), 0)
                self.assertEqual(holder.wait(timeout=5), -9)
                fixture.assert_no_run_dirs()
            finally:
                if holder.poll() is None:
                    holder.kill()
                holder.wait()
        finally:
            fixture.doCleanups()
            fixture.tearDown()

    def test_failure_codes_have_one_line_reasons(self):
        with mock.patch.object(RUN.sys, "argv", [str(SCRIPT), GOOD]), \
                mock.patch.object(RUN.pwd, "getpwuid", return_value=mock.Mock(pw_name="different")), \
                mock.patch.object(RUN.sys, "stderr", new_callable=io.StringIO) as err:
            self.assertEqual(RUN.main(), 2)
            self.assertEqual(len(err.getvalue().splitlines()), 1)
            self.assertIn("must run as", err.getvalue())
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(RUN, "RUN_ROOT", pathlib.Path(tmp)), \
                mock.patch.object(RUN, "HANDOFF_DIR", pathlib.Path(tmp)), \
                mock.patch.object(RUN, "LOCK_FILE", pathlib.Path(tmp) / "lock"), \
                mock.patch.object(RUN, "reap_others"), \
                mock.patch.object(RUN.sys, "stderr", new_callable=io.StringIO) as err:
            self.assertEqual(RUN.execute(GOOD), 76)
            self.assertEqual(len(err.getvalue().splitlines()), 1)
            self.assertIn("bundle", err.getvalue())
            err.seek(0)
            err.truncate()
            import fcntl
            with RUN.LOCK_FILE.open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(RUN.execute('--check'), 75)
            self.assertEqual(len(err.getvalue().splitlines()), 1)
            self.assertIn("another run", err.getvalue())
        with mock.patch.object(VERIFY.subprocess, "run", return_value=mock.Mock(returncode=0)), \
                mock.patch.object(VERIFY.subprocess, "check_output", return_value="f" * 40), \
                mock.patch.object(VERIFY.sys, "stderr", new_callable=io.StringIO) as err:
            self.assertEqual(VERIFY.clone(GOOD), 77)
            self.assertEqual(len(err.getvalue().splitlines()), 1)
            self.assertIn("expected", err.getvalue())


class OutputRelay(unittest.TestCase):
    """A slow or shared reader changes neither the caller's file nor the result."""

    def piped(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        stream = os.fdopen(write_fd, "w")
        self.addCleanup(stream.close)
        return read_fd, stream

    def test_blocking_mode_of_the_caller_is_restored(self):
        read_fd, stream = self.piped()
        with mock.patch.object(RUN.sys, "stdout", stream):
            RUN.emit("line")
        self.assertTrue(os.get_blocking(stream.fileno()))
        self.assertEqual(os.read(read_fd, 100), b"line\n")

    def test_message_waits_for_a_late_reader(self):
        read_fd, stream = self.piped()
        os.set_blocking(stream.fileno(), False)
        filled = 0
        try:
            while True:
                filled += os.write(stream.fileno(), b"x" * 4096)
        except BlockingIOError:
            pass
        os.set_blocking(stream.fileno(), True)
        got = bytearray()

        def drain():
            RUN.time.sleep(0.5)
            while len(got) < filled + 5:
                got.extend(os.read(read_fd, 65536))
        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        with mock.patch.object(RUN.sys, "stdout", stream):
            RUN.emit("line")
        reader.join(5)
        self.assertTrue(got.endswith(b"xline\n"))

    def test_finished_run_keeps_its_code_when_the_reader_is_late(self):
        # The child reports readiness, writes, and ends in time; relaying alone outlasts the deadline.
        code = "import os,sys; os.write(int(sys.argv[1]), b'ready\\n'); os.write(1, b'x'); sys.exit(5)"
        late = lambda data, fd, deadline: RUN.time.sleep(1.2)
        with mock.patch.object(RUN, "sandbox_args",
                               side_effect=lambda w, p, c, fd: ["/usr/bin/python3", "-c", code, str(fd)]), \
                mock.patch.object(RUN, "TEST_TIMEOUT", 1), mock.patch.object(RUN, "KILL_AFTER", 0), \
                mock.patch.object(RUN, "relay", side_effect=late):
            self.assertEqual(RUN.run_sandbox(pathlib.Path("/tmp"), "test", GOOD), 5)


class RunnerLocal(unittest.TestCase):
    def test_arguments_and_user_are_checked_before_cleanup(self):
        with mock.patch.object(RUN, "execute") as execute:
            for args in ([], [GOOD.upper()], [GOOD[:-1]], [GOOD, GOOD], ["../x"]):
                with mock.patch.object(RUN.sys, "argv", [str(SCRIPT), *args]):
                    self.assertEqual(RUN.main(), 2)
            with mock.patch.object(RUN.sys, "argv", [str(SCRIPT), GOOD]), \
                    mock.patch.object(RUN.pwd, "getpwuid", return_value=mock.Mock(pw_name="another")):
                self.assertEqual(RUN.main(), 2)
            execute.assert_not_called()

    def test_check_uses_the_same_lock_cleanup_and_launch(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(RUN, "RUN_ROOT", pathlib.Path(tmp)), \
                mock.patch.object(RUN, "LOCK_FILE", pathlib.Path(tmp) / "lock"), \
                mock.patch.object(RUN, "reap_others") as reap, \
                mock.patch.object(RUN, "run_sandbox", return_value=0) as launch:
            self.assertEqual(RUN.execute("--check"), 0)
            self.assertEqual(launch.call_args.args[1:], ("check", "-"))
            self.assertEqual(reap.call_count, 2)
            self.assertEqual(list(pathlib.Path(tmp).glob("run.*")), [])
            launch.return_value = 78
            self.assertEqual(RUN.execute("--check"), 78)
            self.assertEqual(list(pathlib.Path(tmp).glob("run.*")), [])

    def test_missing_or_failed_bwrap_returns_78_and_closes_private_fds(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            before = VERIFY.open_fds()
            with mock.patch.object(RUN.subprocess, "Popen", side_effect=FileNotFoundError("bwrap")):
                self.assertEqual(RUN.run_sandbox(work, "check", "-"), 78)
            self.assertEqual(VERIFY.open_fds(), before)
            # An untrusted phase never starts in this fixture; no readiness signal is emitted.
            with mock.patch.object(RUN, "sandbox_args", return_value=["/usr/bin/false"]):
                self.assertEqual(RUN.run_sandbox(work, "check", "-"), 78)
            self.assertEqual(VERIFY.open_fds(), before)

    def test_ready_phase_exit_codes_output_and_fd_closure(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            def fixture(_work, _phase, _commit, ready):
                code = (f"import os,sys; os.write({ready}, b'ready\\n'); os.close({ready}); "
                        "print('phase output'); print('phase error', file=sys.stderr); sys.exit(76)")
                return ["/usr/bin/python3", "-I", "-c", code]
            before = VERIFY.open_fds()
            with mock.patch.object(RUN, "sandbox_args", side_effect=fixture):
                self.assertEqual(RUN.run_sandbox(work, "check", "-"), 76)
            self.assertEqual(VERIFY.open_fds(), before)

    def test_bundle_and_lock_failures_leave_no_work_directory(self):
        import fcntl
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(RUN, "RUN_ROOT", pathlib.Path(tmp)), \
                mock.patch.object(RUN, "HANDOFF_DIR", pathlib.Path(tmp)), \
                mock.patch.object(RUN, "LOCK_FILE", pathlib.Path(tmp) / "lock"), \
                mock.patch.object(RUN, "reap_others"):
            root = pathlib.Path(tmp)
            self.assertEqual(RUN.execute(GOOD), 76)
            (root / f"{GOOD}.bundle").symlink_to(root / "missing")
            self.assertEqual(RUN.execute(GOOD), 76)
            with (root / "lock").open("w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(RUN.execute("--check"), 75)
            self.assertEqual(list(root.glob("run.*")), [])

    def test_clone_failure_codes_are_preserved(self):
        with mock.patch.object(VERIFY.subprocess, "run", return_value=mock.Mock(returncode=1)):
            self.assertEqual(VERIFY.clone(GOOD), 76)
        with mock.patch.object(VERIFY.subprocess, "run", return_value=mock.Mock(returncode=0)), \
                mock.patch.object(VERIFY.subprocess, "check_output", return_value="f" * 40):
            self.assertEqual(VERIFY.clone(GOOD), 77)

    def test_launch_arguments_are_fixed_and_bundle_is_clone_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("src", "home", "tmp"):
                pathlib.Path(tmp, name).mkdir()
            for phase in ("check", "clone", "test"):
                args = RUN.sandbox_args(pathlib.Path(tmp), phase, GOOD, 8)
                for flag in ("--unshare-user", "--unshare-ipc", "--unshare-pid", "--unshare-net", "--unshare-uts",
                             "--unshare-cgroup", "--disable-userns", "--assert-userns-disabled", "--new-session",
                             "--die-with-parent", "--clearenv", "--cap-drop"):
                    self.assertIn(flag, args)
                self.assertEqual("/work/in.bundle" in args, phase == "clone")
                self.assertEqual(args[args.index("--cap-drop") + 1], "ALL")
                identities = json.loads(args[-1])
                for dest, source in (("/usr", pathlib.Path('/usr')), ("/etc/alternatives", pathlib.Path('/etc/alternatives')),
                                     ("/work/src", pathlib.Path(tmp, 'src')), ("/work/home", pathlib.Path(tmp, 'home')),
                                     ("/tmp", pathlib.Path(tmp, 'tmp'))):
                    info = source.stat()
                    self.assertEqual(identities[dest], [info.st_dev, info.st_ino])
            self.assertEqual(RUN.ENVIRONMENT, VERIFY.ENVIRONMENT)
            self.assertNotIn("/usr/local/bin", RUN.SAFE_PATH)


    def test_deadline_is_outside_the_phase(self):
        def fixture(_work, _phase, _commit, ready):
            code = f"import os,time; os.write({ready}, b'ready\\n'); os.close({ready}); time.sleep(30)"
            return ["/usr/bin/python3", "-I", "-c", code]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(RUN, "TEST_TIMEOUT", 0.2), \
                mock.patch.object(RUN, "KILL_AFTER", 0.1), \
                mock.patch.object(RUN, "sandbox_args", side_effect=fixture):
            self.assertEqual(RUN.run_sandbox(pathlib.Path(tmp), "check", "-"), 124)

    def test_existing_linux_user_is_idempotent(self):
        from ansible.modules.user import User
        user = User.__new__(User)
        for name in ("uid", "group", "expires", "inactive", "password_lock"):
            setattr(user, name, None)
        user.local = False
        user.groups = ""
        user.append = False
        user.password = "!"
        user.update_password = "always"
        user.comment = "test user"
        user.home = "/state"
        user.shell = "/usr/sbin/nologin"
        user.name = "fixture"
        user.module = mock.Mock()
        user.module.get_bin_path.return_value = "/usr/sbin/usermod"
        user.user_info = mock.Mock(return_value=("fixture", "!", 991, 991, "test user", "/state", user.shell))
        user.user_group_membership = mock.Mock(return_value=[])
        user._check_usermod_append = mock.Mock(return_value=True)
        user.execute_command = mock.Mock()
        self.assertEqual(user.modify_user_usermod(), (None, "", ""))
        user.execute_command.assert_not_called()

    def test_resource_limits_are_set_as_hard_and_soft(self):
        with mock.patch.object(RUN.resource, "setrlimit") as limits:
            RUN.set_limits()
            for kind, expected in VERIFY.LIMITS:
                self.assertIn(mock.call(kind, (expected, expected)), limits.call_args_list)


class SecondRevision(unittest.TestCase):
    def test_deep_restricted_and_linked_entries_are_removed(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(RUN, 'RUN_ROOT', pathlib.Path(tmp)):
            root = pathlib.Path(tmp)
            outside = root / 'keep'
            outside.mkdir()
            (outside / 'keep').write_text('keep')
            run = root / 'run.deep'
            run.mkdir()
            (run / 'link').symlink_to(outside, target_is_directory=True)
            (root / 'run.link').symlink_to(outside, target_is_directory=True)
            fd = os.open(run, os.O_RDONLY | os.O_DIRECTORY)
            try:
                for _ in range(3000):
                    os.mkdir('x', dir_fd=fd)
                    child = os.open('x', os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
                    os.fchmod(fd, 0)
                    os.close(fd)
                    fd = child
                os.fchmod(fd, 0)
            finally:
                os.close(fd)
            try:
                RUN.remove_run_dirs()
                self.assertEqual(list(root.glob('run.*')), [])
                self.assertEqual((outside / 'keep').read_text(), 'keep')
            finally:
                # Cleanup must also work if the implementation under test fails.
                subprocess.run(['chmod', '-R', 'u+rwx', str(run)], stderr=subprocess.DEVNULL)
                subprocess.run(['rm', '-rf', '--one-file-system', str(run)], check=True)

    def test_cleanup_stops_at_mount_boundary_and_blocks_start(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(RUN, 'RUN_ROOT', pathlib.Path(tmp)):
            run = pathlib.Path(tmp) / 'run.mount'
            run.mkdir()
            (run / 'keep').write_text('keep')
            root_mount = RUN.mount_id
            def observed(fd):
                if os.readlink(f'/proc/self/fd/{fd}').endswith('run.mount'):
                    return 'other mount'
                return root_mount(fd)
            with mock.patch.object(RUN, 'mount_id', side_effect=observed), self.assertRaises(RUN.CleanupError):
                RUN.remove_run_dirs()
            self.assertEqual((run / 'keep').read_text(), 'keep')
            with mock.patch.object(RUN, 'reap_others'), mock.patch.object(RUN, 'run_sandbox') as launch, \
                    mock.patch.object(RUN.os, 'unlink', side_effect=PermissionError('fixture')):
                with self.assertRaises(RUN.CleanupError):
                    RUN.execute('--check')
                launch.assert_not_called()
                with mock.patch.object(RUN.sys, 'argv', [str(SCRIPT), '--check']), \
                        mock.patch.object(RUN.pwd, 'getpwuid', return_value=mock.Mock(pw_name=RUN.RUNNER_USER)):
                    self.assertEqual(RUN.main(), 79)
                launch.assert_not_called()

    def test_source_identities_and_initial_contents_are_verified(self):
        paths = ('/work/src', '/work/home', '/tmp', '/usr', '/etc/alternatives')
        observations = {p: mock.Mock(st_mode=stat.S_IFDIR, st_dev=11, st_ino=i) for i, p in enumerate(paths)}
        expected = {p: [11, i] for i, p in enumerate(paths)}
        original_stat = os.stat
        def observe(path, *args, **kwargs):
            return observations[path] if path in observations else original_stat(path, *args, **kwargs)
        with mock.patch.object(VERIFY.os, 'stat', side_effect=observe), \
                mock.patch.object(VERIFY.os, 'listdir', return_value=[]) as listing:
            for phase in ('check', 'clone', 'test'):
                VERIFY.check_sources(phase, expected)
                for p in paths:
                    for field in (0, 1):
                        wrong = copy.deepcopy(expected)
                        wrong[p][field] += 100
                        with self.subTest(phase=phase, path=p, field=field), self.assertRaises(VERIFY.IsolationError):
                            VERIFY.check_sources(phase, wrong)
            for phase in ('check', 'clone'):
                for p in paths[:3]:
                    listing.side_effect = lambda path: ['entry'] if path == p else []
                    with self.subTest(phase=phase, nonempty=p), self.assertRaises(VERIFY.IsolationError):
                        VERIFY.check_sources(phase, expected)
            VERIFY.check_sources('test', expected)

    def test_closed_output_does_not_change_the_phase_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = pathlib.Path(tmp) / 'runner.py'
            text = SCRIPT.read_text()
            fixture = '''\ndef sandbox_args(work, phase, commit, ready_fd):
    code = f"import os,time,sys; os.write({ready_fd}, bytes([114,101,97,100,121,10])); os.close({ready_fd}); print('output'); time.sleep(0.05); sys.exit(23)"
    return ['/usr/bin/python3', '-I', '-c', code]
sys.exit(run_sandbox(pathlib.Path('/tmp'), 'check', '-'))
'''
            runner.write_text(text[:text.index('if __name__ == "__main__":')] + fixture)
            read_fd, write_fd = os.pipe()
            os.close(read_fd)
            try:
                result = subprocess.run(['/usr/bin/python3', '-I', str(runner)], stdout=write_fd,
                                        stderr=subprocess.PIPE, text=True, timeout=5)
            finally:
                os.close(write_fd)
            self.assertEqual(result.returncode, 23, result.stderr)
            self.assertNotIn('isolation unavailable', result.stderr)

    def test_reader_deadline_survives_missing_timeout_enforcement(self):
        # Replace only timeout's invocation; the supervised child still has an actual process group.
        real_popen = subprocess.Popen
        def without_timeout(command, **kwargs):
            return real_popen(command[3:], **kwargs)
        def fixture(_work, _phase, _commit, ready):
            code = f"import os,time; os.write({ready}, b'ready\\n'); os.close({ready}); time.sleep(30)"
            return ['/usr/bin/python3', '-I', '-c', code]
        with mock.patch.object(RUN, 'TEST_TIMEOUT', 0.1), mock.patch.object(RUN, 'KILL_AFTER', 0.1), \
                mock.patch.object(RUN, 'sandbox_args', side_effect=fixture), \
                mock.patch.object(RUN.subprocess, 'Popen', side_effect=without_timeout):
            import time
            start = time.monotonic()
            self.assertIn(RUN.run_sandbox(pathlib.Path('/tmp'), 'check', '-'), (124, 137))
            self.assertLess(time.monotonic() - start, 3)


if __name__ == "__main__":
    unittest.main()
