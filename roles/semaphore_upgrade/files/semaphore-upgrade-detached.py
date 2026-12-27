#!/usr/bin/env python3
"""Finish a Semaphore self-upgrade outside semaphore.service's cgroup."""

import hashlib
from datetime import datetime, timedelta, timezone
from contextlib import closing, contextmanager
import json
import os
import pathlib
import pwd
import re
import secrets
import signal
import stat
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import urllib.parse

DEFAULT_WEBHOOK_FILE = "/run/semaphore-upgrade-webhook"
DEFAULT_SUPPRESS_MARKER = "/run/semaphore-upgrade-notifications-suppressed"
DEFAULT_RESULT_FILE = "/var/log/semaphore-upgrade-result.json"
DPKG_BOOKKEEPING_NOTE = (
    "バイナリを直接復元したため、dpkg -V の不一致は想定内です。"
    "次回の版上げでパッケージを再インストールすると解消します。"
)
ROLLBACK_VERIFICATION = {
    "scope": "version_sha256_db_counts_journal_http_and_optional_consumer_query",
    "job_execution": "not_verified",
}


class BoundaryTimeout(RuntimeError):
    """The service must remain running; only the installed binary is undone."""


def wait_for_jobs(cfg):
    """Observe origin and all jobs through API, or SQLite after explicit skip."""
    timeout = int(cfg["job_wait_timeout"])
    if not 0 < timeout <= 600:
        raise ValueError("job_wait_timeout must be between 1 and 600 seconds")
    deadline = time.monotonic() + timeout
    origin = cfg["origin_job_id"]
    while True:
        terminal = True
        if cfg.get("skip_reading_path_check", False):
            with closing(sqlite3.connect(f"file:{cfg['db']}?mode=ro", uri=True, timeout=1)) as conn:
                if origin:
                    row = conn.execute("select status from task where id = ?", (int(origin),)).fetchone()
                    terminal = row is not None and row[0] in ("success", "error", "stopped")
                active = conn.execute(
                    "select count(*) from task where status is null or status not in ('success', 'error', 'stopped')"
                ).fetchone()[0]
        else:
            if origin:
                observed = run(
                    [cfg["query_command"], "task-time", str(origin)],
                    user=cfg["query_user"], check=False,
                )
                fields = observed.stdout.strip().split("|")
                if observed.returncode != 0 or len(fields) != 6 or fields[0] != str(origin):
                    raise RuntimeError("起動元ジョブの状態を読み取れません")
                terminal = fields[3] in ("success", "error", "stopped")
            running = run(
                [cfg["query_command"], "running", "200"],
                user=cfg["query_user"], check=False,
            )
            if running.returncode != 0:
                raise RuntimeError("走行中ジョブを読み取れません")
            lines = running.stdout.splitlines()
            if any(len(line.split("|")) != 5 for line in lines):
                raise RuntimeError("走行中ジョブの応答形式が不正です")
            active = len(lines)
        if terminal and active == 0:
            return
        if time.monotonic() >= deadline:
            raise BoundaryTimeout("起動元ジョブの終端を確認できません" if not terminal else "他のジョブが終了しません")
        time.sleep(min(1, max(0, deadline - time.monotonic())))


def undo_install_without_stop(cfg):
    """Replace the pathname atomically; never overwrite a running executable."""
    source = pathlib.Path(cfg["backup_dir"]) / "semaphore.bin"
    target = pathlib.Path(cfg["binary"])
    temporary = target.with_name(target.name + ".upgrade-restore")
    if sha256(source) != cfg["current_binary_sha256"]:
        raise RuntimeError("退避バイナリのsha256が一致しません")
    try:
        shutil.copy2(source, temporary)
        source_stat = source.stat()
        os.chown(temporary, source_stat.st_uid, source_stat.st_gid)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    if sha256(target) != cfg["current_binary_sha256"]:
        raise RuntimeError("中止時のバイナリ復元を確認できません")


