# Ubuntu IPv6 disable — implementation r5

Implementer、2026-12-09。R5「2026-12-09 追記」の問い合わせ位置・部分失敗時の証拠保持を実装し、差分レビュー016のMinor 1・2への追補も反映した。実ホスト（sandboxを含む）への接続・Ansible実行は行っていない。git add / commit は行っていない。

## 対象と契約

入力は `2026-12-08_001_requirement.md`。着手時のHEADは `6890c3c7b16bbc71ee0c5e84cbdaad94339c1db7`、比較元の実装は `ca09ea7`。着手時からrequirementだけに未確定差分（R5の2項目追加）があり、そのファイルと既存案件記録は変更していない。追補の着手時は前回r5差分と未追跡のレビュー016があり、レビュー016も変更していない。

| 契約 | 実装・根拠 |
| --- | --- |
| ホスト・エンドポイントごとに問い合わせ位置を設定 | defaultsに `ubuntu_ipv6_disable_http_location` を追加。`controller` / `target` を検証し、不明な値は停止。未指定は従来のcontroller。monnieの3000はcontroller、3100 / 9090 / 9130はtarget。 |
| syslog送信は制御ノード、Loki照合は対象 | `ubuntu_ipv6_disable_loki_location.monnie: target`。制御ノードで一意なテスト行をIPv4 UDP/514へ送り、同じtokenを対象側の照合へ渡す。照合は従来の全job検索・最大15回、空結果時2秒間隔。問い合わせ例外時は失敗結果を返す。 |
| 対象側から対象自身のIPv4へ問い合わせ | 制御ノードが新規SSH用に解決した単一の管理IPv4を対象へ渡す。対象側はIPv4リテラルを検査してそのアドレスへHTTPを行う。名前・loopbackへの代替経路は作らない。proxyとredirectを無効化。 |
| 対象上の手段を確かめて選ぶ | 既存観測と同じAnsible接続でpython3の実行ファイルと必要な標準ライブラリを確認し、その実行ファイルを選ぶ。curlは使わない。対象のpython3を未確認のまま起動しない。使えなければ対象側の各項目を不合格にし、確認結果のrc・stderr・msgを `target_observer_result` へ保存する。各項目のerrorにも確認失敗のrcとstderrを渡す（既存state収集自体のPython依存は変更していない）。 |
| 部分失敗でも他の証拠を保持 | HTTP・Loki・UDP送信の例外を個別に記録。追補Minor 1ではHTTP確認・Loki照合の双方に `http.client.HTTPException` を追加し、BadStatusLine / IncompleteRead / RemoteDisconnectedも他項目を失わず例外名・理由付きで残す。検証用SSHの実行例外もrc=1の観測として保持。controllerの結果を対象問い合わせより先にset_factし、対象収集不能時も期待した各HTTPをstatus=0、Lokiをmatched_lines=0として残す。追補Minor 2では確認失敗時のskip結果の代わりにobserver確認の生の結果を正規化へ渡し、rc・stderrを保存する。確認成功後のcollector実行失敗もerrorへrc・stderrを残す。 |
| 全体の合格条件を維持 | verify.ymlの最終assertは変更なし。HTTPは100〜499（Grafanaの400を含む）、SSHはrc=0、monnieのLokiはmatched_lines>0、既存サービス確認とMonitoring healthcheckも従来どおり。 |
| R1〜R10の既存動作 | サービス・port・HTTP一覧、IPv6/IPv4/qnetdの判定、state.py、main/preflight/transaction/pending_recovery、playbookは変更なし。復旧・事前確認用controller呼出しのSSH例外処理も従来どおり。dead-man予約・取消とrollbackの順序は維持。 |

## 変更ファイル

すべて `roles/ubuntu_ipv6_disable/` 配下（本記録を除く）。

