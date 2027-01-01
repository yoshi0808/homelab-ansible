"""Local tests: the real transaction script and the real playbook, with stubbed commands.

Run: python3 -B -m unittest discover -s roles/ubuntu_sshd_kex/tests -p 'test_*.py'
"""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROLE = pathlib.Path(__file__).resolve().parents[1]
REPO = ROLE.parents[1]
PQ = "mlkem768x25519-sha256,sntrup761x25519-sha512,sntrup761x25519-sha512@openssh.com"
WANTED = PQ + ",curve25519-sha256"
STOCK = WANTED + ",curve25519-sha256@libssh.org,ecdh-sha2-nistp256"

# The fake daemon keeps its running value in $FAKE/running; a reload copies the
# file value into it. Every call is logged.
STUBS = {
    "sshd": """
[ "$1" = -t ] && { [ -n "$2" ] || { ! grep -qs nonsense "$FAKE/dropin" && [ ! -e "$FAKE/sshd-t-fails" ]; }; exit; }
if [ -e "$FAKE/override" ]; then v=$(cat "$FAKE/override")
elif [ -e "$FAKE/dropin" ]; then v=$(awk '/^KexAlgorithms/ {print $2}' "$FAKE/dropin")
else v=STOCK; fi
echo "port 22"; echo "kexalgorithms $v" """.replace("STOCK", STOCK),
    "systemctl": """
echo "systemctl $*" >> "$FAKE/log"
case "$1" in
  is-active) case "$*" in *timer*) [ -e "$FAKE/timer" ] ;; *) [ ! -e "$FAKE/down" ] ;; esac ;;
  restart) rm -f "$FAKE/down" ;;
  stop) rm -f "$FAKE/timer" ;;
  try-reload-or-restart)
    [ -e "$FAKE/reload-kills" ] && { rm "$FAKE/reload-kills"; touch "$FAKE/down"; }
    [ -e "$FAKE/reload-is-noop" ] || sshd -T | awk '$1=="kexalgorithms"{print $2}' > "$FAKE/running" ;;
esac""",
    "systemd-run": """
echo "systemd-run $*" >> "$FAKE/log"
[ ! -e "$FAKE/no-timer" ] && [ ! -e "$FAKE/timer" ] && touch "$FAKE/timer" """,
    "install": """
while [ $# -gt 2 ]; do shift; done
cp "$1" "$2" """,
    "ssh": """
if [ "$1" = -Q ]; then echo STOCK | tr , '\\n'; exit; fi
for a; do case "$a" in KexAlgorithms=*) offer=${a#*=} ;; esac; done
[ -e "$FAKE/unreachable" ] && { echo 'connect: refused' >&2; exit 255; }
echo "ssh $offer" >> "$FAKE/log"
for m in $(echo "$offer" | tr , ' '); do
  case ",$(cat "$FAKE/running")," in *",$m,"*) printf 'debug1: kex: algorithm: %s\\r\\n' "$m" >&2; exit 255 ;; esac
done
printf 'debug1: kex: algorithm: (no match)\\r\\n' >&2; exit 255""".replace("STOCK", STOCK),
}


STUBS["pvesh"] = """
case "$*" in
  *tasks*"--source active"*) cat "$FAKE/tasks.$NODE" 2>/dev/null || echo '[{"type":"qmigrate","status":"OK","pid":5}]' ;;
  *replication*) cat "$FAKE/replication.$NODE" 2>/dev/null || echo '[{"id":"1-0","type":"local","guest":1}]' ;;
  *) exit 2 ;;
esac"""
STUBS["perl"] = """
echo "peer $NODE to ${!#}" >> "$FAKE/log"
[ -e "$FAKE/peer-fails-once-changed" ] && [ "$(cat "$FAKE/running")" != STOCK ] && { echo 'Permission denied' >&2; exit 255; }
for m in $(cat "$FAKE/peer-offers" 2>/dev/null || echo mlkem768x25519-sha256); do
  case ",$(cat "$FAKE/running")," in *",$m,"*) printf 'debug1: kex: algorithm: %s\\r\\n' "$m" >&2; exit 0 ;; esac
done
echo 'Unable to negotiate' >&2; exit 255""".replace("STOCK", '"' + STOCK + '"')


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.dropin = self.tmp / "dropin"
        (self.tmp / "running").write_text(STOCK + "\n")
        (self.tmp / "log").write_text("")
        bindir = self.tmp / "bin"
        bindir.mkdir()
        for name, body in STUBS.items():
            (bindir / name).write_text("#!/bin/bash\n" + body + "\n")
            (bindir / name).chmod(0o755)
        self.env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", FAKE=str(self.tmp),
                        UBUNTU_SSHD_KEX_UNIT_DIR=str(self.tmp / "units"))
        (self.tmp / "units").mkdir()

    def flag(self, name, text=""):
        (self.tmp / name).write_text(text)

    def running(self):
        return (self.tmp / "running").read_text().strip()

    def log(self):
        return (self.tmp / "log").read_text()