def notification_text(cfg, result):
    def field(value):
        return str(value).replace('\n', ' ')[:250]

    status = result["status"]
    icon, label = {"success": ("✅", "成功"), "aborted": ("⚠️", "中止")}.get(status, ("❌", "失敗"))
    title = f"{icon} [Semaphore] {label}"
    rollback = cfg.get("mode") == "rollback"
    old = cfg.get("target_version" if rollback else "current_version", "不明")
    new = cfg.get("current_version" if rollback else "target_version", "不明")
    old_ed = cfg.get("target_edition" if rollback else "current_edition", "不明")
    old = cfg.get("report_from_version", old)
    old_ed = cfg.get("report_from_edition", old_ed)
    new_ed = cfg.get("current_edition" if rollback else "target_edition", "不明")
    transition = "予定" if status == "aborted" or (status == "failed" and not result.get("rollback")) else "変更"
    if status == "failed" and result.get("rollback"):
        transition = "版上げ試行"
    lines = [f"ホスト: {field(os.uname().nodename)}", f"結果: {label}（{'ロールバック' if rollback else '版上げ'}）",
             f"{transition}バージョン: {field(old)} → {field(new)}", f"{transition}エディション: {field(old_ed)} → {field(new_ed)}",
             f"時刻: {datetime.now(timezone(timedelta(hours=9))).isoformat(timespec='seconds')}",
             f"退避先: {field(cfg.get('backup_dir', '不明'))}"]
    if (result.get("binary_restored") or result.get("binary_unchanged")) and not result.get("service_stop_attempted"):
        lines.append("安全に引き返しました。Semaphoreの停止・再起動は行っていません。稼働中の版は変更していません。")
        lines.append(
            "install前のバイナリへ復元しました。"
            if result.get("binary_restored") else "バイナリ変更は行っていません。"
        )
    restored_manual = rollback and (status == "success" or (result.get("exclusion_error") and result.get("version") == cfg.get("current_version")))
    if restored_manual:
        lines.append(f"復元は成功し、旧版 {field(cfg.get('current_version', '不明'))} で動いています。")
    if result.get("rollback") or restored_manual:
        lines.append(f"ロールバック: {field(result.get('rollback', 'success'))} / 復帰先: {field(cfg.get('current_version', '不明'))} ({field(cfg.get('current_edition', '不明'))})")
    if cfg.get("ledger_restored_at"):
        lines.append(
            f"ジョブ台帳: 退避時点（{field(cfg['ledger_restored_at'])}）へ巻き戻しました。"
            "これ以降のジョブ記録は失われ、退避時に走行中だった行が running として復活します。"
        )
        lines.append(
            "復活した走行中行は次回版上げの preflight を止める場合があります。"
            "Semaphore UI で該当行を stopped にしてから再実行してください。"
        )
    for key, label in (("exclusion_error", "除外記録エラー"), ("error", "理由"), ("rollback_error", "復元エラー"), ("recovery_error", "安全網エラー")):
        if key in result:
            lines.append(f"{label}: {field(result[key])}")
    if "dpkg_bookkeeping" in result:
        lines.append(DPKG_BOOKKEEPING_NOTE)
    return title, '\n'.join(lines)[:2900]


def interrupted(signum, _frame):
    raise RuntimeError(f"terminated by signal {signum}")


def run(argv, *, user=None, check=True):
    if user:
        argv = ["runuser", "-u", user, "--", *argv]
    return subprocess.run(argv, check=check, text=True, capture_output=True)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def version(binary):
    value = run([binary, "version"]).stdout.strip().split("-", 1)[0]
    if not value or any(not part.isdigit() for part in value.split(".")):
        raise RuntimeError(f"unreadable Semaphore version: {value!r}")
    return value


def counts(db_path):
    with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
        return {
            "templates": conn.execute("select count(*) from project__template").fetchone()[0],
            "schedules": conn.execute("select count(*) from project__schedule").fetchone()[0],
            "active_schedules": conn.execute(
                "select count(*) from project__schedule where active=1"
            ).fetchone()[0],
        }


def sqlite_backup(source, destination):
    # Connection.__exit__ only ends a transaction; it does not close the DB.
    # Retained connections can keep the service's WAL open across stop/restore.
    with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)


def restore_database(cfg, snapshot):
    """Replace a standalone backup after stop() and with no local DB handles."""
    target = pathlib.Path(cfg["db"])
    temporary = target.with_name(target.name + ".upgrade-restore")
    try:
        # Prepare the entire replacement before discarding the stopped DB's WAL.
        shutil.copy2(snapshot, temporary)
        os.chown(temporary, int(cfg["db_uid"]), int(cfg["db_gid"]))
        os.chmod(temporary, int(cfg["db_mode"], 8))
        # These sidecars belong to the displaced DB, never to the snapshot.
        # Replaying them over an older schema can corrupt an otherwise valid DB.
        for suffix in ("-wal", "-shm"):
            pathlib.Path(str(target) + suffix).unlink(missing_ok=True)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def http_ok(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return 200 <= response.status < 400
    except Exception:
        return False


def journal_markers_ok(service, target_version, since):
    output = run(
        ["journalctl", "-u", service, "--since", since, "--no-pager"],
        check=False,
    ).stdout
    return f"Semaphore {target_version}-" in output and "Server is running" in output


def consumer_query_ok(command, user, service_owner, expected_keys):
    require_query_baseline(expected_keys)
    if pwd.getpwnam(user).pw_uid == 0 or user == service_owner:
        raise RuntimeError("query identity is privileged or owns Semaphore service")
    result = run([command, "template-list", "1"], user=user, check=False)
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) != 1:
        raise RuntimeError("consumer-identity Semaphore query failed")
    observed = json.loads(lines[0])
    if not isinstance(observed, dict):
        raise RuntimeError("consumer-identity Semaphore query is not an object")
    missing = sorted(set(expected_keys) - observed.keys())
    if missing:
        raise RuntimeError("consumer-identity Semaphore query missing keys: " + ", ".join(missing))
    return {"expected_keys": sorted(expected_keys), "observed_keys": sorted(observed),
            "additional_keys": sorted(observed.keys() - set(expected_keys))}


