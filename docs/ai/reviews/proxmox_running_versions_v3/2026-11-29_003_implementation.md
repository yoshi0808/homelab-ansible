# v3 実装・自己検証

2026-11-29 / Implementer (Codex)。対象は [requirement](2026-11-29_001_requirement.md) の P0・P1。実装済みで、ローカル自己検証は成功。本番適用・実機受入確認は未実施。

## 差分と判断

- `playbooks/proxmox_running_versions.yml` / role defaults / `tasks/report.yml`: ansy (`role: dev`) を追加し、6ノードの順序・ヘッダを v3 にした。ヘッダの status / execution_error は従来どおりノードの成否だけから決める。config / cluster_features の失敗で変えない。
- `files/collect.py`: 構成の事実を JSON に追加。Ansible が従来同様 `become: true`、stdin 経由で実行する。配置・設定変更・パッケージ更新は行わない。`ss` は待受ポートとプロセス名だけ、getent はユーザー名と adm メンバーだけ、PVE API は必要な ID・ACL 等だけを出し、応答全体や設定ファイル本文は JSON に含めない。
- `tasks/cluster.yml`: localhost play から pve1、pve2 の順で委譲する。成功応答が返れば次を実行しない。不達・非0・JSON 不正・`ok: false` のときだけ次を試す。個別キーが unknown であっても、有効な収集応答なら別ノードで再収集しない。両方失敗すれば renderer が error ブロックを生成する。localhost の別 play なので、全ノード不達でも描画経路が残る。
- `module_utils/proxmox_running_versions.py` / 公開モジュール: ノード → パッケージ → services_restart → config、最後に cluster_features を描画する。公開モジュールには任意の `cluster_observation` 引数だけを足した。更新の updating → complete、ロック、HTTP 再試行、通知抑止、100ブロック上限は既存経路を使う。
- [v3 キー一覧](key_reference.md)を新設した(R10)。v2 のキー一覧は過去版の参照として保持する。Notion のキー一覧更新は Coordinator の作業として残す。

### R5: services の全量と単一行超過

ノードブロックの既存の短縮描画は保持した。同じ services 観測から、ライブラリ名・プロセス名の文字数、1行10プロセス、20ライブラリの上限を持たない全量も作る。実際にノードブロックへ描画した値と全量が異なる場合だけ services_restart を追加するため、ノードブロックの文字数調整による短縮も検知する。全量の先頭行は `count=N; ...`、以後は1ライブラリ1行とする。単一行超過は R8 と同じ方式にした。

### R6: 同梱 shell を配備せず既存 Python へ移植

同梱スクリプトは100行超で、コマンド失敗・JSON・ファイル読み取りの分岐も多い。`ansible-implementation-style` の複雑な収集を Python に置く指針に従い、既存 collector へ移植した。shell/Perl の pipeline を増やさず、コマンドの終了コードとファイル例外を直接扱う。キー集合・順序は同梱スクリプトどおり、lxc_oci_hint だけ除外する。

`none` は取得成功の空集合、`unknown` は取得不能。ss、getent、sysctl、pvesh の失敗、ファイルの PermissionError 等を unknown にする。cluster.fw 不在/enable 未指定は0、読み取り不能は unknown。ゲストディレクトリが存在して設定0件の場合と、ディレクトリ/ファイルを列挙・読み取りできない場合も分ける。systemctl is-active の非0は inactive/failed 等の正常な状態応答にも使われるため、既知の状態文字列と終了コードを確認し、実行不能や不正な応答と区別する。

config 全体の不正やノードの収集失敗では status:error と全キー unknown。個別キーだけの失敗はブロックを status:ok のまま、そのキーを unknown にする。API トークンは tokens:null を空集合、配列を tokenid/privsep から描画し、tokens キー欠落・不正型・tokenid/privsep 欠落は api_tokens:unknown にする。token の secret/value 等は読み出し対象にしない。

`processes_with_deleted_files` と services は同じ `/proc` 走査から作る。ただし判定対象は同梱スクリプトと v2 の定義を維持した。exe link だけが deleted のケース、共有ライブラリ以外の mapping、一時領域の扱いで差が出る。[キー一覧](key_reference.md)に理由を記載し、fixture で共有ライブラリの一致と exe-only の差を確認した。実機での一致/差分は未確認。

