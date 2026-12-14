# implementation: syslog週次ダイジェスト初回実行後のR2〜R4修正

日付: 2026-12-14 / Role: Implementer (Codex)
仕様: [requirement _010](2026-12-14_010_requirement_first_run_fixes.md)。前提として [requirement _006](2026-12-13_006_requirement_pattern_summary.md) と [implementation _007](2026-12-13_007_implementation.md) を確認した。

R2〜R4を実装した。自己検証は **88件中51件PASS、37件はsandboxのsocket制限によるerror**。全件成功とはしていない。ansible-lintの指摘は0件。socket依存の統合検証をCoordinatorへ返す。

## 変更点と範囲

| パス | 変更 |
|---|---|
| `roles/syslog_weekly_digest/files/syslog-weekly-digest-collect.py` | R2: `ERROR_QUERY_LIMIT=1000`、`direction=backward`。取得後の時刻昇順sortは維持。冒頭と上限のコメントを、全文はファイルへ出すためSlack予算から独立させるというYoshinobuの2026-12-14決定に更新。R4: 各entryへ文字列の`unit`と真偽値の`journal`を追加 |
| `roles/syslog_weekly_digest/filter_plugins/syslog_weekly_digest.py` | R2: Slack・全文で共通の上限注記を「新しい側から」へ変更。R3: メッセージ中のHTTP/HTTPS URLを他の可変部より先に`<url>`へ置換し、グループ化キーへ反映。Slackのパターン行だけをコードブロックへ収める。R4: journalはunitからprogramを決め、行全体を本文として正規化。非journalは既存解析にコロン無しの行頭`kernel`を追加 |
| `scripts/tests/syslog_weekly_digest/{fixtures.py,test_collector.py,test_filters.py,test_role.py}` | AC2〜AC6の検証を追加・更新。上限値はcollectorから読み、HTTP模擬応答の従来syslog行には`filename`を明示。今回の形式のダミーfixtureを追加 |
| 本記録 | AC対応、自己検証結果、Slack本文見本 |

着手時は`.gitignore`の既存差分と未追跡の仕様書`_010`があった。これらは編集していない。`tasks/main.yml`の変更は不要だった。指定範囲外のファイル編集、stage、commit、本番ホストへの接続、Slack実送信は行っていない。

`unit`の欠落・非文字列は空文字列にする。`journal`は`filename`キーの不在で決め、キーが存在すれば値が空やnullでも偽とする。stream・values・行・timestamp・query間の件数整合など既存のmalformed判定は変更していない。

journalではunitの先頭`snap.`と末尾`.service`だけを外す。unitが空ならprogramは`kernel`。journalの本文にはタグ抽出やCEF切り出しを行わず、行全体に既存の可変部置換とURL置換を適用する。entryに`journal`が無ければ偽として扱うため、従来のfixtureと呼び出しは引き続き非journal解析になる。

フェンスはパターンを1行以上表示する場合だけ出す。開閉フェンス各3文字とそれぞれの改行、計8文字を表示件数の選定時に予算へ算入する。省略注記は閉じフェンスの後ろへ置く。0件だけでなく全パターンを予算で省略する場合もフェンスを出さない。表の優先配分と件数の保存則は維持する。

全文txtおよびJSONの`lines`/`text`にはURL正規化やフェンスを適用しない。従来どおりIPv4マスクと行長制限を適用した元の行を残し、構造化JSONの`patterns`には新しい正規化結果を入れる。

## ACとの対応

| AC (_010 §3) | 根拠・結果 |
|---|---|
| AC2 | `CollectorEntryTests.test_backward_limit_and_ascending_entries_at_exact_limit`: 実collector関数へ降順1000行の応答を与え、問い合わせの`limit='1000'`/`direction='backward'`、上限ちょうどでの真偽値、全行と時刻の昇順を確認してPASS。HTTP経由の既存上限テストも問い合わせパラメータの捕捉と降順入力で補強したが、こちらはsocket制限で未確認 |
| AC3 | `RenderingTests.test_actual_query_limit_and_missing_count_in_slack_and_file`: 総数1089・取得1000件でSlackと全文双方の「新しい側から1000件」「残り89件」「その1000件だけが対象」を確認してPASS。注記は入力の上限値を使うことも継続確認 |
| AC4 | `NormalizationTests.test_urls_normalized_before_other_variable_parts_and_grouped`: HTTP/HTTPS・path・query・port・時刻が違うURLを同一パターンへ集約。引用符付き・同一行の複数URLも確認してPASS。`test_first_run_sample_url_journal_kernel_and_raw_file_lines`でURLを含む元行がtxt/JSON.linesに残ることを確認 |
| AC5 | `test_code_fences_budgeted_at_boundary_and_omission_outside`: 予算境界42ケース、表示あり・一部省略・全省略を確認してPASS。既存の保存則assertにフェンスと注記の位置検証を加え、500パターン・長いhost・500表行、予算境界98ケース、固定seedの80ケースもPASS。0件時はフェンス無し |
| AC6 | `CollectorEntryTests`のラベル検証3件でunitの型・欠落、filenameの存在判定、複数streamのsort後の対応を確認してPASS。`NormalizationTests`の追加3件でsnap unitのprogram、空unitのkernel、本文全体、コロン無しkernel、旧entryの互換性を確認してPASS。`LocalRoleTests.test_first_run_formats_reach_slack_and_saved_reports`で実taskを通した本文と保存結果もPASS |
| AC7 | 全88件のうち、filter 37件・collector関数単体4件・localhost task 10件の計51件PASS。collector HTTP統合36件と実playbook＋模擬Loki1件はsocket制限でerror。全件成功の確認はCoordinatorへ依頼。対象roleのansible-lintは0指摘 |

