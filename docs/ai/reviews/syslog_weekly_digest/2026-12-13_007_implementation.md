# implementation: syslog週次ダイジェストのパターン集計とcontroller全文保存

日付: 2026-12-13 / Role: Implementer (Codex)
入力の正本: [requirement _006](2026-12-13_006_requirement_pattern_summary.md) §4〜§7、[旧requirement _001](2026-09-01_001_requirement.md) §5。

現在の結論: **2巡目の7項目を実装済み。77件の全スイートを実行し、単体31件・localhost検証9件の40件PASS、socket制限による37件のerror。全件成功とはしていない。** 詳細と最新の見本は末尾の「2巡目」を参照。

以下、「2巡目」より前の各節は1巡目の実装と自己検証の記録であり、現在の仕様については2巡目の変更を優先する。

## 変更したパスと判断

| パス | 変更 |
|---|---|
| `roles/syslog_weekly_digest/filter_plugins/syslog_weekly_digest.py` | program抽出、正規化、パターン集計・安定順序、短い表、予算制御、マスク、全文/JSON生成、ファイル名による削除対象選定 |
| `roles/syslog_weekly_digest/defaults/main.yml` | 保存先・保存日数・Slack文字数予算の正本 |
| `roles/syslog_weekly_digest/tasks/main.yml` | localhostでの保存・削除、check時の予定表示、保存失敗のrescueと通知後fail |
| `playbooks/syslog_weekly_digest.yml` | `check-mode-native`、出力とcheck動作のヘッダ説明 |
| `roles/semaphore_templates/defaults/main.yml` | 対象エントリ直上コメントのみ |
| `playbooks/README.md` | 該当1行の分類と説明 |
| `scripts/tests/syslog_weekly_digest/fixtures.py` | defaultsを読むfixture、実データ型の89行ダミー |
| `scripts/tests/syslog_weekly_digest/test_filters.py` | 新しい出力契約に更新。マスク・予算・取得失敗の性質を継続して検査 |
| `scripts/tests/syslog_weekly_digest/test_collector.py` | collector→filter統合1件の呼び出しと期待文言を更新 |
| `scripts/tests/syslog_weekly_digest/test_role.py` | localhostで実taskを消費する検証、実playbook+模擬Lokiの検証を追加 |
| `scripts/tests/syslog_weekly_digest/run-tests.py` | 実行対象の説明更新 |
| 本記録 | 判断、AC対応、検証結果、Slack見本 |

着手時の変更は未追跡のrequirement _006だけだった。そのファイルは編集していない。許可範囲外のファイル変更、stage、commit、実ホストへのAnsible/SSH、本番適用、Slack実送信は行っていない。

collectorは変更していない。上限と行長は現行のまま、上限注記はcollectorの`error_entries.query_limit`と`series.limit`から読む。保存日数・保存先・予算の値はdefaultsだけに置き、filterへ必須引数として渡す。テストもdefaultsを読み、これらの運用値を複製しない。

パターンのキーはマスク前のhost・program・正規化メッセージ。件数降順、同数ならhost/program/メッセージ順とし、マスクや表示上の省略で別パターンを結合しない。長いhost/programは表示だけを短縮し、どのパターン行にもprogramとメッセージを残す。固定本文と表の省略注記を先に予約し、パターンの表示件数と省略注記を同時に選定する。予算を使い切って注記が消える経路を作らない。極端に小さい独自予算で必須注記すら入らない場合はValueErrorとし、黙って本文を欠落させない。

全文は整形・IPv4マスク・最終行長制限を済ませた文字列だけを保持する。`.json`はその文字列を`{"text": "..."}`で包んだものとし、生factや生JSONは保存しない。txtは末尾改行を含む。JSONの`text`を復号するとtxtと完全一致する。ファイル名のJSTは`window.until`をtimezone変換した結果を使う。Slackのcontroller名は実行元の`hostname -s`を使い、quoryという値を実装に固定しない。