### R8: 分割・復元方式

section の先頭2行(section と node/scope)を各 part に繰り返し、分割時の3行目を `part: i/n` とした。services_restart は常に part を持つ。メタデータを先に予約し、各ブロックを1,900文字以下に収める。

1行が容量を超える場合は `fragment: {"line": N, "part": "i/n", "text": "..."}` の JSON 行にする。括弧外のカンマ・セミコロン・縦棒の区切りを優先し、区切り文字と空白を text に残す。1要素自体が容量を超えるときだけ文字境界で切る。JSON デコード後、同じ元行の断片を順につなぐと元の行を完全に復元できる。ACL と services に同じ方式を適用し、詳細な読み手の手順をキー一覧へ記載した。

## 自己検証

実ホスト・Notion・Slack・Semaphore への I/O は行っていない。Ansible の実行テストは localhost とローカル fixture のみ。

| 手段 | 結果・確認範囲 |
|---|---|
| `python3 roles/proxmox_running_versions/tests/test_logic.py` | **35 tests、全成功**。既存の回帰テストを含む |
| `ansible-playbook --syntax-check -i inventories/homelab/hosts.yml playbooks/proxmox_running_versions.yml` | rc 0。inventory はローカル読込のみ、ホスト接続なし |
| `ansible-lint --offline playbooks/proxmox_running_versions.yml roles/proxmox_running_versions/tasks/collect.yml roles/proxmox_running_versions/tasks/cluster.yml roles/proxmox_running_versions/tasks/report.yml` | rc 0、5 files、0 failures / 0 rule warnings。依存ライブラリの deprecation と、ArgsRule が role 内 module_utils を import できず引数検査を一部スキップした旨のログあり。モジュール引数は report fixture の実行でも検証した |
| 全 role Python の `ast.parse`、playbook/role の YAML 読込 | Python 6ファイル、YAML 9ファイル、成功。動的 include 先も YAML 読込と実行 fixture で確認 |
| 対象ファイルの IPv4 形式検索、`git diff --check` | IPv4 リテラルの追加なし、空白エラーなし |

追加 fixture の要点:

- `tests/fixtures/v2_blocks.json` は着手時 HEAD `cbe953703be59d8aa0842d7892b91ccc22f1033f` の v2 renderer と合成観測から生成した固定値。既存5ノードのノード・パッケージ本文を完全一致で比較し、ヘッダの差は schema_version / node_count の2行だけと確認する。実機出力の転記ではない。
- 長い ACL、30ライブラリ×35プロセス、160文字超のライブラリ名、80文字超のプロセス名、区切りの無い巨大要素、JSON エスケープを含む文字列を復元して元の行と完全一致。各 section ブロックは1,900文字以下で、公開モジュールの `code_block()` も受理する。
- section の順序、短縮のないとき services_restart を出さないこと、ansy の dev/Ubuntu 扱い、package_count に section が混入しないこと、補助ブロック失敗でヘッダ status を変えないことを確認。
- ss/getent/sysctl/pvesh 失敗、cluster.fw の不存在・読み取り拒否、tokens の配列/null/キー欠落、secret を含む API fixture の投影を確認。
- report fixture は実際の Jinja 評価→module 引数→描画→通知抑止/失敗 assert まで完走。cluster fixture は実際の include_role/loop/register/set_fact を使い、先頭成功・先頭不達からの成功・不正JSONからの成功・全不達を確認した。後段で mapping 型と `type=dict` を確認し、成功後の追加コマンドがないことも確認する。

### ローカル検証でのブロックと設計変更

最初の cluster 模擬テストでは builtin FQCN の command を差し替えられず、不要なローカル sudo が sandbox の `no new privileges` に拒否された。模擬方法を変更した試行でも同じ拒否となった。実ホストへの接続や権限昇格の成功はなく、権限・sandbox・become 設定は変更していない。

この検証にホストからの収集結果は不要なので、検証対象を Ansible の分岐・変数受渡しに絞った。最終的な `tests/cluster_fixture_runner.py` は action loader が返す command の実行をメモリ内の固定応答に置き換え、未模擬の module 実行には AssertionError を返す。sudo/collector/接続処理を実行して同じ結果へ到達することを目的とせず、実データ取得を検証の対象から外した。検証中の HTTP 模擬モジュールの引数不整合も、新しい cluster_observation 引数へ追従して修正済み。