class TransactionTests(Fixture):
    def setUp(self):
        super().setUp()
        shutil.copy(ROLE / "files/transaction.sh", self.state)
        (self.state / "candidate").write_text(f"KexAlgorithms {WANTED}\n")

    def call(self, action, *args):
        return subprocess.run(
            ["bash", str(self.state / "transaction.sh"), action, str(self.dropin), *args],
            env=self.env, capture_output=True, text=True, timeout=20)

    def assert_untouched(self, previous=None):
        self.assertFalse((self.state / "pending").exists())
        if previous is None:
            self.assertFalse(self.dropin.exists())
        else:
            self.assertEqual(self.dropin.read_text(), previous)

    def test_apply_arms_the_timer_before_reload_and_commit_keeps_it(self):
        result = self.call("apply", "300", WANTED)
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log()
        self.assertLess(log.index("systemd-run"), log.index("try-reload-or-restart"))
        self.assertIn("--on-active=300s", log)
        self.assertEqual(self.running(), WANTED)
        self.assertEqual(self.call("commit").returncode, 0)
        self.assertFalse((self.tmp / "timer").exists())
        self.assertEqual(self.call("restore").stdout.strip(), "the old configuration is already in place")
        self.assertTrue(self.dropin.exists())

    def test_an_unfinished_change_is_undone_at_boot(self):
        unit = self.tmp / "units/ubuntu-sshd-kex-boot-restore.service"
        for previous in (None, f"KexAlgorithms {PQ}\n"):
            with self.subTest(previous=previous):
                if previous:
                    self.dropin.write_text(previous)
                self.assertEqual(self.call("apply", "300", WANTED).returncode, 0)
                log = self.log()
                self.assertLess(log.rindex("systemctl enable"), log.rindex("try-reload-or-restart"))
                text = unit.read_text()
                self.assertIn("Before=ssh.service", text)
                self.assertIn(f"ConditionPathExists={self.state}/pending", text)
                (self.tmp / "timer").unlink()
                command = text.split("ExecStart=")[1].splitlines()[0].split()
                self.assertEqual(subprocess.run(command, env=self.env, timeout=20).returncode, 0)
                self.assert_untouched(previous)
                self.assertFalse(unit.exists())

    def test_nothing_is_left_armed_after_commit(self):
        self.call("apply", "300", WANTED)
        self.call("commit")
        self.assertEqual(list((self.tmp / "units").iterdir()), [])
        self.assertIn("systemctl disable", self.log())

    def test_restore_returns_to_absence_or_to_the_previous_file(self):
        for previous in (None, f"KexAlgorithms {PQ}\n"):
            with self.subTest(previous=previous):
                if previous:
                    self.dropin.write_text(previous)
                self.assertEqual(self.call("apply", "300", WANTED).returncode, 0)
                self.assertEqual(self.call("restore").returncode, 0)
                self.assert_untouched(previous)
                self.assertEqual(self.running(), PQ if previous else STOCK)

    def test_every_failure_in_apply_restores(self):
        previous = f"KexAlgorithms {PQ}\n"
        cases = {
            "override": lambda: self.flag("override", "curve25519-sha256"),
            "syntax": lambda: (self.state / "candidate").write_text("KexAlgorithms nonsense\n"),
            "timer": lambda: self.flag("no-timer"),
            "reload": lambda: self.flag("reload-kills"),
        }
        for name, arrange in cases.items():
            with self.subTest(name):
                self.dropin.write_text(previous)
                arrange()
                result = self.call("apply", "300", WANTED)
                self.assertNotEqual(result.returncode, 0)
                self.assert_untouched(previous)
                self.assertFalse((self.tmp / "timer").exists())
                self.assertFalse((self.tmp / "down").exists())
                for leftover in ("override", "no-timer", "timer"):
                    (self.tmp / leftover).unlink(missing_ok=True)
                (self.state / "candidate").write_text(f"KexAlgorithms {WANTED}\n")

    def test_the_command_given_to_the_timer_restores(self):
        self.assertEqual(self.call("apply", "300", WANTED).returncode, 0)
        line = next(x for x in self.log().splitlines() if x.startswith("systemd-run"))
        self.assertIn("--on-unit-active=", line)
        command = line[line.index("/bin/bash"):].split()
        self.assertEqual(subprocess.run(command, env=self.env, timeout=20).returncode, 0)
        self.assert_untouched()
        self.assertEqual(self.running(), STOCK)

    def test_a_failed_restore_stays_pending(self):
        self.assertEqual(self.call("apply", "300", WANTED).returncode, 0)
        self.flag("sshd-t-fails")
        self.assertNotEqual(self.call("restore").returncode, 0)
        self.assertTrue((self.state / "pending").exists())
        self.assertTrue((self.tmp / "timer").exists())

    def test_commit_after_restoration_fails(self):
        self.call("apply", "300", WANTED)
        self.call("restore")
        self.assertNotEqual(self.call("commit").returncode, 0)

    def test_pending_change_blocks_while_timed_and_is_undone_when_the_timer_is_gone(self):
        self.call("apply", "300", WANTED)
        self.assertNotEqual(self.call("apply", "300", WANTED).returncode, 0)
        (self.tmp / "timer").unlink()
        self.assertEqual(self.call("apply", "300", WANTED).returncode, 0)
        # The saved state is the original one, not the unfinished change.
        self.call("restore")
        self.assert_untouched()