保存・削除blockは`delegate_to: localhost` / `run_once` / `become: false`、`when: not ansible_check_mode` / `tags: [destructive]`。dir 0755、file 0644。削除は非再帰findで得た通常ファイルを、厳密なファイル名と窓終端からの経過日数で選ぶ。mtimeは使わず、symlink・ディレクトリ・別名は除外する。findの読み取り不能も失敗として記録する。保存前に出力先が未作成か通常ファイルであることを確認する。これはcopyが既存ディレクトリを宛先にすると、その内部へ書いてSlackのパスとずれることを防ぐため。

保存・削除・既存ファイル検査の失敗は記録して、パターン本文の生成とcommon_slack呼び出しを継続する。本文に`[保存失敗]`とマスク済み理由を含め、通知後にfailする。正常時の保存状態は空文字列として維持する。collector stdoutと生factのno_logは維持し、生入力を扱う整形taskにもno_logを付けた。

Policy `log_observability_policy.md` LOG-063を読み直した。「直近7日の要約をSlack #syslogへ送る」「閾値を持たない」は引き続き成立するためPolicy本文は変更不要。旧requirement §5の分類だけは、今回のrequirement _006 §4.7の決定に従って更新した。Semaphoreのclass・名前・scheduleは変更していない。

## ACごとの充足と根拠

| AC | 実装・自己検証 |
|---|---|
| AC1 | Slackはパターン/総数/保存先/省略数/短い表のみ。`test_89_rows_14_patterns_no_full_error_lines_and_compact_table`で全文のts/job/host前置きと生eventIdが出ないことを確認 |
| AC2 | §6型のCEF時刻/eventId/timestamp差、livepatchのpid差、sshd bindのIPv4/IPv6/既存マスク/ポート差を同一パターンに固定。VM 2000等の短い数は保持。`NormalizationTests` 7件がPASS |
| AC3 | 合計件数=取得行数、表示件数+残りM件=取得行数を検査。500パターン+長いhost+500表行、予算境界98ケース、固定seedの80ケースで保存則と予算を確認。500パターンケースの実測は5915字、省略447パターン(447件)。パターン行は最終マスク後300字以下 |
| AC4 | txt/JSONと0755/0644をlocalhostで実測。Slackのパスと生成先の一致、txtとJSON.textの一致、窓/総数/上限注記/表/全文と時刻順を検査。UTC窓終端からJSTファイル名への変換も確認 |
| AC5 | 総数389・取得300のfixtureで、Slackとtxt双方に古い側から300件/未取得89件/取得分だけが対象の注記。注記の上限値をfixture側で変更し、filter側の固定値でないことも検査 |
| AC6 | 正確な84日境界の1秒前だけを削除、境界同時と1秒後は保持。両拡張子を対象にし、名前不一致・不正日付・別timezone・directory・symlink・directory内ファイルは保持。filterとlocalhost実taskで確認 |
| AC7 | 既存ファイルあり/初回の2経路をwrapper経由の--checkで実行。ファイルのbytes/mode/mtime/size、directory mtimeが不変。予定パスと削除数2を表示し、新規レポートdirも作らないことを確認 |
| AC8 | 0件表示、取得失敗理由のマスク、部分データのファイル保存、common_slack呼び出し後の非0終了を確認。collector無変更、stdout/生factのno_logを現物で照合。実collectorを通す部分は下記制限により未確認 |
| AC9 | report dirを通常ファイルで塞ぐケースと、出力先ファイル名をdirectoryで塞ぐケースで`[保存失敗]`理由→common_slack抑止表示→最後にfailを実測。通知前にplayが終了しないこと、既存の妨害ファイル/directoryを保持することも確認 |
| AC10 | 出力契約に合わせてテストを更新・追加。27件PASS、全64件中socket依存37件は未完了。既存collectorの統合テストを成功済みと扱わない |

## 実行した自己検証

