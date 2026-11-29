#!/bin/bash
# watch-config-facts.sh — Proxmox Watch 用「構成の事実」収集(読み取りのみ、何も変更しない)
#
# 使い方(全ホスト共通。PVE ノードは root で実行):
#   watch-config-facts.sh            # このホストの section: config ブロックを出力
#   watch-config-facts.sh --cluster  # PVE ノード1台だけで実行。section: cluster_features ブロックも出力
#
# 出力: 「---8<---」行で区切った key: value ブロック。1ブロック = Notion のコードブロック1個。
#       各ブロックの1行目は必ず section: <名前>(パッケージブロックと区別するため)。
# 値の約束(稼働バージョン v2 と同じ): none = 取れて0件 / unknown = 取れなかった / n/a = このホストでは意味がない
# 失敗しても止まらず、その項目を unknown にして exit 0。

set -u
export LC_ALL=C

HOST="$(hostname -s)"
NOW="$(date +%Y-%m-%dT%H:%M:%S%:z)"
SEP='---8<---'
IS_PVE=0; command -v pvesh >/dev/null 2>&1 && IS_PVE=1
CLUSTER=0; [ "${1:-}" = "--cluster" ] && CLUSTER=1

pkgver() { # インストール済みなら版、無ければ not-installed
  local v; v="$(dpkg-query -W -f='${db:Status-Abbrev}|${Version}' "$1" 2>/dev/null)" || { echo not-installed; return; }
  case "$v" in ii*) echo "${v#*|}";; *) echo not-installed;; esac
}
sysv() { sysctl -n "$1" 2>/dev/null || echo unknown; }
pjson() { # pvesh の JSON を perl で整形(JSON モジュールは PVE に標準で入っている)
  local path="$1" code="$2"; shift 2; local out
  out="$(pvesh get "$path" "$@" --output-format json 2>/dev/null)" || { echo unknown; return; }
  printf '%s' "$out" | perl -MJSON -0777 -ne "my \$d=decode_json(\$_); $code" 2>/dev/null || echo unknown
}

# ---------------- section: config(全ホスト) ----------------
config_block() {
  local listen ext loc nics nfsd nfsver logins adm stale

  # 待受 TCP。loopback(IPv4 / ::1)だけのものは localhost 側へ
  listen="$(ss -Hltnp 2>/dev/null | perl -ne '
      my @f=split; my ($addr,$port)=$f[3]=~/^(.*):(\d+)$/; next unless defined $port;
      my ($p)=/users:\(\("([^"]+)"/; $p//="?";
      my $k=($addr=~/^(127\.|\[::1\]|::1)/)?"loc":"ext"; $h{$k}{"$port($p)"}=1;
      END{ for my $k (qw(ext loc)) { print "$k=",join(",",sort {($a=~/(\d+)/)[0]<=>($b=~/(\d+)/)[0]} keys %{$h{$k}||{}}),"\n" } }')"
  ext="$(sed -n 's/^ext=//p' <<<"$listen")"; loc="$(sed -n 's/^loc=//p' <<<"$listen")"
  [ -z "$listen" ] && { ext=unknown; loc=unknown; }

  # 物理 NIC ごとの RX キュー数と RPS(NoisyTCP 系の成立条件)
  nics=""
  local n q rps
  for n in /sys/class/net/*; do
    [ -e "$n/device" ] || continue
    q="$(ls -d "$n"/queues/rx-* 2>/dev/null | wc -l)"
    rps=off; grep -qv '^[0,]*$' "$n"/queues/rx-*/rps_cpus 2>/dev/null && rps=on
    nics+="${n##*/}(rxq=$q,rps=$rps),"
  done
  nics="${nics%,}"

  # カーネル NFS サーバー(nfsd)
  nfsd="$(systemctl is-active nfs-server 2>/dev/null)"; nfsd="${nfsd:-unknown}"
  nfsver="none"; [ -r /proc/fs/nfsd/versions ] && nfsver="$(tr ' ' ',' </proc/fs/nfsd/versions)"

  # ログインできる非 root ユーザー(uid>=1000、シェルが nologin/false 以外)と adm グループ
  logins="$(getent passwd 2>/dev/null | awk -F: '$3>=1000 && $3<65534 && $7!~/(nologin|false)$/ {print $1}' | paste -sd, -)"
  adm="$(getent group adm 2>/dev/null | cut -d: -f4)"

  # 削除済み(=更新で置き換わった)ライブラリ/実行ファイルを掴んだままのプロセス。root でないと他人のプロセスは見えない
  if [ "$(id -u)" = 0 ]; then
    stale="$(for p in /proc/[0-9]*; do
        if grep -qE '(\.so[.0-9]*|/s?bin/[^ ]+) \(deleted\)$' "$p/maps" 2>/dev/null \
           || readlink "$p/exe" 2>/dev/null | grep -v '^/memfd:' | grep -q ' (deleted)$'; then
          cat "$p/comm" 2>/dev/null
        fi
      done | sort -u | paste -sd, -)"
    stale="${stale:-none}"
  else
    stale=unknown
  fi

  echo "$SEP"
  echo "section: config"
  echo "node: $HOST"
  echo "status: ok"
  echo "collected_at: $NOW"
  echo "listening_tcp_external: ${ext:-none}"
  echo "listening_tcp_localhost: ${loc:-none}"
  echo "processes_with_deleted_files: $stale"
  echo "nfs_server: $nfsd"
  echo "nfsd_versions: $nfsver"
  echo "net_ipv4_tcp_syncookies: $(sysv net.ipv4.tcp_syncookies)"
  echo "net_mptcp_enabled: $(sysv net.mptcp.enabled)"
  echo "net_ipv4_tcp_migrate_req: $(sysv net.ipv4.tcp_migrate_req)"
  echo "kernel_unprivileged_userns_clone: $(sysv kernel.unprivileged_userns_clone)"
  echo "nic_rx: ${nics:-none}"
  echo "local_login_users_nonroot: ${logins:-none}"
  echo "adm_group_members: ${adm:-none}"
  echo "pkg_python3_mako: $(pkgver python3-mako)"
  echo "pkg_nfs_kernel_server: $(pkgver nfs-kernel-server)"
}

