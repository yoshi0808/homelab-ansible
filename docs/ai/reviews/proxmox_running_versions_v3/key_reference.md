# Proxmox Watch 稼働バージョン v3 キー一覧

このページはコードブロックだけで構成する。読み手は先頭ブロックの`state: complete`だけを有効なスナップショットとして扱う。`updating`は途中失敗または更新中であり、本文を読まない。

## ヘッダ

| キー | 意味 | 値域 |
|---|---|---|
| `schema_version` | 書式の版 | `3` |
| `state` | 更新原子性の状態 | `updating` / `complete` |
| `updated_at` | 完全な本文を確定した時刻 | `+09:00`付き ISO 8601、`updating`中は`unknown` |
| `status` | 6ノードのノードブロックだけを集約した結果(section の成否は含めない) | `ok` / `partial` / `error`、`updating`中は`unknown` |
| `node_count` | 固定対象数 | `6` |

## ノードブロック

順序は`pve1`、`pve2`、`quory`、`authy`、`monnie`、`ansy`で固定する。

| キー | 意味 | 値域 |
|---|---|---|
| `node` | inventory上のノード名 | 上記6値 |
| `status` | そのノードの収集結果 | `ok` / `unreachable` / `error` |
| `os` | OSと版 | `debian-<version>` / `ubuntu-<version>`、取得不能は`unknown` |
| `role` | 読み手の該当判定用の固定役割 | pve1/pve2=`pve`、quory=`qdevice`、authy=`radius`、monnie=`monitoring`、ansy=`dev` |
| `repo` | 有効なPVE apt repository | `enterprise` / `no-subscription` / `test`（複数はカンマ区切り）、非PVEは`n/a`、取得不能は`unknown` |
| `kernel_running` | `uname -r` | 文字列、取得不能は`unknown` |
| `kernel_installed` | dpkg版比較で最新の起動可能カーネル実体の版 | 文字列、取得不能は`unknown` |
| `kernel_reboot_required` | 新カーネルまたは`/run/reboot-required`による再起動要否 | `true` / `false`、取得不能は`unknown` |
| `services_restart_required` | 削除済みライブラリを保持するプロセス | 1ライブラリ1行。先頭行は`count=N; ライブラリ -> プロセス(unit)[, ...]`、2行目以降は`ライブラリ -> ...`。**`count=N`はライブラリの数**(プロセス数ではない)。1行に出すプロセスは最大10個で、超えた分は**その行の末尾**に`(+N more)`(N=省いたプロセス数)。行は最大20行で、超えた分は**独立した最終行**`(+N more)`(N=省いたライブラリ数)。unitを引けないプロセスはunitを省く。`none` / `unknown` |
| `last_apply_at` | pveの直近apply report時刻 | patch reportのJST基本形式を変換した`+09:00`付き ISO 8601 / `unknown`、非PVEは`n/a` |
| `last_apply_result` | 直近apply reportの結果 | `SUCCESS` / `FAILED` / `unknown`、非PVEは`n/a` |
| `reboot_required` | reportの`reboot_trigger`から導いた直近apply時の要否 | `true` / `false` / `unknown`、非PVEは`n/a` |
| `reboot_done` | reportの再起動実施値 | `true` / `false` / `unknown`、非PVEは`n/a` |
| `last_apply_upgraded` | 直近apply以降のapt upgrade | `パッケージ 旧->新`のカンマ区切り / `none` / `unknown`、非PVEは`n/a`。上限超過時は末尾`(+N more)` |
| `vms_on_old_qemu` | 起動後のQEMU更新を反映していないVM | running VMの`/proc/<pid>/exe`が` (deleted)`なら数える`N (VMID,VMID)` / `0` / `unknown`。版文字列は比較しない。非PVEは`n/a` |
| `pve_manager` | `pve-manager`版 | 文字列 / `unknown`、非PVEは`n/a` |
| `collected_at` | そのノードの収集時刻 | `+09:00`付き ISO 8601 / `unknown` |
| `package_count` | package blockの`part`行を除く行数 | 非負整数。到達不能・収集errorは`0` |

`status: unreachable`または`error`では、`node`、`status`、既知の`role`、`package_count: 0`以外を`unknown`にし、package blockは出さない。古い値を残さない。

## パッケージブロック

各ノードブロックの直後に0個以上置く。node blockとpackage blockはいずれもNotionの1 rich-text content上限より小さい1,900文字に収める。node blockが長くなる場合は`services_restart_required`、続いて`last_apply_upgraded`を`(+N more)`で短縮する。