def require_query_baseline(keys):
    if (not isinstance(keys, list) or not keys
            or any(not isinstance(key, str) or not key for key in keys)):
        raise RuntimeError("saved consumer query baseline is missing or invalid; explicit skip_reading_path_check is required")


class SmokeFailure(RuntimeError):
    """Only fixed diagnostics may cross the credential/API response boundary."""


class SmokeTerminalFailure(SmokeFailure):
    """A positively observed error/stopped job, eligible for one retry."""


class NoSmokeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@contextmanager
def smoke_deadline(seconds):
    # A socket timeout alone does not bound DNS or a response trickling bytes.
    # Detached runs on Linux's main thread. SIGALRM bounds the complete call.
    def expired(_signum, _frame):
        raise SmokeFailure("smoke deadline exceeded")

    previous_handler = signal.signal(signal.SIGALRM, expired)
    previous_timer = signal.setitimer(signal.ITIMER_REAL, seconds)
    started = time.monotonic()
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if previous_timer[0]:
            signal.setitimer(signal.ITIMER_REAL,
                             max(0.000001, previous_timer[0] - (time.monotonic() - started)),
                             previous_timer[1])


def smoke_token(path):
    # Never slurp credentials in Ansible, include them in argv, or expose raw
    # exceptions. O_NOFOLLOW also rejects a symlink in place of the token.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "r", encoding="utf-8") as stream:
        metadata = os.fstat(stream.fileno())
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0
                or stat.S_IMODE(metadata.st_mode) != 0o600):
            raise SmokeFailure("smoke token must be a root-owned regular file with mode 0600")
        token = stream.read(16385).strip()
        if not token or len(token) > 16384 or any(char.isspace() for char in token):
            raise SmokeFailure("smoke token file is invalid")
        return token


def smoke_api(smoke, token, method, path, deadline, payload=None):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SmokeFailure("smoke deadline exceeded")
    timeout = min(smoke["api_timeout"], remaining)
    try:
        with smoke_deadline(timeout):
            request = urllib.request.Request(
                smoke["api_url"].rstrip("/") + path,
                data=None if payload is None else json.dumps(payload).encode(),
                headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                method=method,
            )
            # Ignore controller proxy settings; never redirect the Bearer token.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoSmokeRedirect())
            with opener.open(request, timeout=timeout) as response:
                if response.status not in ((200, 201, 204) if method in ("POST", "DELETE") else (200,)):
                    raise SmokeFailure("smoke API returned an unsuccessful status")
                if method == "DELETE" or response.status == 204:
                    return None
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise SmokeFailure("smoke API response is too large")
                return json.loads(raw)
    except SmokeFailure:
        raise
    except Exception:
        raise SmokeFailure("smoke API request failed or response is invalid") from None


def positive_id(value):
    return type(value) is int and value > 0