- `python3 -m unittest discover -s scripts/tests/syslog_weekly_digest -p test_filters.py -v`: 21件PASS。最終のアサーション補強後も21件PASS。
- `python3 -m unittest discover -s scripts/tests/syslog_weekly_digest -p test_role.py -k LocalRoleTests -v`: 6件PASS (12.750s)。実際のtask定義を読み、collector実行・出力guard・JSON parseの3task後から、決定的なfixtureを下流へ通す。`storage_error`が`str`、`message`/`report.text`が`str`であることと`| length`の消費までassertする。正常時の空文字列がNoneへ変化しないこともこの実行で確認。
- 上記Ansibleは使い捨てinventoryの`digest-decoy` (`ansible_connection: local`)だけで実行。`reports_base_dir`を毎回`/tmp/syslog-digest-test-*/reports`へ`-e`で指定。capture経路もscratchへ設定し、未配備markerで止める。`CLAUDECODE=1`と`skip_notifications=true`の両方を指定し、`[suppressed]`を検査。scratchは各テスト後に削除する。repoのreports/には書いていない。
- `ansible-playbook playbooks/syslog_weekly_digest.yml -i localhost, --syntax-check`: rc=0。`monitoring_servers`に一致するホストが無いwarningはこの構文検査用inventoryによるもの。task実行はしない。
- `bash scripts/check-tester-gate.sh`: 65 playbooks OK。
- `git diff --check`: PASS。collector diffは空。Semaphore defaultsの実データ差分はなく、対象直上コメントだけが差分。

### 検証を止めた境界

最初の`test_role.py`実行では、fixtureによるlocalhost 5件はPASSしたが、実playbook向け模擬Lokiを準備するsocket作成が`PermissionError: [Errno 1] Operation not permitted`で失敗した。そこで`python3 scripts/tests/syslog_weekly_digest/run-tests.py -v`を`require_escalated`で申請したが、ツールは`Rejected("approval request failed")`を返し、プロセスは開始されなかった。

この拒否のあとでsocket経路を別手段で実行していない。実collector/HTTP統合を今回の検証範囲から外し、既に成立しているfixtureベースの検証と静的検査へ範囲を縮小した。ネットワーク不要なtask検証を`LocalRoleTests`に分けたあと、出力先検査を含む6件を実行した。残る`test_collector`36件と`RealPlaybookTests`1件は、socketを許可する環境で全スイートを実行するまで未確認である。

## 89行相当のSlack本文見本

見本は「2巡目」節で現行filterによる出力へ更新した。

## 未解決事項・後続

- AC10の全スイート実行、および実collector→実playbookの--check完走は前述の実行制約により未確認。実ホスト検証は本依頼の範囲外。
- quory側Operatorが確認画面なしで全文を読むために必要なallow項目は`Read(~/homelab-ansible/reports/syslog-weekly-digest/**)`。本案件ではoperator-runtimeを変更しない(requirement §4.1/§8)。現状でも通常の読み取り承認を経れば読める設計。
- IPv4マスクはversion風の数値4-tupleも伏せる。IPv4以外の秘密値は旧requirement §5で受容された残存リスクの範囲。collector上限到達時の未取得行をファイルへ出すことはできず、その不足を本文に明示する。

## 2巡目

入力: [差分レビュー _008](2026-12-13_008_review.md)の「Coordinator判断」、Yoshinobuの2巡目依頼。Minor 1〜5・Suggestion 2点・件数表示を修正した。

### 変更と追加検証