- `defaults/main.yml`: 問い合わせ位置の設定。
- `files/controller.py`: controller / target共用のHTTP・Loki観測と個別例外記録。追補ではHTTPExceptionの捕捉と例外名を追加。
- `filter_plugins/ipv6_guard.py`: 問い合わせの振り分け、収集不能・欠落結果の不合格への正規化。追補ではerrorへ非ゼロrcを追加。既存判定関数は未変更。
- `tasks/ipv4.yml`（新規）: controller収集、対象の手段確認、既存Ansible接続での対象収集、証拠の結合。追補では確認結果のrc・stderr・msg保存と、skip時の失敗理由の引渡しを追加。
- `tasks/verify.yml`: 従来のcontroller収集部分を `ipv4.yml` 呼出しへ置換。
- `tests/test_network.py`（新規）: R5の回帰検査。
- `README.md`: 問い合わせ位置・手段・部分失敗・レポート表現の説明のみ追加。

レポートの互換性のため `controller_ipv4` は両位置の結果を集約するキーとして維持。HTTP各項目の `location`、syslogの `send_location` / `query_location`、対象側の `target_observer`、確認結果の `target_observer_result`（rc / stderr / msg）を追加。status=0 / matched_lines=0とerrorが個別失敗を表す。追補では問い合わせの例外名、observer確認・collector実行の非ゼロrcとstderrもerrorへ残す。コンソールとJSONは既存main.ymlの同じreportを使う。

## 自己検証

すべてローカルで実施。decoy inventoryは `decoy_one` / `decoy_two` / `decoy_tx` とlocal接続だけを持ち、実ホスト名・実ホストの宛先を持たない。stateセンサーはfixtureに置換するか、全保存先を/tmpへ変更し外部コマンドをstub化する。新規のネットワーク検査も実collectorの/tmpコピーにDNS / SSH / HTTP / UDPのI/O stubだけを挿入する。実HTTPサーバやSSHへは接続せず、問い合わせ先がIPv4 loopbackリテラルであることと実際の呼出し位置・回数を検査する。

| 検査 | 結果 |
| --- | --- |
| `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -p 'test_network.py' -v` | 13件成功（追補で4件追加、既存1件を2状況へ拡張）。defaultsのmonnie経路とその反転override、送信元・照合位置・同一token、HTTPの1件タイムアウト後の他HTTP/Loki保持、Lokiタイムアウト後のHTTP/SSH/送信証拠保持、対象observer不在、SSH/UDP失敗、壊れたLoki応答を検査。追補では実HTTPパーサへ非HTTP応答・無応答・長さ不足の応答bytesを渡し、BadStatusLine / RemoteDisconnected / IncompleteReadを検査。decoyではBadStatusLine / IncompleteRead、python3不在、標準ライブラリ欠落、確認成功後の実行失敗(rc=42)についてレポートへの理由保存・証拠保持・最終不合格を検査。 |
| 同コマンドの `test_guard.py` | 18件成功。既存のSSHオプション、IPv4提供判定、qnetd、netplan、backup/restore/timerの回帰検査。 |
| 同コマンドの `test_engine.py` | 18件成功。既存の再試行、上限、pause/retry、緊急復元、interface増減、rollback等。 |
| 同コマンドの `test_playbook.py` | 4件成功。decoyでcheck apply / check rollback、verifyのJSON保存と失敗結果、0台・複数台guardを実行。 |
| 同コマンドの `test_transaction.py` | 9件の検査本体を確認。/tmpだけで適用→rollback、途中失敗の復旧、取消失敗、復旧上限、記録不能、timer消失・unreachableを実行。追補後の全体実行では1件の後始末だけがエラーになり、その1件の単独再実行は成功（下記）。 |
| `ansible-playbook playbooks/ubuntu_ipv6_disable.yml --syntax-check -i 'decoy,' -e target_host=decoy` | 成功。実inventoryを使用しない静的検査。 |
| `ansible-lint --offline playbooks/ubuntu_ipv6_disable.yml roles/ubuntu_ipv6_disable/tasks/ipv4.yml roles/ubuntu_ipv6_disable/tasks/verify.yml` | 成功、8ファイル、0 failures / 0 warnings。 |
| `scripts/check-tester-gate.sh` | 成功、64 playbooks。 |
| pre-commit相当（下記） / `git diff --check` | 成功。 |