def run_smoke(cfg, result):
    if "smoke" not in cfg:
        return
    result["smoke"] = {"status": "failed"}
    try:
        smoke = cfg["smoke"]
        if (type(smoke["timeout"]) is not int or not 0 < smoke["timeout"] <= 600
                or type(smoke["api_timeout"]) is not int or not 0 < smoke["api_timeout"] <= 600
                or not positive_id(smoke["template_id"])):
            raise SmokeFailure("smoke configuration is invalid")
        url = urllib.parse.urlsplit(smoke["api_url"])
        if (url.scheme not in ("http", "https") or not url.hostname
                or url.username or url.password or url.query or url.fragment):
            raise SmokeFailure("smoke API URL is invalid")
        deadline = time.monotonic() + smoke["timeout"]
        with smoke_deadline(smoke["timeout"]):
            token = smoke_token(smoke["token_file"])
            nonce = secrets.token_hex(32)
            projects = smoke_api(smoke, token, "GET", "/projects", deadline)
            if not isinstance(projects, list) or any(not isinstance(p, dict) for p in projects):
                raise SmokeFailure("smoke project response is invalid")
            matches = [p for p in projects if p.get("name") == smoke["project_name"]]
            if len(matches) != 1 or not positive_id(matches[0].get("id")):
                raise SmokeFailure("smoke project could not be uniquely resolved")
            prefix = f"/project/{matches[0]['id']}/tasks"
            task = smoke_api(smoke, token, "POST", prefix, deadline, {
                "template_id": smoke["template_id"],
                "environment": json.dumps({"smoke_nonce": nonce}),
            })
            if (not isinstance(task, dict) or not positive_id(task.get("id"))
                    or type(task.get("template_id")) is not int
                    or task["template_id"] != smoke["template_id"]):
                raise SmokeFailure("smoke launch response is invalid")
            task_id = task["id"]
            result["smoke"]["task_id"] = task_id
            used = cfg.setdefault("_smoke_task_ids", [])
            if task_id in used:
                raise SmokeFailure("smoke API reused a job id")
            used.append(task_id)
            while True:
                task = smoke_api(smoke, token, "GET", f"{prefix}/{task_id}", deadline)
                if (not isinstance(task, dict) or type(task.get("id")) is not int
                        or task["id"] != task_id or type(task.get("template_id")) is not int
                        or task["template_id"] != smoke["template_id"]):
                    raise SmokeFailure("smoke task response is invalid")
                status = task.get("status")
                if status == "success":
                    break
                if status in ("error", "stopped"):
                    result["smoke"]["terminal_status"] = status
                    raise SmokeTerminalFailure("smoke task ended unsuccessfully")
                if status not in ("waiting", "starting", "running"):
                    raise SmokeFailure("smoke task status is unknown")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SmokeFailure("smoke deadline exceeded")
                time.sleep(min(1, remaining))
            output = smoke_api(smoke, token, "GET", f"{prefix}/{task_id}/output", deadline)
            if (not isinstance(output, list) or not output
                    or any(not isinstance(row, dict) or not isinstance(row.get("output"), str) for row in output)):
                raise SmokeFailure("smoke output response is invalid")
            if not any(nonce in row["output"] for row in output):
                raise SmokeFailure("smoke output lacks the launch nonce")
            if time.monotonic() >= deadline:
                raise SmokeFailure("smoke deadline exceeded")
            result["smoke"]["status"] = "success"
    except SmokeFailure:
        raise
    except Exception:
        raise SmokeFailure("smoke configuration or token file is invalid") from None



def checked_smoke(cfg, result, *, before_stop=False):
    """Weekly precheck runs once; only confirmed terminal failures retry."""
    if not cfg.get("weekly") or (not before_stop and cfg.get("host") != "quory"):
        run_smoke(cfg, result)
        return
    attempts = []
    result["precheck" if before_stop else "smoke_attempts"] = attempts
    for attempt in range(1 if before_stop else 2):
        observed = {}
        try:
            run_smoke(cfg, observed)
            attempts.append(observed.get("smoke", {}))
            result["smoke"] = observed.get("smoke", {})
            return
        except SmokeTerminalFailure:
            result["smoke"] = observed.get("smoke", {})
            attempts.append(observed.get("smoke", {}))
            if before_stop or attempt == 1:
                raise
        except Exception:
            result["smoke"] = observed.get("smoke", {})
            attempts.append(observed.get("smoke", {}))
            raise


def state_read(root, host, *, initialize=False, allow_blocked=False):
    """A missing file inside an existing directory is corruption, not empty."""
    root = pathlib.Path(root)
    if initialize and not root.exists():
        root.mkdir(mode=0o700, parents=True)
        write_result(root / "state.json", {"schema": 1, "host": host, "excluded": [], "passed": []})
    meta = root.stat()
    if root.is_symlink() or meta.st_uid != 0 or stat.S_IMODE(meta.st_mode) != 0o700:
        raise RuntimeError("weekly state directory must be root-owned mode 0700")
    if (root / "blocked").exists() and not allow_blocked:
        raise RuntimeError("weekly state has an incomplete write")
    # Test writability as well as readability, without rewriting the state.
    probe = root / ("probe-" + secrets.token_hex(16))
    fd = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    probe.unlink()
    path = root / "state.json"
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "r") as stream:
        meta = os.fstat(stream.fileno())
        if meta.st_uid != 0 or not stat.S_ISREG(meta.st_mode) or stat.S_IMODE(meta.st_mode) != 0o600:
            raise RuntimeError("weekly state file must be root-owned mode 0600")
        value = json.load(stream)
    validate_state(value, host)
    return value