## 未確認・引継ぎ

- AC1/3/4/5/6 の実機・ページ確認、AC2 の実ページとの照合、root 権限での実コマンド結果、実 API の非空トークン応答、実 NIC/サービス状態、実際のページ総ブロック数は未確認。今回の自己検証は fixture の成立を示し、本番の AC 合格を代行しない。
- AC7/9/10/11 相当のローカル fixture は成功。PVE 両系不達時の cluster error と従来のヘッダ error 規則は report/描画の fixture で確認した。
- AC8 の repo 側は [key_reference.md](key_reference.md)。Notion のキー一覧更新は Coordinator が行う。AC12 の Policy 改訂は着手時から存在する差分を読み、変更していない。
- 公開モジュールの100ブロック上限は維持。非常に大きい構成では明示的な公開失敗になる。本番の全量で収まるかは次工程で確認が必要。
- 着手時からの Policy 差分と案件入力は保持した。stage / commit / push は行っていない。

## 差し戻し対応

2026-11-29。差分レビューの Minor 1・3(a)・4 だけを修正した。

- **Minor 1**: `stale_libraries()` の comm/cgroup/maps 読込と exe link 読込で、プロセス終了競合の `ProcessLookupError`(ESRCH)を `FileNotFoundError` と同じく無視する。PermissionError 等の本当の読み取り失敗の扱いは維持する。各読込箇所で ESRCH とファイル消失を模擬し、結果が同じで、生存プロセスの観測を失わず readable が false にならない fixture を1件追加した。
- **Minor 3(a)**: `run()` に **1コマンドあたり30秒**の timeout を追加した。単発の読み取りに余裕を取りつつ、停止した CLI を待ち続けないための実装値であり、実機所要時間に基づく値ではない。`TimeoutExpired` は出力・引数を含まない静的な `CollectionTimeout("command_timeout")` (`CollectionError` の派生)に変換する。成功時の stdout、通常の非0終了時の command_failed、およびノード収集の既存の必須失敗/補助項目 unknown の分岐は維持した。
- cluster の各 pvesh 呼出しでは timeout だけを個別項目の unknown で吸収せず、外側の収集失敗応答(`ok:false`)まで伝播させる。これにより既存の `tasks/cluster.yml` が pve2 へ fallback する。通常の API 非0終了や応答不正は従来どおり項目単位の unknown とする。両ノードで timeout になっても cluster_features の error ブロックを描画し、ヘッダは従来どおりノード収集結果だけで決める。
- **Minor 4**: `playbooks/README.md` の対象行に dev_nodes / ansy、再起動待ちの全量、ノード・クラスタ構成情報の収集と v3 書式を反映した。

自己検証:

| 手段 | 結果 |
|---|---|
| `python3 roles/proxmox_running_versions/tests/test_logic.py` | **38 tests OK**。既存35件に ESRCH、run の正常/非0/timeout、全5 API endpoint の timeout の3件を追加。既存 cluster 経路 fixture に timeout と両系 timeout のケースを追加 |
| cluster のローカル模擬実行 | 実 collector の run → TimeoutExpired → 失敗 JSON を、実 Ansible の include_role/loop/register/set_fact に渡した。先頭の timeout で第2ノードへ進み、成功後は第3ノードを呼ばないことを確認。全試行 timeout でも完走し、得た観測を実 renderer に渡して cluster error・ヘッダ ok を確認した。コマンド実行とホスト読込はモックで置換し、未模擬の module 実行は拒否する既存の検証方式を維持 |
| 既存ノード収集の互換性 | 成功時の stdout 完全一致、非0の既存エラー、ノードの必須コマンド timeout 時の収集失敗、補助コマンド timeout 時の unknown、v2 ノード・パッケージ固定本文との完全一致を確認 |
| `ansible-playbook --syntax-check -i inventories/homelab/hosts.yml playbooks/proxmox_running_versions.yml` | rc 0。ホスト接続なし |
| 変更した Python 3ファイルの `ast.parse` / `git diff --check` | 成功 |

Minor 2・3(b)(c)・Tester の「気づいた点」は変更していない。実ホスト・外部サービスへの接続、本番の待ち時間・fallback の確認は未実施。stage / commit / push は行っていない。