# ---------------- section: cluster_features(PVE、1台だけ) ----------------
cluster_block() {
  local f unpriv=0 priv=0 oci=0 ci=0 cipw=0 fwon fwlog ceph
  for f in /etc/pve/nodes/*/lxc/*.conf; do
    [ -e "$f" ] || continue
    # スナップショット節([...])より前だけ見る。unprivileged 未指定は特権コンテナ
    if awk '/^\[/{exit} /^unprivileged:[[:space:]]*1/{x=1} END{exit !x}' "$f"; then unpriv=$((unpriv+1)); else priv=$((priv+1)); fi
    # OCI イメージ由来コンテナの目印(仮説: entrypoint 行)。実機で要確認
    awk '/^\[/{exit} /^entrypoint:/{x=1} END{exit !x}' "$f" && oci=$((oci+1))
  done
  for f in /etc/pve/nodes/*/qemu-server/*.conf; do
    [ -e "$f" ] || continue
    awk '/^\[/{exit} /cloudinit|^cicustom:|^ciuser:/{x=1} END{exit !x}' "$f" && ci=$((ci+1))
    awk '/^\[/{exit} /^cipassword:/{x=1} END{exit !x}' "$f" && cipw=$((cipw+1))
  done
  fwon="$(awk '/^\[OPTIONS\]/{o=1;next} /^\[/{o=0} o&&/^enable:/{print $2}' /etc/pve/firewall/cluster.fw 2>/dev/null)"
  fwlog="$(grep -hE '^log_level_(in|out|forward):' /etc/pve/nodes/*/host.fw 2>/dev/null | sort -u | paste -sd, -)"
  ceph=no; [ -e /etc/pve/ceph.conf ] && ceph=yes

  echo "$SEP"
  echo "section: cluster_features"
  echo "scope: cluster"
  echo "status: ok"
  echo "collected_on: $HOST"
  echo "collected_at: $NOW"
  echo "sdn_zones: $(pjson /cluster/sdn/zones 'print join(",", map {"$_->{type}:$_->{zone}"} @$d) || "none"')"
  echo "frr_service: $(systemctl is-active frr 2>/dev/null || true)"
  echo "storage: $(pjson /storage 'my %t; push @{$t{$_->{type}}}, $_->{storage} for @$d; print join(",", map {"$_(".join("|",sort @{$t{$_}}).")"} sort keys %t) || "none"')"
  echo "ceph_cluster_configured: $ceph"
  echo "guests: $(pjson /cluster/resources 'my %c=(qemu=>0,lxc=>0); $c{$_->{type}}++ for @$d; print "qemu=$c{qemu},lxc=$c{lxc}"' --type vm)"
  echo "lxc_unprivileged: $unpriv"
  echo "lxc_privileged: $priv"
  echo "lxc_oci_hint: $oci"
  echo "vms_with_cloudinit: $ci"
  echo "vms_with_cipassword: $cipw"
  echo "firewall_cluster_enabled: ${fwon:-0}"
  echo "firewall_host_log_levels: ${fwlog:-none}"
  echo "pve_users_nonroot: $(pjson /access/users 'print join(",", map {$_->{userid}.(($_->{enable}//1) ? "" : "(disabled)")} grep {$_->{userid} ne "root\@pam"} @$d) || "none"' --full 1)"
  echo "api_tokens: $(pjson /access/users 'my @t; for my $u (@$d){ push @t, map {"$u->{userid}!$_->{tokenid}".($_->{privsep} ? "" : "(no-privsep)")} @{$u->{tokens}||[]} } print join(",",@t) || "none"' --full 1)"
  echo "acl: $(pjson /access/acl 'print join("; ", map {"$_->{path} $_->{type}:$_->{ugid} $_->{roleid}"} @$d) || "none"')"
}

config_block
if [ "$CLUSTER" = 1 ]; then
  if [ "$IS_PVE" = 1 ]; then cluster_block
  else printf '%s\nsection: cluster_features\nscope: cluster\nstatus: error\ncollected_on: %s\ncollected_at: %s\n' "$SEP" "$HOST" "$NOW"; fi
fi
exit 0