追補後は `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v` で全62件を実行。61件は成功し、`test_counter_write_failure_tries_once_and_new_boot_requires_retry` は本体のassert後、TemporaryDirectory.cleanupの `/tmp/ipv6-transaction-*/units` 削除時に `OSError: Directory not empty` でエラーとなった。既存fixtureはバックグラウンドworkerを起動するため、その後始末の競合と考えられる。該当1件だけを `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=roles/ubuntu_ipv6_disable/tests python3 -m unittest test_transaction.TransactionPlaybookTests.test_counter_write_failure_tries_once_and_new_boot_requires_retry -v` で再実行し、18.475秒で成功した。全体実行のエラーは隠さず残し、fixtureの修正は今回のMinor 1・2へ含めていない。

追補では、非HTTP応答時にもレポートのSSHはrc=0、HTTPは `[400, 204, 0, 204]`、Lokiはmatched_lines=1を保持し、status=failed・終了非ゼロになることを確認。observer確認失敗（python3不在: rc=127、標準ライブラリ欠落: rc=1）とcollector実行失敗（rc=42）は、制御ノードのHTTP=400・SSH=0・syslog送信証拠を保持したまま、対象HTTP/Lokiのerrorにrc・stderrが残って全体が不合格になることを確認した。

新規decoy検査は値の目視で終えず、実タスクのinclude・Jinja・set_fact・最終assert・report保存まで完走させる。HTTPエラー時は全体が非ゼロでstatus=failedとなり、同じJSONの他HTTPとLokiは成功のまま残る。Lokiエラー時はdecoyのJSON保持を確認し、そのJSONを実verify.ymlから取り出したmonnie用の最終assertへ渡して非ゼロになることを別の/tmp限定playで確認した（inventoryはdecoyのまま、assertに渡すidentityだけをmonnieにする）。HTTPはlist型・件数、対象observerは空でないpathを確認し、下流のstatus比較も実行した。

ansy / authy / quory / sandboxについては、`ca09ea7` のdefaults現物との比較でサービス・port・HTTPの設定値が一致し、振り分け結果も従来どおりすべてcontrollerでtarget項目が空になることを検査した。合格条件のassert・既存の状態判定関数の差分が無いことと、上記既存回帰検査の成功を合わせて判断した。

pre-commitはindex依存のため、git addせずに「stagedなし」で終わるhookを成功証拠にしない。`/tmp/ipv6-worktree-checks.py` から既存 `check-staged-yaml.py` の `check_file` をrole内YAML全7ファイルへ実行し、既存 `check-doc-consistency.py` / `check-deploy-needed.py` のファイル読込だけを作業ツリーへ差し替えて検査した。文書整合は128 / 4 / 116 / 6比較が成功。変更パスの秘密形式・禁止IPv4・Slack moduleもhookと同じ条件で照合。gitleaksは作業ツリーのroleと本記録を直接走査し検出なし。git indexは変更していない。

初回の新規検査では、設定反転時のLoki用I/O stubがcontroller入力（syslog=true）をtarget入力（syslogオブジェクト）と取り違え、テスト1件が失敗した。stubで実query URLからtokenを取り出す形へ修正し、新規9件を再実行して成功。製品コードの失敗ではない。

追補の初回検査ではloopbackソケットによる実測を試みたが、sandboxがソケット作成を `PermissionError: Operation not permitted` で拒否した。`require_escalated` による再実行の許可要求も `Rejected("approval request failed")` で拒否された。ソケット到達性の実測を検証目標から外し、メモリ内bytesを実 `http.client.HTTPResponse.begin/read` へ渡すパーサ単体検査へ範囲を縮小した。SSH / HTTP / UDPの実到達は検証しない。別経路でソケットを作る操作はしていない。

## 未解決・実機で未確認

Minor 1・2の実装上の未解決事項はない。既存fixtureの後始末競合は一度観測し、該当検査の単独再実行は成功したが、競合そのものは未修正。loopbackソケット経由の実測は上記制約により行えていないが、HTTPパーサ単体検査とdecoyによるレポート・判定の確認は完了した。実機monnieでのpython3検出、quoryからの対象側問い合わせ、実syslog配送・Loki照合は未確認。今回許可された自己検証の範囲では実機確認・適用・再起動を行わず、既存のsandbox/ansy実機結果を今回の実機検証として数えていない。