class PlaybookFixture(Fixture):
    def play(self, *args, target="sandbox", playbook="ubuntu_sshd_kex.yml", **extra):
        inventory = self.tmp / "inventory.json"
        host = {"ansible_connection": "local", "ansible_user": "fixture",
                "ansible_python_interpreter": "/usr/bin/python3"}
        inventory.write_text(json.dumps({"all": {"hosts": {"localhost": host, "other": host}, "children": {
            "sandbox_nodes": {"hosts": {"sandbox": host}}, "proxmox": {"hosts": {n: self.node(host, n) for n in ("pve1", "pve2")}}}}}))
        play = self.tmp / "play.yml"
        play.write_text((REPO / "playbooks" / playbook).read_text().replace("become: true", "become: false"))
        variables = {"target_host": target, "ubuntu_sshd_kex_state_dir": str(self.state),
                     "ubuntu_sshd_kex_dropin": str(self.dropin), **extra}
        (self.tmp / "ansible.cfg").write_text("")
        result = subprocess.run(
            ["ansible-playbook", "-i", str(inventory), str(play), "-e", json.dumps(variables), *args],
            env=dict(self.env, ANSIBLE_ROLES_PATH=str(self.roles()), ANSIBLE_LOCAL_TEMP=str(self.tmp / "l"),
                     ANSIBLE_REMOTE_TEMP=str(self.tmp / "r"), ANSIBLE_CONFIG=str(self.tmp / "ansible.cfg")),
            capture_output=True, text=True, timeout=90)
        # Anything else means that Ansible itself did not get to run the play.
        self.assertIn(result.returncode, (0, 2), result.stdout + result.stderr)
        return result

    def node(self, host, name):
        """The same machine, but its commands can tell which node they run on."""
        python = self.tmp / f"python-{name}"
        python.write_text(f'#!/bin/bash\nNODE={name} exec /usr/bin/python3 "$@"\n')
        python.chmod(0o755)
        return dict(host, ansible_python_interpreter=str(python))

    def roles(self):
        """A copy without root-only details, which a local run cannot satisfy."""
        role = self.tmp / "roles/ubuntu_sshd_kex"
        if not role.exists():
            shutil.copytree(ROLE, role, ignore=shutil.ignore_patterns("tests", "__pycache__"))
            path = role / "tasks/transaction.yml"
            text = path.read_text()
            for old, new in (("        owner: root\n        group: root\n", ""),
                             ("        validate: /usr/sbin/sshd -t -f %s\n", ""),
                             ("argv: [id, -u]", "argv: [echo, '0']")):
                self.assertIn(old, text)
                text = text.replace(old, new)
            path.write_text(text)
        return role.parent


