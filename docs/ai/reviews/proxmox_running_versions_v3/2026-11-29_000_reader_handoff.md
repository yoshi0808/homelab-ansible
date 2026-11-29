# 稼働バージョンページ v3: 構成の事実を足す(homelab-ansible / Claude Code 向け作業メモ)

## 背景
毎朝の Proxmox Watch ルーティン(Claude)は「Proxmox Watch: 稼働バージョン」ページ(schema_version: 2)で
パッケージ・カーネルの版比較はできるようになった。今 DB に残っている「要確認」は、ほぼ次のどれか:

1. **使っている機能・権限が分からない**: root 以外の PVE ユーザー / API トークン / ACL、SDN、Ceph やストレージの種類、
   非特権 LXC、cloud-init、nfsd が動いているか、ファイアウォールのログ設定、NIC の RX キュー / RPS、SYN cookies、
   ローカルのログインユーザーと adm グループ
2. **再起動待ちの一覧が切り捨てられている**: pve1・pve2 とも `services_restart_required: (+14 more)` だけになっている。
   キー一覧の仕様どおり、ノードブロックが 1900 文字を超えると services_restart_required が先に短縮されるため。
   PSA-2026-00108(rrdcached)・00111(pvefw-logger)がこのせいで判定できていない
3. **ansy がページの対象外**

これを v3 として足す。正本は `docs/ai/reviews/proxmox_running_versions_v2/key_reference.md` なので、
v3 の仕様もそこ(または v3 用の新ファイル)に書き、Notion の「Proxmox Watch: キー一覧」ページにも反映すること。

## 同梱ファイル
- `watch-config-facts.sh` … 全ホスト共通の読み取り専用スクリプト。
  - 引数なし: そのホストの `section: config` ブロック
  - `--cluster`: 上に加えて `section: cluster_features` ブロック(PVE ノード1台だけで実行)
  - 出力は `---8<---` 区切り。失敗した項目は `unknown`、常に exit 0。何も変更しない
  - PVE ノードでは root で実行すること(他ユーザーのプロセスや /etc/pve を読むため)

## v3 の変更点(v2 からの追加だけ。既存キーの意味は変えない)
1. ヘッダ: `schema_version: 3`、`node_count: 6`
2. ノードに **ansy** を追加(順序: pve1, pve2, quory, authy, monnie, ansy)。`role: dev`、Ubuntu と同じ扱い
3. **新しい種類のブロックは必ず1行目を `section: <名前>` にする**(パッケージブロックと区別するため。
   パッケージブロックの1行目は今まで通り `part: i/n` かパッケージ行)。`package_count` には数えない
4. 各ノードの並び: ノードブロック → パッケージブロック → `section: services_restart`(必要なとき)→ `section: config`
5. 最後に `section: cluster_features` を1つ(`--cluster` の出力)
6. `section: services_restart`: services_restart_required の**省略なしの全量**。
   ノードブロック側の services_restart_required が `(+N more)` で短縮されたときは必ず出す(短縮されていなければ出さなくてよい)。
   1行目 `section: services_restart`、2行目 `node: <名前>`、3行目 `part: i/n`、以降はノードブロックと同じ書式
   (`count=N; ライブラリ -> プロセス...`、1ライブラリ1行)。1ブロック 1900 文字以内で part 分割
7. `section: config` / `section: cluster_features` は `watch-config-facts.sh` の出力をそのまま1ブロックずつ貼る。
   どちらかが 1900 文字を超えたら、行単位で分割して2行目以降に `part: i/n` を足す(`acl:` が長くなったとき用)
8. ヘッダの `status`(ok / partial / error)は**今まで通りノードブロックだけで決める**。
   config / cluster_features が取れなくても status は変えず、そのブロックを `status: error` にする

## 実機で確かめてほしいこと(推測で書いている部分)
- `lxc_oci_hint` は「OCI イメージ由来のコンテナには設定に `entrypoint:` 行がある」という推測で数えている。
  OCI 由来のコンテナがあれば `pct config <vmid>` で実際のキーを確かめて直す。確かめられなければこのキーは出力から外す
  (間違った 0 を出すより無いほうがいい)
- `pvesh get /access/users --full 1` の結果に `tokens` 配列が含まれるか。含まれなければ `api_tokens` が常に none になるので、
  `pveum user token list <userid>` を使う形に直す
- `processes_with_deleted_files` は /proc/*/maps の ` (deleted)` を見ている(/memfd: は除外済み)。
  既存の services_restart_required と食い違わないか1回突き合わせる

## 移行の順番(大事)
ルーティン側のプロンプトは **v2 と v3 の両方を読めるように先に更新済み**(v3 のときだけ section ブロックを使う)。
なので、v3 の書き込みはいつ切り替えてもいい。逆に、schema_version を 2 のまま section ブロックだけ足すと、
ルーティンが package_count の突き合わせで ⚠️ を出すので、ブロックを足すときは必ず schema_version: 3 にすること。

## 受け入れ確認
- 手動で1回実行して、ヘッダが `schema_version: 3` / `node_count: 6` / `state: complete` / `status: ok`
- 既存のノードブロック・パッケージブロックの中身が v2 と変わっていない(package_count も一致)
- pve1・pve2 の `section: services_restart` に、rrdcached / pmxcfs / pvefw-logger などが掴んでいるライブラリが省略なしで出ている
- ansy のノードブロックとパッケージブロック、config ブロックが出ている
- ページに秘密情報(トークンのシークレット、パスワード、鍵、cipassword の値)が入っていない。
  出るのはユーザー ID・トークン ID・ACL・待受ポート・件数だけ
- key_reference.md と Notion のキー一覧ページを v3 に更新した
