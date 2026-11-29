# 本番の手動実行 1回目の観測(Coordinator)

2026-11-29。commit `87867b5` を Yoshinobu が quory の Semaphore で手動実行した(ジョブ #2049、template `SEMI-SAFE: Proxmox running versions`)。

確認手段: ジョブの状態と出力は quory の Semaphore API(読み取り専用トークン)、ページは Notion MCP の fetch(14:49 JST の版)。ページの値は公開 repo に転記しない(待受ポートとユーザー名を含むため)。

## 受入条件

| AC | 結果 | 根拠 |
|---|---|---|
| AC1 | 合格 | ジョブ `success`(commit `87867b5`)、PLAY RECAP は全ホスト failed=0 / unreachable=0。ページ先頭は `schema_version: 3` / `state: complete` / `status: ok` / `node_count: 6` |
| AC3 | 合格 | pve1・pve2 とも、ノードブロックは `(+14 more)`、`section: services_restart` が `part: 1/2`・`2/2` で14ライブラリと全プロセスを省略なしで出した |
| AC4 | 合格 | ansy のノードブロック(`role: dev`)・パッケージブロック・`section: config` が出た |
| AC5 | 合格 | 値の部分に `cipassword=` / `secret` / `password` / 鍵の形式の文字列は無い(目視) |
| AC6 | 5ノード一致、ansy に差1件 | pve1・pve2・quory・authy・monnie は `processes_with_deleted_files` と services のプロセス名の集合が一致。ansy だけ services 側に `/SYSV000c53de -> postgres` がある。SysV 共有メモリの mapping で、v2 の services 判定は数え、同梱スクリプト由来の config 判定(`.so` / `bin` の deleted だけ)は数えない。v2 からの既存キーの判定の違いであり、本案件では変えない |
| AC2 | 本番でも矛盾なし | 既存5ノードのノード・パッケージブロックは直前の v2 ページ(07:00)と同じ形・同じ `package_count` |

## 不具合

### 1. `cluster_features` が PVE ではなく quory で収集された

- ページ: `collected_on: quory`。PVE API 由来のキーはすべて `unknown`。さらに、`firewall_cluster_enabled: 0`・`ceph_cluster_configured: no`・`frr_service: inactive` という**もっともらしいが誤った値**が出た(quory には `/etc/pve` が無いため「設定なし」と読まれた)。
- ジョブ出力は `ok: [localhost -> pve1]` と表示していたが、実際の実行は quory だった。
- 原因(確定): 描画の play が `connection: local` を play に指定している(`playbooks/proxmox_running_versions.yml`)。play の connection は `delegate_to` 先にも適用されるため、pve1 への委譲がローカル実行になった。fixture(`tests/cluster_fixture_runner.py`)はコマンド実行を模擬に置き換えていたため、この経路を通らなかった。

### 2. pve1・pve2 の `nic_rx: unknown`

- Ubuntu の4ノードでは値が出た。pve1 で手動実行した同梱スクリプトでは値が出ていた。
- pve1 の `/sys/class/net/*/queues/rx-*/rps_cpus` は全 NIC(nic0〜nic3、各24キュー)で読み取りエラーなし(Yoshinobu が 2026-11-29 に実行して確認)。
- 原因(確定。pve1 に `/sys/class/net/bonding_masters` が通常ファイルとして存在することを Yoshinobu が 2026-11-29 に `ls -la` で確認。bonding は未設定だがモジュールは読み込まれている): `nic_rx()` は `/sys/class/net` の各エントリで `(entry / "device").stat()` を呼び、`FileNotFoundError` だけを「NIC でない」として飛ばす。エントリがディレクトリでないファイル(bonding モジュールが作る `bonding_masters` など)だと `NotADirectoryError` になり、`observed()` がキー全体を `unknown` にする。一時ディレクトリに NIC 1つと `bonding_masters` ファイルを置いて `nic_rx` を呼ぶと、`NotADirectoryError` → `unknown` を再現した。