| 指摘 | 修正・根拠 |
|---|---|
| Minor 1 | CEF/非CEFの分岐前、program抽出より前に、行頭ISO時刻とsyslog日時/任意hostを除去する。ISOの時・日・timezone差、syslogの月/日/時刻差、host有無/角括弧hostで同一program・同一パターンになる単体テストを追加 |
| Minor 2 | 小数形式のカーネル時刻全体を`<kernel-time>`へ置換。`[ 12345.678]`・`[98765.4321]`・`[ 1.234567]`が1パターンにまとまるテストを追加 |
| Minor 3 | 既存レポート点検が失敗した場合、保存・削除blockを全体スキップする。mkdirも実行しない。点検のskipped_pathsを模したAnsible変数を与え、実taskのrescue・guard・通知後failまで通すテストを追加。既存ファイル/ディレクトリのmtimeとbytesが不変、新規ファイル無し、`[保存失敗]`で通知することを確認 |
| Minor 4 | 固定部とパターン全省略時の正確な注記を確保し、残予算を表へ優先配分する。表が入れば全行、入らなければ表の表示行数と省略注記を一緒に選定する。その残りをパターンへ渡す。表示順はパターン→表。表10行がすべて残るケース、表100行が切られても0行に追いやられないケースを追加。保存則・予算境界98ケース・fuzz 80ケースも継続PASS |
| Minor 5 | レポート生成とSlack本文生成の外側で例外を捕捉し、本文生成失敗を状態として返す。固定部が予算を超える場合も期間・総数・パス・`[整形失敗] 本文を組めなかった`の最小本文を返す。生入力を含みうる例外メッセージは出さず、例外型だけを示す。taskはcommon_slackを呼んでから最後にfailし、無通知にも緑にもならない。長大な固定部、200字の小さい予算、不正な窓終端で実行経路を検証 |
| Suggestion: JSON | window、総数、取得数、上限到達、上限値、patterns、series表、lines、互換text等を構造化。全フィールドの文字列を再帰的にIPv4マスクする。ネストしたwindow/series/patterns/errors/linesとtextへのマスク、数値/真偽値の型、件数整合、txtとJSON.textの一致を単体・localhostで確認 |
| Suggestion: 行長 | collectorのJSONへトップレベル`max_line_length: MAX_LINE_LENGTH`を1行だけ追加。filterの`_MAX_LINE`定数を削除し、最終全文行・パターン行とも出力された行長を読む。fixtureもcollectorの定数をimportして使う。行長を120へ変えた入力で双方が120字になり`...`で終わるテストを追加。実collector出力の値を照合する既存テストにもassertを追加(このテスト自体はsocket制限で未確認) |
| 件数の見た目 | 最大件数の桁数を全パターン共通の幅にし、右寄せする。89行見本では2桁幅。桁の長さが違う14パターンすべてで列が揃うことを検査 |

2巡目で変更したパスは以下の8ファイル。着手時に存在した1巡目の差分と未追跡requirement/reviewは保護した。他の既存差分、Semaphoreの実データ、schedule、運用設定は変更していない。

- `roles/syslog_weekly_digest/filter_plugins/syslog_weekly_digest.py`
- `roles/syslog_weekly_digest/tasks/main.yml`
- `roles/syslog_weekly_digest/files/syslog-weekly-digest-collect.py` (出力項目の1行だけ)
- `scripts/tests/syslog_weekly_digest/fixtures.py`
- `scripts/tests/syslog_weekly_digest/test_filters.py`
- `scripts/tests/syslog_weekly_digest/test_role.py`
- `scripts/tests/syslog_weekly_digest/test_collector.py`
- 本記録

#### JSONの形と失敗時の扱い

- `window`: collectorの対象期間。`error_total`: Lokiの総数の整数。総数の取得失敗時はnull。
- `fetched`: 取得行数。`hit_query_limit`: 真偽値。`query_limit`/`max_line_length`: collectorが出力した制限値。
- `patterns`: `{count, host, program, message}`の配列。省略前の全取得分を件数降順・安定順で保持する。
- `series`: 既存の`ok/error/rows/total_count/truncated/limit`に、短い表の文字列配列`table`を加える。
- `lines`: txtに載せるマスク済み・行長制限済みの全文行を時刻順に並べた文字列配列。
- `ok`/`errors`: 収集全体の成否と失敗したqueryの理由。`text`: txtと完全一致する互換フィールド。

ファイルへ渡すのは、整形後・マスク済みのtxt文字列と構造化JSONの最終文字列だけ。生factは引き続きno_log。JSON内のhost等はマスクしてから保存し、マスクによる衝突があってもパターンを再集計しない。

公開render filterは文字列を返す互換口を維持する。task側は`render_result`で`text/error`を取得し、最小本文へ縮退したときも、その文字列をcommon_slackへ渡したあと失敗させる。レポート自体を生成できない場合はその失敗をstorage_errorへ渡し、点検・書込・削除を止める。

最小本文でも予算が不足する場合は、長い値を`...`で短縮する。独自予算が必須のラベルと失敗告知だけの長さすら下回る場合は、そのラベルと告知を返すことを優先する(例: 1字という予算に全必須項目を収めるのは不可能)。通常の6000字の予算では最小本文も必ず予算内に収まる。無効な予算を正常な値へ黙って補正して成功にはしない。

