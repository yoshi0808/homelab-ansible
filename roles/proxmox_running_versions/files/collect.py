#!/usr/bin/env python3
"""Collect OS/package observations only; classification belongs to Ansible."""
import datetime
import gzip
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo


PVE_KERNEL = re.compile(r"^proxmox-kernel-[0-9].*-pve(?:-signed)?$")
UBUNTU_KERNEL = re.compile(r"^linux-image-[0-9].*$")
PVE_MANAGER = re.compile(r"^pve-manager/([^/\s]+)", re.MULTILINE)
COMMAND_TIMEOUT_SECONDS = 30


class CollectionError(Exception):
    """An expected failure represented as a static, non-secret code."""


class CollectionTimeout(CollectionError):
    """A bounded command failed; cluster collection can try the other node."""


def run(*argv):
    try:
        result = subprocess.run(argv, text=True, capture_output=True, check=False, timeout=COMMAND_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise CollectionTimeout("command_timeout") from None
    if result.returncode != 0:
        raise CollectionError("command_failed")
    return result.stdout


def newer(left, right):
    result = subprocess.run(["dpkg", "--compare-versions", left, "gt", right], check=False)
    if result.returncode not in (0, 1):
        raise CollectionError("version_compare_failed")
    return result.returncode == 0


def installed_kernel_version(rows, is_pve):
    matcher = PVE_KERNEL if is_pve else UBUNTU_KERNEL
    candidates = []
    for row in rows.splitlines():
        fields = row.split("\t")
        if len(fields) != 3:
            continue
        status, package, version = fields[0].strip(), fields[1].split(":", 1)[0], fields[2]
        if status == "ii" and matcher.fullmatch(package):
            candidates.append(version)
    if not candidates:
        raise CollectionError("kernel_candidates_missing")
    result = candidates[0]
    for candidate in candidates[1:]:
        if newer(candidate, result):
            result = candidate
    return result


def os_release():
    values = {}
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value.strip().strip('"')
    except OSError as exc:
        raise CollectionError("os_release_unreadable") from exc
    if values.get("ID") not in ("debian", "ubuntu") or not values.get("VERSION_ID"):
        raise CollectionError("os_unsupported")
    return values["ID"] + "-" + values["VERSION_ID"], values["ID"] == "debian"


def installed_packages():
    rows = run("dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${binary:Package}\t${Version}\n", "*")
    result = []
    for row in rows.splitlines():
        fields = row.split("\t")
        if len(fields) == 3 and fields[0].strip() == "ii":
            result.append((fields[1].split(":", 1)[0], fields[2]))
    if not result:
        raise CollectionError("packages_missing")
    return result


def parse_policy(text, installed):
    """Identify candidate/install versions offered by a Proxmox apt origin."""
    result = {name: {"name": name, "installed": version, "candidate": "", "proxmox_origin": False}
              for name, version in installed}
    current, version = None, None
    for line in text.splitlines():
        if line and not line.startswith((" ", "\t")) and line.endswith(":") and line[:-1].split(":", 1)[0] in result:
            current, version = line[:-1].split(":", 1)[0], None
            continue
        if current not in result:
            continue
        match = re.match(r"\s*Installed:\s*(\S+)", line)
        if match:
            continue
        match = re.match(r"\s*Candidate:\s*(\S+)", line)
        if match:
            result[current]["candidate"] = "" if match.group(1) == "(none)" else match.group(1)
            continue
        match = re.match(r"\s*(?:\*\*\*\s*)?(\S+)(?:\s+\d+)?\s*$", line)
        if match and not line.lstrip().startswith(("http", "file:")):
            version = match.group(1)
            continue
        if version and "proxmox" in line.lower() and version in (result[current]["installed"], result[current]["candidate"]):
            result[current]["proxmox_origin"] = True
    return list(result.values())


def package_records(installed):
    names = [name for name, _ in installed]
    # apt-cache reads existing metadata only; it never runs apt update.
    policy = run("apt-cache", "policy", *names)
    return parse_policy(policy, installed)


def stale_libraries(deleted=None):
    """Match homelab-stale-libs: deleted mappings excluding volatile paths."""
    excluded = ("/memfd:", "/dev/", "/tmp/", "/var/tmp/", "/run/")
    result = defaultdict(set)
    if deleted is not None:
        deleted.update(names=set(), readable=os.geteuid() == 0)
    try:
        entries = list(os.scandir("/proc"))
    except OSError as exc:
        raise CollectionError("proc_unreadable") from exc
    for entry in entries:
        if not entry.name.isdecimal():
            continue
        try:
            name = Path("/proc", entry.name, "comm").read_text(encoding="utf-8", errors="replace").strip()
            cgroup = Path("/proc", entry.name, "cgroup").read_text(encoding="utf-8", errors="replace")
            unit_match = re.search(r"([^/]+\.service)(?:$|/)", cgroup, re.MULTILINE)
            process = "{}({})".format(name, unit_match.group(1)) if unit_match else name
            for line in Path("/proc", entry.name, "maps").read_text(encoding="utf-8", errors="surrogateescape").splitlines():
                fields = line.split(maxsplit=5)
                if len(fields) < 6 or not fields[5].endswith(" (deleted)"):
                    continue
                library = fields[5][:-10]
                if deleted is not None and re.search(r"(?:\.so[.0-9]*|/s?bin/[^ ]+)$", library):
                    deleted["names"].add(name)
                if library.startswith("/") and not library.startswith(excluded):
                    result[library].add(process)
            if deleted is not None:
                try:
                    executable = os.readlink("/proc/{}/exe".format(entry.name))
                    if executable.endswith(" (deleted)") and not executable.startswith("/memfd:"):
                        deleted["names"].add(name)
                except (FileNotFoundError, ProcessLookupError):
                    pass  # Kernel threads have no exe; exited processes are normal.
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            if deleted is not None:
                deleted["readable"] = False
    return [{"library": library, "processes": sorted(processes)} for library, processes in sorted(result.items())]


def observed(function, *args, propagate_timeout=False):
    """Represent failed optional observations without exposing command output."""
    try:
        return function(*args)
    except CollectionTimeout:
        if propagate_timeout:
            raise
        return "unknown"
    except (CollectionError, OSError, ValueError, KeyError, TypeError):
        return "unknown"


def joined(values, separator=","):
    return separator.join(values) or "none"


def optional_text(path):
    """Absence means no setting; permission and I/O errors propagate."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def service_state(name):
    # is-active returns nonzero for valid inactive/failed/not-found states too.
    result = subprocess.run(["systemctl", "is-active", name], text=True, capture_output=True, check=False)
    value = result.stdout.strip()
    states = {"active", "reloading", "inactive", "failed", "activating", "deactivating", "maintenance", "unknown"}
    if value not in states or result.returncode not in (0, 3, 4):
        raise CollectionError("service_state_unavailable")
    return value


def listening_tcp():
    groups = [set(), set()]
    for line in run("ss", "-Hltnp").splitlines():
        fields = line.split()
        if len(fields) < 4:
            raise CollectionError("ss_invalid")
        address, port = fields[3].rsplit(":", 1)
        if not port.isdecimal():
            raise CollectionError("ss_invalid")
        process = re.search(r'users:\(\("([^"]+)"', line)
        value = "{}({})".format(port, process.group(1) if process else "?")
        local = address.startswith("127.") or address in ("[::1]", "::1")
        groups[int(local)].add(value)
    return tuple(joined(sorted(group, key=lambda value: (int(value.split("(")[0]), value))) for group in groups)


def nic_rx(root="/sys/class/net"):
    values = []
    for nic in sorted(Path(root).iterdir()):
        try:
            (nic / "device").stat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        queues = sorted(path for path in (nic / "queues").iterdir() if path.name.startswith("rx-"))
        masks = [(queue / "rps_cpus").read_text(encoding="utf-8").strip() for queue in queues]
        enabled = any(re.search(r"[^0,]", mask) for mask in masks)
        values.append("{}(rxq={},rps={})".format(nic.name, len(queues), "on" if enabled else "off"))
    return joined(values)


def local_login_users():
    users = []
    for row in run("getent", "passwd").splitlines():
        fields = row.split(":")
        if len(fields) != 7:
            raise CollectionError("passwd_invalid")
        if 1000 <= int(fields[2]) < 65534 and not re.search(r"(?:nologin|false)$", fields[6]):
            users.append(fields[0])
    return joined(users)


def adm_members():
    fields = run("getent", "group", "adm").strip().split(":")
    if len(fields) != 4:
        raise CollectionError("group_invalid")
    return fields[3] or "none"


def config_values(installed, timestamp, deleted):
    """Collect the handoff's ordered config keys; never return raw passwd data."""
    ports = observed(listening_tcp)
    nfs_versions = observed(optional_text, "/proc/fs/nfsd/versions")
    packages = dict(installed) if installed is not None else None
    values = {
        "collected_at": timestamp,
        "listening_tcp_external": ports[0] if isinstance(ports, tuple) else "unknown",
        "listening_tcp_localhost": ports[1] if isinstance(ports, tuple) else "unknown",
        "processes_with_deleted_files": joined(sorted(deleted["names"])) if deleted.get("readable") else "unknown",
        "nfs_server": observed(service_state, "nfs-server"),
        "nfsd_versions": nfs_versions.strip().replace(" ", ",") if nfs_versions else "none",
    }
    for key in ("net.ipv4.tcp_syncookies", "net.mptcp.enabled", "net.ipv4.tcp_migrate_req", "kernel.unprivileged_userns_clone"):
        values[key.replace(".", "_")] = observed(lambda name: run("sysctl", "-n", name).strip() or "unknown", key)
    values.update({
        "nic_rx": observed(nic_rx),
        "local_login_users_nonroot": observed(local_login_users),
        "adm_group_members": observed(adm_members),
        "pkg_python3_mako": packages.get("python3-mako", "not-installed") if packages is not None else "unknown",
        "pkg_nfs_kernel_server": packages.get("nfs-kernel-server", "not-installed") if packages is not None else "unknown",
    })
    return values


def pve_json(path, *args):
    value = json.loads(run("pvesh", "get", path, *args, "--output-format", "json"))
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise CollectionError("pvesh_invalid")
    return value


def api_tokens(users):
    values = []
    for user in users:
        tokens = user["tokens"]  # Missing is an incompatible response, not zero tokens.
        if tokens is None:
            continue
        if not isinstance(tokens, list):
            raise CollectionError("tokens_invalid")
        for token in tokens:
            token_id = token["tokenid"]
            privsep = token["privsep"]
            if not isinstance(token_id, str) or not token_id or privsep not in (0, 1):
                raise CollectionError("token_invalid")
            suffix = "(no-privsep)" if privsep == 0 else ""
            values.append("{}!{}{}".format(user["userid"], token_id, suffix))
    return joined(values)


def node_config_texts(relative, root="/etc/pve/nodes"):
    texts = []
    for node in sorted(Path(root).iterdir()):
        if relative in ("lxc", "qemu-server"):
            directory = node / relative
            try:
                paths = sorted(path for path in directory.iterdir() if path.name.endswith(".conf"))
            except FileNotFoundError:
                continue
            texts.extend(path.read_text(encoding="utf-8").split("\n[", 1)[0] for path in paths)
        else:
            text = optional_text(node / relative)
            if text is not None:
                texts.append(text)
    return texts


def firewall_enabled(path="/etc/pve/firewall/cluster.fw"):
    text = optional_text(path)
    options, value = False, "0"
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("["):
            options = line == "[OPTIONS]"
        elif options and line.startswith("enable:"):
            value = line.split(":", 1)[1].strip()
            if value not in ("0", "1"):
                raise CollectionError("firewall_invalid")
    return value


def ceph_configured(path="/etc/pve/ceph.conf"):
    try:
        Path(path).stat()
    except FileNotFoundError:
        return "no"
    return "yes"


def storage_values(rows):
    storage = defaultdict(list)
    for row in rows:
        storage[row["type"]].append(row["storage"])
    return joined("{}({})".format(kind, "|".join(sorted(names))) for kind, names in sorted(storage.items()))


def guest_values(rows):
    counts = {"qemu": 0, "lxc": 0}
    for row in rows:
        if row["type"] in counts:
            counts[row["type"]] += 1
    return "qemu={qemu},lxc={lxc}".format(**counts)


def config_count(texts, pattern):
    if not isinstance(texts, list):
        return "unknown"
    return str(sum(bool(re.search(pattern, text, re.MULTILINE)) for text in texts))


def host_log_levels():
    return joined(sorted({line for text in node_config_texts("host.fw")
                          for line in text.splitlines() if re.match(r"^log_level_(in|out|forward):", line)}))


def pve_users(users):
    return joined(row["userid"] + ("" if row.get("enable", 1) else "(disabled)")
                  for row in users if row["userid"] != "root@pam")


def acl_values():
    return joined(("{} {}:{} {}".format(row["path"], row["type"], row["ugid"], row["roleid"])
                   for row in pve_json("/access/acl")), "; ")


def require_pve_node():
    """Reject non-PVE hosts and an unavailable PVE cluster filesystem."""
    if not PVE_MANAGER.search(run("pveversion")) or not Path("/etc/pve/nodes").is_dir():
        raise CollectionError("cluster_host_not_pve")


def cluster_values():
    """Project only allowlisted API/config facts; token secrets are discarded."""
    require_pve_node()
    # A stuck API command must reach main's failed observation so Ansible
    # tries the other PVE node. Ordinary per-key failures remain unknown.
    users = observed(pve_json, "/access/users", "--full", "1", propagate_timeout=True)
    lxc = observed(node_config_texts, "lxc")
    qemu = observed(node_config_texts, "qemu-server")
    unprivileged = sum(bool(re.search(r"^unprivileged:\s*1\s*$", text, re.MULTILINE)) for text in lxc) if isinstance(lxc, list) else None
    return {
        "collected_on": run("hostname", "-s").strip(),
        "collected_at": datetime.datetime.now(ZoneInfo("Asia/Tokyo")).isoformat(timespec="seconds"),
        "sdn_zones": observed(lambda: joined("{}:{}".format(row["type"], row["zone"]) for row in pve_json("/cluster/sdn/zones")), propagate_timeout=True),
        "frr_service": observed(service_state, "frr"),
        "storage": observed(lambda: storage_values(pve_json("/storage")), propagate_timeout=True),
        "ceph_cluster_configured": observed(ceph_configured),
        "guests": observed(lambda: guest_values(pve_json("/cluster/resources", "--type", "vm")), propagate_timeout=True),
        "lxc_unprivileged": str(unprivileged) if unprivileged is not None else "unknown",
        "lxc_privileged": str(len(lxc) - unprivileged) if unprivileged is not None else "unknown",
        "vms_with_cloudinit": config_count(qemu, r"cloudinit|^cicustom:|^ciuser:"),
        "vms_with_cipassword": config_count(qemu, r"^cipassword:"),
        "firewall_cluster_enabled": observed(firewall_enabled),
        "firewall_host_log_levels": observed(host_log_levels),
        "pve_users_nonroot": observed(pve_users, users) if isinstance(users, list) else "unknown",
        "api_tokens": observed(api_tokens, users) if isinstance(users, list) else "unknown",
        "acl": observed(acl_values, propagate_timeout=True),
    }


def history(paths=None):
    """Read current and rotated apt history; optional paths are test-only input."""
    parts = []
    paths = paths or (Path("/var/log/apt/history.log.1.gz"), Path("/var/log/apt/history.log"))
    for path in paths:
        try:
            if path.suffix == ".gz":
                parts.append(gzip.open(path, "rt", encoding="utf-8", errors="replace").read())
            else:
                parts.append(path.read_text(encoding="utf-8", errors="replace"))
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise CollectionError("apt_history_unreadable") from exc
    return "\n\n".join(parts)


def old_qemu_vmids(qm_list, process_rows, executable_by_pid):
    """Return running VMIDs whose QEMU executable was replaced after start."""
    try:
        running = set()
        for row in qm_list.splitlines()[1:]:
            fields = row.split()
            if len(fields) >= 3 and fields[0].isdigit() and fields[2] == "running":
                running.add(fields[0])
        process_vmids = {}
        for row in process_rows.splitlines():
            fields = row.strip().split(maxsplit=1)
            if len(fields) != 2 or not fields[0].isdigit():
                continue
            match = re.search(r"(?:^|\s)-id\s+(\d+)(?:\s|$)", fields[1])
            if match and match.group(1) in running:
                process_vmids[match.group(1)] = fields[0]
        if set(process_vmids) != running:
            raise CollectionError("qemu_process_missing")
        old = []
        for vmid, pid in process_vmids.items():
            executable = executable_by_pid[pid]
            if not isinstance(executable, str):
                raise CollectionError("qemu_executable_invalid")
            if executable.endswith(" (deleted)"):
                old.append(vmid)
        return "{}{}".format(len(old), " ({})".format(",".join(sorted(old, key=int))) if old else "")
    except (CollectionError, KeyError, TypeError, ValueError):
        return "unknown"


def running_qemu_executables():
    """Observe running QEMU executable links without interpreting package versions."""
    qm_list = run("qm", "list")
    process_rows = run("ps", "-eo", "pid=,args=")
    executable_by_pid = {}
    for row in process_rows.splitlines():
        fields = row.strip().split(maxsplit=1)
        if len(fields) != 2 or not fields[0].isdigit():
            continue
        if not re.search(r"(?:^|\s)-id\s+\d+(?:\s|$)", fields[1]):
            continue
        try:
            executable_by_pid[fields[0]] = os.readlink("/proc/{}/exe".format(fields[0]))
        except OSError as exc:
            raise CollectionError("qemu_executable_unreadable") from exc
    return old_qemu_vmids(qm_list, process_rows, executable_by_pid)


def pve_values():
    values = {"pve_manager": "unknown", "repo": "unknown", "vms_on_old_qemu": "unknown"}
    try:
        manager = PVE_MANAGER.search(run("pveversion"))
        values["pve_manager"] = manager.group(1) if manager else "unknown"
    except CollectionError:
        pass
    try:
        repositories = set()
        for line in run("apt-cache", "policy").lower().splitlines():
            if "proxmox.com/debian/pve" not in line:
                continue
            if "pve-enterprise" in line:
                repositories.add("enterprise")
            if "pve-no-subscription" in line:
                repositories.add("no-subscription")
            if "pvetest" in line:
                repositories.add("test")
        values["repo"] = ",".join(sorted(repositories)) if repositories else "unknown"
    except CollectionError:
        pass
    try:
        values["vms_on_old_qemu"] = running_qemu_executables()
    except CollectionError:
        pass
    return values


def collect(role, installed, services, timestamp):
    os_name, _ = os_release()
    is_pve = role == "pve"
    kernel = run("uname", "-r").strip()
    owner = run("dpkg-query", "-S", "/boot/vmlinuz-" + kernel).strip().rsplit(": ", 1)[0]
    if not owner:
        raise CollectionError("kernel_owner_invalid")
    running_version = run("dpkg-query", "-W", "-f=${Version}", owner).strip()
    kernel_rows = run("dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${Package}\t${Version}\n", "*")
    if not isinstance(installed, list):
        raise CollectionError("packages_missing")
    values = {
        "os": os_name,
        "kernel_running": kernel,
        "kernel_installed": installed_kernel_version(kernel_rows, is_pve),
        "kernel_reboot_required": str(Path("/run/reboot-required").exists() or newer(installed_kernel_version(kernel_rows, is_pve), running_version)).lower(),
        "packages": package_records(installed),
        "collected_at": timestamp,
        "services": services if isinstance(services, list) else None,
    }
    if is_pve:
        values.update(pve_values())
        try:
            values["apt_history"] = history()
        except CollectionError:
            values["apt_history"] = None
    return values


def main():
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != "--cluster"):
        print(json.dumps({"ok": False, "error": "role_required"}))
        return
    if len(sys.argv) == 3:
        values = observed(cluster_values)
        print(json.dumps({"ok": isinstance(values, dict), "values": values}))
        return
    timestamp = datetime.datetime.now(ZoneInfo("Asia/Tokyo")).isoformat(timespec="seconds")
    installed = observed(installed_packages)
    deleted = {}
    services = observed(stale_libraries, deleted)
    if not isinstance(services, list):
        deleted["readable"] = False
    config = observed(config_values, installed if isinstance(installed, list) else None, timestamp, deleted)
    result = {"config": config}
    try:
        result.update(ok=True, values=collect(sys.argv[1], installed, services, timestamp))
    except CollectionError as exc:
        result.update(ok=False, error=str(exc))
    except (OSError, ValueError, UnicodeError):
        result.update(ok=False, error="collection_invalid")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