class PlaybookTests(PlaybookFixture):
    def test_apply_then_repeat_then_drop_curve_then_roll_back(self):
        first = self.play()
        self.assertEqual(first.returncode, 0, first.stdout)
        self.assertEqual(self.running(), WANTED)
        again = self.play()
        self.assertEqual(again.returncode, 0, again.stdout)
        self.assertRegex(again.stdout, r"sandbox\s+: ok=\d+\s+changed=0 ")
        dropped = self.play(ubuntu_sshd_kex_classical=[])
        self.assertEqual(dropped.returncode, 0, dropped.stdout)
        self.assertEqual(self.running(), PQ)
        back = self.play(rollback=True)
        self.assertEqual(back.returncode, 0, back.stdout)
        self.assertEqual(self.running(), STOCK)
        self.assertFalse(self.dropin.exists())

    def test_the_semaphore_survey_matches_the_playbook(self):
        catalog = yaml.safe_load((REPO / "roles/semaphore_templates/defaults/main.yml").read_text())
        entries = [e for e in catalog["semaphore_templates_catalog"] if e["playbook"] == "playbooks/ubuntu_sshd_kex.yml"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["class"], "SEMI-SAFE")
        self.assertEqual(entries[0].get("arguments", []), [])
        survey = {f["name"]: f for f in entries[0]["survey_vars"]}
        self.assertEqual(set(survey), {"target_host", "rollback"})
        self.assertTrue(all(f["required"] for f in survey.values()))
        self.assertNotIn("default_value", survey["target_host"])
        self.assertTrue(all(f["type"] == "enum" for f in survey.values()))
        nodes = [v["value"] for v in survey["target_host"]["values"]]
        self.assertEqual(nodes, ["ansy", "monnie", "authy", "quory"])
        self.assertIn(str(nodes), (REPO / "playbooks/ubuntu_sshd_kex.yml").read_text())
        # Semaphore passes strings. "false" must not count as true.
        self.assertEqual(survey["rollback"]["default_value"], "false")
        for value, running in (("false", WANTED), ("true", STOCK)):
            self.assertIn(value, [v["value"] for v in survey["rollback"]["values"]])
            result = self.play(rollback=value)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(self.running(), running)

    def test_roll_back_works_where_another_file_refuses_p256(self):
        self.assertEqual(self.play().returncode, 0)
        sshd = self.tmp / "bin/sshd"
        sshd.write_text(sshd.read_text().replace(f"v={STOCK}", f"v={PQ}"))
        for changed in (True, False):
            result = self.play(rollback=True)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual("changed=0 " in result.stdout.rsplit("sandbox ", 1)[1], not changed)
        self.assertEqual(self.running(), PQ)

    def test_check_mode_changes_nothing(self):
        result = self.play("--check")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.running(), STOCK)
        self.assertEqual(list(self.state.iterdir()), [])
        self.assertNotIn("systemctl", self.log())

    def test_a_daemon_that_did_not_reload_is_caught_and_restored(self):
        self.flag("reload-is-noop")
        result = self.play()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Restore: restored", result.stdout)
        self.assertFalse(self.dropin.exists())
        # Right files with an old daemon still count as work to do.
        self.dropin.write_text(f"KexAlgorithms {WANTED}\n")
        (self.tmp / "reload-is-noop").unlink()
        self.assertEqual(self.play().returncode, 0)
        self.assertEqual(self.running(), WANTED)

    def test_refused_before_any_change(self):
        cases = {
            "proxmox": (dict(target="pve1"), "Supply -e target_host"),
            "other host": (dict(target="other"), "Supply -e target_host"),
            "pattern": (dict(target="all"), "Supply -e target_host"),
            "rollback_to": (dict(rollback_to="x"), "Supply -e target_host"),
            "unknown method": (dict(ubuntu_sshd_kex_post_quantum=["future-kex"]), "a method is unknown"),
            "bad text": (dict(ubuntu_sshd_kex_classical=["a b"]), "Invalid target, algorithm list"),
        }
        for name, (extra, reason) in cases.items():
            with self.subTest(name):
                result = self.play(**extra)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stdout + result.stderr)
                self.assertNotIn("systemctl", self.log())

    def test_unreachable_from_the_controller_stops_before_any_change(self):
        self.flag("unreachable")
        result = self.play()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("connect: refused", result.stdout + result.stderr)
        self.assertEqual(list(self.state.iterdir()), [])