| キー / 行 | 意味 | 値域 |
|---|---|---|
| `part` | package blockの通番 | `i/n` |
| `<package name>` | installed版と、異なるときだけcandidate版 | `<installed>` または `<installed> (candidate <candidate>)` |

PVEでは、installed版またはcandidate版がProxmox originのinstalled packageを全件載せる。ただし版ごとの`proxmox-kernel-<ABI>-pve` / `-signed`実体は除外し、kernel meta packageは残す。Debian固定一覧も載せる。Ubuntuではkernel meta packageと固定一覧のinstalled分を載せる。

`n/a`はそのノード種別に意味を持たないキーだけに使う。`none`は取得成功した空集合、`unknown`は取得不能・不正値・report不在を表す。

## section ブロックと並び

各ノードについて、ノード → パッケージ → services_restart(短縮がある場合だけ) → config の順。全6ノードの後に cluster_features を1つ置く(分割時はその全 part)。新しい種類は必ず `section: <名前>` から始まり、パッケージブロックは従来どおり `part: i/n` から始まる。section の行は `package_count` に数えない。

### services_restart

1行目 `section: services_restart`、2行目 `node: <名前>`、3行目 `part: i/n`。本文は先頭行 `count=N; ライブラリ -> プロセス(unit)[, ...]`、以後は1ライブラリ1行。ノードブロックでライブラリ・プロセスの件数、文字数、ブロック全体の長さにより短縮した場合だけ出す。本文ではライブラリ数・プロセス数・各名称の長さを制限せず、全量を載せる。長すぎる行には下記の fragment 書式を適用する。

### config

1行目 `section: config`、2行目 `node: <名前>`。以後のキーと順序は次のとおり。到達不能・ノード収集失敗・config 全体が不正/取得不能のときは `status: error` と全キー `unknown`。個別の取得失敗は該当キーだけ `unknown` とし、ブロックは `status: ok` のまま。

| キー | 意味・値域 |
|---|---|
| `status` | `ok` / `error` |
| `collected_at` | JST ISO 8601 / `unknown` |
| `listening_tcp_external` | loopback 以外の TCP 待受。`ポート(プロセス名)` のカンマ区切り。プロセスを引けないときは `?` |
| `listening_tcp_localhost` | IPv4 loopback / IPv6 loopback の TCP 待受。同じ書式 |
| `processes_with_deleted_files` | 削除済み共有ライブラリ/実行ファイルを保持するプロセスの `comm`、重複なしカンマ区切り。非 root・読み取り不能は `unknown` |
| `nfs_server` | `systemctl is-active nfs-server` の状態文字列。コマンド失敗・不正な応答は `unknown` |
| `nfsd_versions` | `/proc/fs/nfsd/versions` のスペースをカンマにした値。不存在は `none`、読み取り不能は `unknown` |
| `net_ipv4_tcp_syncookies` | `net.ipv4.tcp_syncookies` の観測値 |
| `net_mptcp_enabled` | `net.mptcp.enabled` の観測値 |
| `net_ipv4_tcp_migrate_req` | `net.ipv4.tcp_migrate_req` の観測値 |
| `kernel_unprivileged_userns_clone` | `kernel.unprivileged_userns_clone` の観測値 |
| `nic_rx` | 物理 NIC ごとの `名前(rxq=N,rps=on/off)`、カンマ区切り |
| `local_login_users_nonroot` | uid が1000以上65534未満で、shell が nologin/false 以外のユーザー名。カンマ区切り |
| `adm_group_members` | adm グループのメンバー名、カンマ区切り |
| `pkg_python3_mako` | installed 版 / `not-installed` / `unknown` |
| `pkg_nfs_kernel_server` | installed 版 / `not-installed` / `unknown` |

`ss` / `getent` / `sysctl` の失敗は `unknown`。待受アドレスや passwd のパスワード欄は出さない。上記一覧の空集合は `none`。新しいキーでは意味のない値を推測で `0` や `none` にしない。

`processes_with_deleted_files` と services は同じ `/proc` 走査を使うが、観測対象は同梱スクリプトと v2 それぞれの定義を維持する。config は末尾が `.so[.0-9]*` または `/bin/`・`/sbin/` 等の実行パスの deleted mapping、および `/proc/<pid>/exe` の deleted link(`/memfd:` 除外)を拾う。services は deleted mapping 全般から `/memfd:`、`/dev/`、`/tmp/`、`/var/tmp/`、`/run/` を除く。実行ファイルだけが削除された場合や、一時領域の共有ライブラリ・共有ライブラリ以外の mapping では差が出る。services の `(unit)` はプロセス名に含めない。実機の突合は別途必要。