AC1/R1はCoordinatorの担当で、本実装では検証・変更していない。

## 自己検証と未確認事項

- `python3 scripts/tests/syslog_weekly_digest/run-tests.py`: **88件実行、51件PASS、37件error、23.985秒、rc=1**。assertion failureは無い。37件すべてが模擬Loki準備時の`socket.socket()`で`PermissionError: [Errno 1] Operation not permitted`。ログは`/tmp/syslog-weekly-digest-tests.log`。
- 同じ全スイートを`require_escalated`で再実行申請したが、ツールが`Rejected("approval request failed")`を返し、プロセス開始前に拒否された。socket経路を他の手段で実行していない。ネットワーク無しの単体テストはこの全スイート実行前に追加したものであり、HTTP統合の成功の代わりにはしていない。Coordinatorがsocketを使える環境で全スイートを再実行する必要がある。
- localhost検証は既存harnessの使い捨て`digest-decoy` (`ansible_connection: local`)と`/tmp/syslog-digest-test-*`の保存先だけを使用。`CLAUDECODE=1`/`skip_notifications=true`で通知を抑止し、`[suppressed]`を確認。実taskで保存されたtxt/JSONと本文を検証し、message/report.text/storage_errorの文字列型と下流の`| length`まで通した。保持境界・check時不変・失敗時の通知後failを含む10件がPASS。
- `ANSIBLE_LOCAL_TEMP=/tmp/syslog-weekly-digest-lint-tmp ANSIBLE_ROLES_PATH=/home/yoshi/homelab-ansible/roles ansible-lint --offline --project-dir /tmp/syslog-weekly-digest-lint /home/yoshi/homelab-ansible/roles/syslog_weekly_digest/tasks/main.yml /home/yoshi/homelab-ansible/roles/syslog_weekly_digest/defaults/main.yml`: **rc=0、2ファイル、0 failure / 0 warning**。cacheは`/tmp`へ隔離。依存ライブラリpathspecと変更していないtaskのboolフィルタにdeprecationメッセージはあるが、lintの指摘は0件。roleディレクトリ指定でもrc=0。
- `git diff --check`: PASS。

残るリスクは仕様`_010` §4のとおり、unit無しjournalがkernel以外の場合にも`kernel`と表示されること。今回の本番データによる確認は行っていない。

## Slack本文見本

`fixtures.first_run_sample()`と実filterから生成したダミー5行・4パターン、**589字**。livepatchの異なる2つのURLは1パターンになる。monnieのjournal行はsnap unitあり／unit空の2種類、ansyのkernel行はコロン無し。見本の保存先へ実際のファイルは作っていない。

````text
対象期間: 2026-12-07T09:00:00+09:00 〜 2026-12-14T09:00:00+09:00 (JST、直近7日)
error: 総数 5 行(Loki集計) / パターン 4 (取得 5 件)
取得上限: 未到達
全文: quory:/home/yoshi/homelab-ansible/reports/syslog-weekly-digest/20261214_090000+0900.txt (84日保存)

--- error パターン(件数の多い順) ---
```
 2  ansy  canonical-livepatch.canonical-livepatchd  failed to refresh <url>
 1  ansy  kernel  shpchp controller unavailable
 1  monnie  canonical-livepatch.canonical-livepatchd  daemon shutting down
 1  monnie  kernel  shpchp: controller unavailable
```

--- job×host×level 件数 ---
ubuntu-nodes/ansy: error 3
ubuntu-nodes/monnie: error 2
````