#### 自己検証結果

- `python3 -m unittest discover -s scripts/tests/syslog_weekly_digest -p test_filters.py -v`: **31件PASS**。
- `python3 scripts/tests/syslog_weekly_digest/run-tests.py -v`: **77件実行、40件PASS、37件error (21.258s)**。errorはすべて`socket.socket()`での`PermissionError: [Errno 1] Operation not permitted`。内訳はcollector統合36件と実playbook+模擬Loki1件。追加したlocalhost検証を含む`LocalRoleTests`9件はすべてPASS。
- sandbox制限で失敗したため同じ全スイートを`require_escalated`で申請したが、`Rejected("approval request failed")`でプロセス開始前に拒否された。socket経路を別の方法で実行していない。Coordinatorがsocketの使える環境で全スイートを流すまで、この37件は未確認として残す。これはassertion failureではなく、テスト用socketを作れないことによるerrorである。
- `ansible-playbook playbooks/syslog_weekly_digest.yml -i localhost, --syntax-check`: **rc=0** (構文検査用inventoryにmonitoring_serversが無いwarningのみ)。実ホストには接続しない。
- `bash scripts/check-tester-gate.sh`: **65 playbooks OK**。`git diff --check`: **PASS**。
- 500パターン/長いhost/500表行は**5991字**。表を10行優先表示し、パターンの省略は496パターン(496件)。表示分と残りの件数の保存則を維持する。
- localhost実taskではtxt/JSONをscratchだけへ保存し、モード・保持境界・check時不変・失敗時の通知順を再検査。`rendered.text`をmessageへ実際に受け渡し、正常系は文字列型と`| length`を下流で消費して完走。`CLAUDECODE=1`と`skip_notifications=true`を指定し、common_slackの`[suppressed]`を確認。実ホストへのAnsible/SSH、Slack実送信、repoのreports/への出力は無い。

#### 89行相当のSlack本文見本 (更新)

`fixtures.sample89()`と現行filterから生成。89行・14パターン、**1395字**。最大件数の2桁幅に右寄せした。見本のパスへファイルは作っていない。

```text
対象期間: 2026-11-30T09:00:11+09:00 〜 2026-12-07T09:00:11+09:00 (JST、直近7日)
error: 総数 89 行(Loki集計) / パターン 14 (取得 89 件)
取得上限: 未到達
全文: quory:/home/yoshi/homelab-ansible/reports/syslog-weekly-digest/20261207_090011+0900.txt (84日保存)

--- error パターン(件数の多い順) ---
 38  uckg2  UniFi Protect/smartAudioDetect  UNIFIcategory=detection eventId=<id> eventType=smartAudioDetect category=detection severity=7 timestamp=<n> msg="G5 P...
 16  ansy  canonical-livepatch.canonical-livepatchd  daemon shutting down
 11  pve2  pvescheduler  VM 2000 qga command failed - VM 2000 qga command 'guest-ping' failed - got timeout
  8  quory  sshd-session  error: bind [<ip>]:<port>: Address already in use
  3  quory  sshd-session  error: channel_setup_fwd_listener_tcpip: cannot listen to port <port>
  3  quory  systemd  Failed to start worktree-sync.service - Sync quory working tree with origin/main (git pull --ff-only).
  2  quory  -  daemon shutting down
  2  quory  kernel  device unavailable
  1  quory  agent  connection refused
  1  quory  backup  job failed
  1  quory  service  timeout waiting for worker
  1  quory  storage  volume unavailable
  1  quory  sync  peer unavailable
  1  quory  worker  request rejected

--- job×host×level 件数 ---
network-devices/u7-1f: (no level) 28340
pve-nodes/pve2: error 11 / info 114355 / warning 4
ubuntu-nodes/ansy: error 16
ubuntu-nodes/quory: error 24
unifi/uckg2: error 38
```

残る未確認事項は、前記socket依存37件の再実行。Operatorの読み取りallow追加は1巡目に記載した本番側の後続事項のままで、本案件では変更していない。