### cluster_features

1行目 `section: cluster_features`、2行目 `scope: cluster`。到達可能な PVE 1台で収集し、成功応答が返ればもう1台では収集しない。先のホストが到達不能・実行失敗・JSON 不正ならもう1台を試す。どちらも取れなければ `status: error` と全キー `unknown`。個別の失敗は該当キーを `unknown` にし、ヘッダの `status` には反映しない。

| キー(出力順) | 意味・値域 |
|---|---|
| `status` | `ok` / `error` |
| `collected_on` | 収集に用いた PVE ノードの短い hostname / `unknown` |
| `collected_at` | JST ISO 8601 / `unknown` |
| `sdn_zones` | `type:zone` のカンマ区切り |
| `frr_service` | `systemctl is-active frr` の状態文字列 |
| `storage` | `type(storage名\|storage名)` のカンマ区切り |
| `ceph_cluster_configured` | `/etc/pve/ceph.conf` の有無、`yes` / `no` / `unknown` |
| `guests` | `qemu=N,lxc=N`、クラスタ全体の件数 |
| `lxc_unprivileged` | 非特権 LXC 数(unprivileged: 1) |
| `lxc_privileged` | 特権 LXC 数(unprivileged 未指定も含む) |
| `vms_with_cloudinit` | cloudinit / cicustom / ciuser 設定を持つ VM 数 |
| `vms_with_cipassword` | cipassword キーを持つ VM 数。値は取得結果に含めない |
| `firewall_cluster_enabled` | cluster.fw の OPTIONS enable。`0` / `1` / `unknown`。不存在・enable 未指定は `0`、読めないときは `unknown` |
| `firewall_host_log_levels` | host.fw の `log_level_in/out/forward: 値` の重複なしカンマ区切り |
| `pve_users_nonroot` | root@pam 以外のユーザー ID。無効なら `(disabled)`。カンマ区切り |
| `api_tokens` | `<user>!<tokenid>`、privsep が0なら `(no-privsep)`、カンマ区切り。tokens が null ならそのユーザーはトークン無し。どれかのユーザーに tokens キーが無い・形式不正なら全体を `unknown`。secret・value 等は出さない |
| `acl` | `<path> <type>:<ugid> <roleid>` の `; ` 区切り |

一覧の取得成功で0件なら `none`、取得失敗・応答不正なら `unknown`。ゲスト設定はスナップショット節より前だけを数える。`lxc_oci_hint` は出さない。

## section の分割と再結合

全 section はメタデータ込みで1ブロック1,900文字以内に収める。config / cluster_features が分割される場合は各ブロックの3行目に `part: i/n` を置く(先頭の `section` と `node` / `scope` を繰り返す)。services_restart は常に3行目に `part` を持つ。各ブロック本文を part 順につなぐ。通常の行はそのまま読める。

単独で本文容量を超える行は次の形にする。

```text
fragment: {"line": 17, "part": "1/2", "text": "acl: /example user:reader@pve PVEAuditor; "}
fragment: {"line": 17, "part": "2/2", "text": "/other group:auditors PVEAuditor"}
```

これは書式例であり、実際には容量が許す限り1行を保つ。`line` は元の本文内の1始まりの行番号(`section`・`node`/`scope`・ブロックの `part` は数えない。config の `status` は本文1行目)。`fragment` の `part` はその行だけの断片番号で、ブロックの `part` とは別である。同じ section・node/scope・line ごとに JSON をデコードし、断片 part 順に `text` を**区切りを追加せず**連結すると、キーを含む元の行が完全に戻る。その行を元の位置へ戻して読む。空白・区切り文字は text に残っているため、strip しない。

断片は括弧の外側のカンマ・セミコロン・縦棒の直後(続く空白も含む)を優先して切る。区切りの無い1要素そのものが容量を超える場合だけ文字境界で切る。ライブラリ名・プロセス名・ACL 値も文字数で削らず、JSON のエスケープと番号の容量を含めて分割する。

公開モジュール既存のページ全体100ブロック上限は維持する。超える場合は公開失敗として観測し、省略して成功扱いにはしない。