class ProxmoxPlaybookTests(PlaybookFixture):
    def pve(self, *args, target="pve1", **extra):
        return self.play(*args, target=target, playbook="proxmox_sshd_kex.yml", **extra)

    def test_apply_repeat_and_roll_back_with_both_directions_checked(self):
        first = self.pve()
        self.assertEqual(first.returncode, 0, first.stdout)
        self.assertEqual(self.running(), PQ)
        log = self.log()
        # Before the change and again before the commit, in both directions.
        change = log.index("try-reload-or-restart")
        for part in (log[:change], log[change:]):
            self.assertEqual((part.count("peer pve2 to pve1"), part.count("peer pve1 to pve2")), (1, 1))
        again = self.pve()
        self.assertRegex(again.stdout, r"pve1\s+: ok=\d+\s+changed=0 ")
        back = self.pve(rollback="true")
        self.assertEqual(back.returncode, 0, back.stdout)
        self.assertEqual(self.running(), STOCK)

    def test_the_semaphore_survey_offers_the_two_nodes(self):
        catalog = yaml.safe_load((REPO / "roles/semaphore_templates/defaults/main.yml").read_text())
        entry, = [e for e in catalog["semaphore_templates_catalog"] if e["playbook"] == "playbooks/proxmox_sshd_kex.yml"]
        self.assertEqual(entry["class"], "UN-SAFE")
        survey = {f["name"]: f for f in entry["survey_vars"]}
        self.assertEqual(set(survey), {"target_host", "rollback"})
        self.assertTrue(all(f["required"] and f["type"] == "enum" for f in survey.values()))
        self.assertEqual([v["value"] for v in survey["target_host"]["values"]], ["pve1", "pve2"])
        self.assertNotIn("default_value", survey["target_host"])
        self.assertEqual(survey["rollback"]["default_value"], "false")

    def test_a_peer_that_cannot_log_in_afterwards_restores(self):
        self.flag("peer-fails-once-changed")
        result = self.pve()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Restore: restored", result.stdout)
        self.assertEqual(self.running(), STOCK)
        self.assertFalse(self.dropin.exists())

    def test_roll_back_works_while_the_nodes_cannot_reach_each_other(self):
        self.assertEqual(self.pve().returncode, 0)
        self.flag("peer-fails-once-changed")
        result = self.pve(rollback="true")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.running(), STOCK)
        self.assertFalse(self.dropin.exists())

    def test_stops_before_any_change(self):
        cases = {
            "classical peer": ("peer-offers", "curve25519-sha256", "do not use a post-quantum"),
            "migration here": ("tasks.pve1", '[{"type":"qmigrate","status":"RUNNING","pid":1}]', "is running"),
            "migration there": ("tasks.pve2", '[{"type":"migrateall","status":"RUNNING","pid":1}]', "is running"),
            "replication here": ("replication.pve1", '[{"id":"1-0","type":"local","guest":1,"pid":7}]', "is running"),
            "replication there": ("replication.pve2", '[{"id":"1-0","type":"local","guest":1,"pid":7}]', "is running"),
        }
        for name, (flag, text, reason) in cases.items():
            with self.subTest(name):
                self.flag(flag, text)
                result = self.pve()
                (self.tmp / flag).unlink()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stdout + result.stderr)
                self.assertNotIn("systemctl", self.log())

    def test_other_targets_and_check_mode_change_nothing(self):
        for target in ("sandbox", "proxmox", "other"):
            self.assertNotEqual(self.pve(target=target).returncode, 0)
        result = self.pve("--check")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("peer pve2 to pve1", self.log())
        self.assertNotIn("systemctl", self.log())
        self.assertEqual(list(self.state.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
