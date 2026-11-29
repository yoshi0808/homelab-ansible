# 本番の手動実行 1回目の観測(Coordinator)

2026-11-29。commit `87867b5` を Yoshinobu が quory の Semaphore で手動実行した(ジョブ #2049、template `SEMI-SAFE: Proxmox running versions`)。

確認手段: ジョブの状態と出力は quory の Semaphore API(読み取り専用トークン)、ページは Notion MCP の fetch(14:49 JST の版)。ページの値は公開 repo に転記しない(待受ポートとユーザー名を含むため)。

## 受入条件

| AC | 結果 | 根拠 |
|---|---|---|
| AC1 | 合格 | ジョブ `success`(commit `87867b5`)、PLAY RECAP は全ホスト failed=0 / unreachable=0。ページ先頭は `schema_version: 3` / `state: complete` / `status: ok` / `node_count: 6` |
| AC3 | 合格 | pve1・pve2 とも、ノードブロックは `(+14 more)`、`section: services_restart` が `part: 1/2`・`2/2` で14ライブラリと全プロセスを省略なしで出した |
| AC4 | 合格 | ansy のノードブロック(`role: dev`)・パッケージブロック・`section: config` が出た |
| AC5 | 合格 | 目視に加え、#2050 のページ全文(Notion MCP の fetch 結果)をキー名を除いた値の部分で `cipassword=` / `secret` / `password` / `-----BEGIN` / `ssh-` の5語について、Coordinator が fetch 結果の本文を1語ずつ照合した(監査の指摘を受け 2026-11-29 に実施。grep 等の機械的な検索ではない)。該当は `ssh-` の1語だけで、すべてパッケージ名 `openssh-server`(pve1・pve2・Ubuntu 4台のパッケージブロック)だった。鍵の形式(`ssh-rsa` / `ssh-ed25519` 等)ではない。`password` を含むのはキー名 `vms_with_cipassword` だけで、値は件数(`0`)だった |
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

# 本番の手動実行 2回目(修正の確認)

2026-11-29。commit `02b8c78`(上の不具合2件の修正)を Yoshinobu が手動実行した(ジョブ #2050、success)。確認手段は1回目と同じ。

- ジョブ出力の委譲先表示が `localhost -> pve1(pve1.internal)` になった(1回目は `localhost -> pve1`)。
- `section: cluster_features` は `collected_on: pve1`、`status: ok`。全キーが値を返し、`unknown` は無い。値は 2026-11-29 に Yoshinobu が pve1 で同梱スクリプトを手動実行した結果と、全キーで一致した(`lxc_oci_hint` を除く)。
- pve1・pve2 の `nic_rx` が値を返した(NIC 4本ずつ。キュー数は pve1 と pve2 で異なる)。
- ヘッダ `schema_version: 3` / `state: complete` / `status: ok` / `node_count: 6`。AC3〜AC6 の状態は1回目と同じ。

これで AC1〜AC7・AC9〜AC12 を満たした。残りは AC8 の Notion 側(キー一覧ページ)。

## AC8(Notion 側)

2026-11-29、Coordinator が Notion の「Proxmox Watch: キー一覧」ページを v3 に更新した(Notion MCP)。タイトルを「(稼働バージョン v3)」へ、正本の参照先を `docs/ai/reviews/proxmox_running_versions_v3/key_reference.md`(commit `02b8c78`)へ、ヘッダの値(`3` / `6`)、ノード順と ansy の `role: dev`、services_restart_required の短縮時に全量が section に出ること、section ブロック(services_restart / config / cluster_features)と分割・再結合の節を追加した。これで AC1〜AC12 をすべて満たした。
