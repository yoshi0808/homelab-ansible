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

Nothing here touches quory. The functional tests replace three things in a
copy of the script: the fixed paths (moved under a temp folder), the user
check (set to the current user), and the step that kills the test user's
other processes (locally that user is the developer, so it kills only
processes carrying a marker string that the tests start on purpose). The test
command is replaced by `python3 -m unittest` because pytest is not installed
on the development host.
"""

import fnmatch
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import jinja2
import yaml


ROLE_DIR = pathlib.Path(__file__).resolve().parents[1]
REPO = ROLE_DIR.parents[1]
SCRIPT = ROLE_DIR / "files" / "operator-test-run"
NFT = ROLE_DIR / "files" / "firewall.nft"
UNIT = ROLE_DIR / "files" / "operator-test-runner-firewall.service"
DEFAULTS = yaml.safe_load((ROLE_DIR / "defaults" / "main.yml").read_text())
PLAYBOOK = REPO / "playbooks" / "operator_test_runner_setup.yml"
CATALOG = REPO / "roles" / "semaphore_templates" / "defaults" / "main.yml"

GOOD = "0123456789abcdef0123456789abcdef01234567"
MARK = "zzoptestreapmark"
HOLD = "import fcntl, sys, time; f = open(sys.argv[1], 'w'); fcntl.flock(f, fcntl.LOCK_EX); time.sleep(30)"


def render_sudoers():
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(ROLE_DIR / "templates")),
        undefined=jinja2.StrictUndefined,
        keep_trailing_newline=True,
    )
    return env.get_template("sudoers.j2").render(ansible_managed="managed", **DEFAULTS)


def rule_lines(text):
    return [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith(("#", "Defaults"))]


def script_const(name):
    m = re.search(rf"^readonly {name}=(\S+)", SCRIPT.read_text(), re.M)
    assert m, name
    return m.group(1)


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


@unittest.skipUnless(shutil.which("git") and shutil.which("setpriv") and shutil.which("flock"), "needs git, setpriv, flock")
class RunnerScript(unittest.TestCase):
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
        text = SCRIPT.read_text()
        text = text.replace("readonly RUNNER_USER=operator-test", f"readonly RUNNER_USER={os.environ.get('USER') or subprocess.check_output(['id', '-un'], text=True).strip()}")
        text = text.replace("readonly HANDOFF_DIR=/srv/operator-work/handoff", f"readonly HANDOFF_DIR={self.handoff}")
        text = text.replace("readonly RUN_ROOT=/var/lib/operator-test-runner/work", f"readonly RUN_ROOT={self.run_root}")
        self.lock = self.tmp / "lock"
        text = text.replace("readonly LOCK_FILE=/var/lib/operator-test-runner/lock", f"readonly LOCK_FILE={self.lock}")
        text = text.replace("readonly TEST_TIMEOUT=600", "readonly TEST_TIMEOUT=${TEST_TIMEOUT_OVERRIDE:-60}")
        text = text.replace("readonly KILL_AFTER=10", "readonly KILL_AFTER=1")
        # locally the "test user" is the developer: never kill their processes
        text = re.sub(r"reap_others\(\) \{.*?\n\}\n", f"reap_others() {{ pkill -9 -f {MARK} || true; }}\n", text, flags=re.S)
        text = text.replace("python3 -m pytest -q -p no:cacheprovider tests", "python3 -m unittest discover -s tests -q")
        self.assertIn(f"pkill -9 -f {MARK}", text)
        self.assertNotIn(MARK, str(self.tmp))
        self.assertIn("python3 -m unittest discover", text)
        self.script.write_text(text)
        self.script.chmod(0o700)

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
        holder = subprocess.Popen(["python3", "-c", HOLD, str(self.lock), *extra])
        for _ in range(50):
            if self.lock.exists():
                break
            subprocess.run(["sleep", "0.1"])
        subprocess.run(["sleep", "0.3"])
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
            subprocess.run(["setfacl", "-m", f"u:{uid + 1}:--x", d], check=True)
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
    def test_bash_n(self):
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)


if __name__ == "__main__":
    unittest.main()