def valid_version(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", value) is not None


def validate_state(value, host):
    if (not isinstance(value, dict) or value.get("schema") != 1 or value.get("host") != host
            or not isinstance(value.get("excluded"), list) or not isinstance(value.get("passed"), list)):
        raise RuntimeError("weekly state shape or host is invalid")
    if any(not valid_version(v) for v in value["excluded"]) or len(set(value["excluded"])) != len(value["excluded"]):
        raise RuntimeError("weekly exclusion list is invalid")
    for row in value["passed"]:
        if (not isinstance(row, dict) or row.get("host") != host or not valid_version(row.get("version"))
                or not re.fullmatch(r"[a-f0-9]{64}", str(row.get("binary_sha256", "")))
                or not re.fullmatch(r"[a-f0-9]{32}", str(row.get("transaction", "")))):
            raise RuntimeError("weekly pass record is invalid")


def mark_blocked(root):
    root = pathlib.Path(root)
    fd = os.open(root / "blocked", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write("state update incomplete\n")
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def state_write(root, value, *, marked=False):
    root = pathlib.Path(root)
    validate_state(value, value["host"])
    if not marked:
        mark_blocked(root)
    write_result(root / "state.json", value)
    (root / "blocked").unlink()


def exclude_version(cfg, version_to_exclude):
    if not cfg.get("weekly_state_root"):
        return
    root = pathlib.Path(cfg["weekly_state_root"])
    new = not root.exists()
    if new:
        root.mkdir(mode=0o700, parents=True)
    already_blocked = (root / "blocked").exists()
    mark_blocked(root)
    if already_blocked:
        raise RuntimeError("previous exclusion update is incomplete")
    if new:
        write_result(root / "state.json", {"schema": 1, "host": cfg["host"], "excluded": [], "passed": []})
    state = state_read(root, cfg["host"], allow_blocked=True)
    if version_to_exclude not in state["excluded"]:
        state["excluded"].append(version_to_exclude)
    state["passed"] = [row for row in state["passed"] if row["version"] != version_to_exclude]
    state_write(root, state, marked=True)


def exclude_before_restore(cfg, version_to_exclude):
    try:
        exclude_version(cfg, version_to_exclude)
    except Exception:
        # Restoration must remain available even if the marker itself cannot
        # be written. Never expose raw file/API/credential exceptions.
        cfg["_exclusion_error"] = "exclusion record incomplete; blocked marker may be unavailable"


def record_success(cfg):
    if not cfg.get("weekly"):
        return
    row = {"host": cfg["host"], "version": cfg["target_version"],
           "binary_sha256": cfg["target_binary_sha256"], "transaction": cfg["transaction"]}
    state = state_read(cfg["weekly_state_root"], cfg["host"])
    # An explicit one-run override permits a fresh run, never an old pass.
    state["passed"] = [p for p in state["passed"] if p["version"] != row["version"]] + [row]
    state_write(cfg["weekly_state_root"], state)


def record_outcome(cfg, result):
    """Persist only final weekly upgrade outcomes, outside the restored DB."""
    if not cfg.get("weekly") or cfg.get("mode") != "upgrade":
        return
    row = {"status": result["status"], "host": cfg["host"],
           "version": cfg["target_version"], "binary_sha256": cfg["target_binary_sha256"],
           "transaction": cfg["transaction"]}
    if row["status"] not in ("success", "failed", "aborted"):
        raise RuntimeError("generation outcome is invalid")
    validate_state({"schema": 1, "host": cfg["host"], "excluded": [], "passed": [row]}, cfg["host"])
    write_result(pathlib.Path(cfg["backup_dir"]) / "outcome.json", row)


def prune_generations(cfg):
    root = pathlib.Path(cfg["backup_root"])
    if root.is_symlink() or pathlib.Path(cfg["work_root"]).is_symlink():
        raise RuntimeError("generation roots must not be symlinks")
    pattern = r"[0-9]{8}T[0-9]{6}[+]0900-from-[0-9]+[.][0-9]+[.][0-9]+"
    recorded = []
    for path in root.iterdir():
        if path.is_symlink() or not path.is_dir() or not re.fullmatch(pattern, path.name):
            continue
        outcome = path / "outcome.json"
        if outcome.is_symlink() or not outcome.exists():
            continue  # Legacy and indeterminate generations are protected.
        value = json.loads(outcome.read_text())
        if not isinstance(value, dict) or value.get("status") not in ("success", "failed", "aborted"):
            raise RuntimeError("generation outcome is invalid")
        validate_state({"schema": 1, "host": cfg["host"], "excluded": [], "passed": [value]}, cfg["host"])
        recorded.append((path, value["status"]))
    successes = sorted(p.name for p, status in recorded if status == "success")
    if len(successes) < 2:
        return
    cutoff = successes[-2]
    protected = {str(pathlib.Path(cfg["backup_dir"]).resolve())}
    for path, _status in recorded:
        if path.name >= cutoff or str(path.resolve()) in protected:
            continue
        shutil.rmtree(path)
        work = pathlib.Path(cfg["work_root"]) / path.name.split("-from-", 1)[0]
        if work.is_dir() and not work.is_symlink():
            shutil.rmtree(work)


def revoke_smoke(cfg):
    if not cfg.get("weekly") or cfg.get("host") != "quory" or not cfg.get("smoke"):
        return
    smoke = cfg["smoke"]
    path = pathlib.Path(smoke["token_file"])
    try:
        if path.exists():
            token = smoke_token(path)
            # No raw URL or exception can escape: the token occurs in the API path.
            smoke_api(smoke, token, "DELETE", "/user/tokens/" + urllib.parse.quote(token, safe=""),
                      time.monotonic() + smoke["api_timeout"])
    finally:
        path.unlink(missing_ok=True)


def assert_notifications_disabled(cfg):
    if not cfg.get("weekly") or cfg.get("host") != "ansy":
        return
    config = json.loads(pathlib.Path(cfg["config"]).read_text())
    if config.get("slack_alert") is not False:
        raise RuntimeError("ansy slack_alert must be false")
    with closing(sqlite3.connect(f"file:{cfg['db']}?mode=ro", uri=True)) as conn:
        rows = conn.execute("select alert from project where id=?", (cfg["weekly_project_id"],)).fetchall()
    if rows != [(0,)]:
        raise RuntimeError("ansy project alert must be zero")

def stop(service):
    run(["systemctl", "stop", service])
    if run(["systemctl", "is-active", service], check=False).stdout.strip() != "inactive":
        raise RuntimeError("Semaphore did not become inactive")


def start_and_verify(cfg, expected_version, expected_hash, expected_counts):
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    run(["systemctl", "start", cfg["service"]])
    deadline = time.monotonic() + int(cfg["health_timeout"])
    stable_since = None
    while time.monotonic() < deadline:
        active = run(
            ["systemctl", "is-active", cfg["service"]], check=False
        ).stdout.strip() == "active"
        healthy = http_ok(cfg["http_url"])
        if active and healthy:
            stable_since = stable_since or time.monotonic()
            if time.monotonic() - stable_since >= int(cfg["stability_seconds"]):
                break
        else:
            stable_since = None
        time.sleep(5)
    else:
        raise RuntimeError("service did not remain active and HTTP-healthy")
    if version(cfg["binary"]) != expected_version:
        raise RuntimeError("unexpected Semaphore version after restart")
    if sha256(cfg["binary"]) != expected_hash:
        raise RuntimeError("unexpected Semaphore edition/binary after restart")
    if counts(cfg["db"]) != expected_counts:
        raise RuntimeError("templates/schedules/active_schedules baseline changed")
    if not journal_markers_ok(cfg["service"], expected_version, started):
        raise RuntimeError("journal lacks target version or 'Server is running'")
    if not cfg.get("skip_reading_path_check", False):
        observed = consumer_query_ok(
            cfg["query_command"],
            cfg["query_user"],
            cfg["service_owner"],
            cfg["query_baseline_keys"],
        )
        cfg.setdefault("_reading_path_observations", []).append({"version": expected_version, **observed})


def restore(cfg):
    if not cfg.get("skip_reading_path_check", False):
        require_query_baseline(cfg.get("query_baseline_keys"))
    # Binary restore intentionally bypasses dpkg so recovery does not depend on
    # package-manager state. Report the temporary bookkeeping mismatch to the
    # operator; the next upgrade's forced reinstall reconciles it.
    stop(cfg["service"])
    shutil.copy2(pathlib.Path(cfg["backup_dir"]) / "semaphore.bin", cfg["binary"])
    saved_db = pathlib.Path(cfg["backup_dir"]) / "semaphore-final.db"
    saved_db_mtime = saved_db.stat().st_mtime
    restore_database(cfg, saved_db)
    # Record the snapshot timestamp from the file that was actually restored.
    # Do this immediately after the copy so later recovery errors cannot hide a
    # ledger rewind that has already happened.
    cfg["ledger_restored_at"] = datetime.fromtimestamp(
        saved_db_mtime, timezone(timedelta(hours=9))
    ).isoformat(timespec="seconds")
    start_and_verify(
        cfg,
        cfg["current_version"],
        cfg["current_binary_sha256"],
        cfg["baseline"],
    )
    assert_notifications_disabled(cfg)


def notify(webhook_file, title, message):
    path = pathlib.Path(webhook_file)
    try:
        webhook = path.read_text(encoding="utf-8").strip()
        body = json.dumps(
            {"link_names": 1, "text": f"*{title}*\n{message}", "attachments": [{"title": title, "fallback": title,
              "color": "good" if title.startswith("✅") else "warning" if title.startswith("⚠️") else "danger"}]}
        ).encode()
        request = urllib.request.Request(
            webhook, data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            if response.status != 200:
                raise RuntimeError(f"Slack returned HTTP {response.status}")
    finally:
        path.unlink(missing_ok=True)


def write_result(path, result):
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(json.dumps(result, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(target)
    directory_fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def write_result_best_effort(configured_path, result):
    """Try every result path without preventing the notification attempt."""
    errors = []
    for path in dict.fromkeys((configured_path, DEFAULT_RESULT_FILE)):
        try:
            write_result(path, result)
            return path, errors
        except Exception as error:
            errors.append(f"{path}: {error}"[:500])
    return None, errors


def main():
    for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, interrupted)
    cfg = {
        "mode": "unknown",
        "webhook_file": DEFAULT_WEBHOOK_FILE,
        "notification_suppress_marker": DEFAULT_SUPPRESS_MARKER,
        "result_file": DEFAULT_RESULT_FILE,
        "skip_notifications": False,
    }
    result = {"status": "failed", "mode": "unknown", "error": "unexpected exit"}
    exit_code = 1
    rollback_recovery = None
    boundary_crossed = False
    result["service_stop_attempted"] = False
    try:
        if len(sys.argv) != 2:
            raise RuntimeError("usage: semaphore-upgrade-detached <config.json>")
        loaded = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise RuntimeError("transaction configuration is not an object")
        cfg.update(loaded)
        result["mode"] = cfg["mode"]
        # Observed transaction state, not the exception type, drives safety
        # reporting. Rollback does not mutate the binary before its boundary.
        result["binary_unchanged"] = cfg["mode"] == "rollback"
        result["reading_path_check"] = (
            "skipped" if cfg.get("skip_reading_path_check", False) else "pending"
        )
        # The unit can be active while waiting here. Ansible can finish and
        # Semaphore can persist the launching row before any service stop.
        wait_for_jobs(cfg)
        if cfg.get("weekly") and cfg.get("host") == "quory" and cfg["mode"] == "upgrade":
            try:
                checked_smoke(cfg, result, before_stop=True)
                wait_for_jobs(cfg)
            except Exception:
                raise BoundaryTimeout("旧版の確認ジョブを確認できないため中止します") from None
        assert_notifications_disabled(cfg)
        boundary_crossed = True
        if cfg["mode"] == "upgrade":
            result["service_stop_attempted"] = True
            stop(cfg["service"])
            final_db = pathlib.Path(cfg["backup_dir"]) / "semaphore-final.db"
            sqlite_backup(cfg["db"], final_db)
            start_and_verify(
                cfg,
                cfg["target_version"],
                cfg["target_binary_sha256"],
                cfg["baseline"],
            )
            checked_smoke(cfg, result)
            record_success(cfg)
            result = {
                **({"precheck": result["precheck"]} if "precheck" in result else {}),
                **({"smoke_attempts": result["smoke_attempts"]} if "smoke_attempts" in result else {}),
                **({"smoke": result["smoke"]} if "smoke" in result else {}),
                "status": "success",
                "mode": "upgrade",
                "version": cfg["target_version"],
                "reading_path_check": "skipped" if cfg.get("skip_reading_path_check", False) else "passed",
            }
        elif cfg["mode"] == "rollback":
            if not cfg.get("skip_reading_path_check", False):
                require_query_baseline(cfg.get("query_baseline_keys"))
            current = pathlib.Path(cfg["pre_rollback_dir"])
            rollback_recovery = {
                "version": version(cfg["binary"]),
                "sha256": sha256(cfg["binary"]),
                "counts": counts(cfg["db"]),
            }
            # The saved upgrade target need not be the version currently
            # running when an older rollback generation is selected.
            cfg["report_from_version"] = rollback_recovery["version"]
            cfg["report_from_edition"] = (
                cfg["target_edition"] if rollback_recovery["sha256"] == cfg["target_binary_sha256"]
                else cfg["current_edition"] if rollback_recovery["sha256"] == cfg["current_binary_sha256"]
                else "不明（保存済みhashと不一致）"
            )
            sqlite_backup(cfg["db"], current / "semaphore.db")
            shutil.copy2(cfg["binary"], current / "semaphore.bin")
            exclude_before_restore(cfg, rollback_recovery["version"])
            result["binary_unchanged"] = False
            result["service_stop_attempted"] = True
            restore(cfg)
            result = {
                "status": "success",
                "mode": "rollback",
                "version": cfg["current_version"],
                "dpkg_bookkeeping": DPKG_BOOKKEEPING_NOTE,
                "rollback_verification": ROLLBACK_VERIFICATION,
                "reading_path_check": "skipped" if cfg.get("skip_reading_path_check", False) else "passed",
            }
        else:
            raise RuntimeError("invalid transaction mode")
        exit_code = 0
    except Exception as error:
        result["error"] = str(error)[:500]
        if not boundary_crossed:
            try:
                if cfg.get("mode") == "upgrade":
                    undo_install_without_stop(cfg)
                    result["binary_restored"] = True
                    result["dpkg_bookkeeping"] = DPKG_BOOKKEEPING_NOTE
                if isinstance(error, BoundaryTimeout):
                    result["status"] = "aborted"
                    exit_code = 0
            except Exception as recovery_error:
                result["recovery_error"] = str(recovery_error)[:500]
        elif cfg.get("mode") == "upgrade":
            try:
                exclude_before_restore(cfg, cfg["target_version"])
                restore(cfg)
                result["rollback"] = "success"
                result["rollback_verification"] = ROLLBACK_VERIFICATION
                result["dpkg_bookkeeping"] = DPKG_BOOKKEEPING_NOTE
            except Exception as rollback_error:
                result["rollback"] = "failed"
                result["rollback_error"] = str(rollback_error)[:500]
        elif cfg.get("mode") == "rollback" and rollback_recovery:
            try:
                stop(cfg["service"])
                current = pathlib.Path(cfg["pre_rollback_dir"])
                shutil.copy2(current / "semaphore.bin", cfg["binary"])
                restore_database(cfg, current / "semaphore.db")
                recovery_cfg = dict(
                    cfg, query_baseline_keys=cfg.get("pre_rollback_query_baseline_keys"),
                    _reading_path_observations=cfg.setdefault("_reading_path_observations", []),
                )
                start_and_verify(
                    recovery_cfg,
                    rollback_recovery["version"],
                    rollback_recovery["sha256"],
                    rollback_recovery["counts"],
                )
                result["pre_rollback_recovery"] = "success"
            except Exception as recovery_error:
                result["pre_rollback_recovery"] = "failed"
                result["recovery_error"] = str(recovery_error)[:500]
    finally:
        if cfg.get("_exclusion_error"):
            result["exclusion_error"] = cfg["_exclusion_error"]
            result["status"] = "failed"
            result.setdefault("error", cfg["_exclusion_error"])
            exit_code = 1
        if cfg.get("transaction"):
            result.update(transaction=cfg["transaction"], host=cfg["host"],
                          binary_sha256=cfg["target_binary_sha256"])
        try:
            revoke_smoke(cfg)
        except Exception:
            result["token_cleanup"] = "failed; token file removed; expiry remains enforced"
            result["status"] = "failed"
            exit_code = 1
        try:
            record_outcome(cfg, result)
            if cfg.get("weekly") and cfg.get("mode") == "upgrade" and result["status"] == "success":
                prune_generations(cfg)
        except Exception:
            result["status"] = "failed"
            result["outcome_error"] = "weekly outcome recording or pruning failed"
            result.setdefault("error", result["outcome_error"])
            exit_code = 1
            # A cleanup failure must not leave this generation marked success.
            try:
                record_outcome(cfg, result)
            except Exception:
                pass  # Report failure below; an unreadable outcome blocks pruning.
        if cfg.get("_reading_path_observations"):
            result["reading_path_observations"] = cfg["_reading_path_observations"]
        title, message = notification_text(cfg, result)
        marker = pathlib.Path(cfg.get("notification_suppress_marker", DEFAULT_SUPPRESS_MARKER))
        suppressed = bool(cfg.get("skip_notifications", False)) or marker.exists()
        result["notification"] = {
            "suppressed": suppressed,
            "title": title,
            "message": message,
        }
        try:
            print(json.dumps({"notification": result["notification"]}, sort_keys=True), flush=True)
        except Exception:
            pass
        result_file, result_write_errors = write_result_best_effort(
            cfg.get("result_file", DEFAULT_RESULT_FILE), result
        )
        if suppressed:
            try:
                pathlib.Path(cfg.get("webhook_file", DEFAULT_WEBHOOK_FILE)).unlink(missing_ok=True)
            except Exception:
                pass
        else:
            try:
                notify(cfg.get("webhook_file", DEFAULT_WEBHOOK_FILE), title, message)
                result["notification"]["sent"] = True
            except Exception as notify_error:
                result["notification"]["sent"] = False
                result["notification"]["error"] = str(notify_error)[:500]
        if result_write_errors:
            result["result_write_errors"] = result_write_errors
        write_result_best_effort(result_file or DEFAULT_RESULT_FILE, result)
        try:
            marker.unlink(missing_ok=True)
        except Exception:
            pass
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
