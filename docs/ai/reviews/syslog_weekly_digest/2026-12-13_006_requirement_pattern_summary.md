# requirement: 週次ダイジェストをパターン集計に変え、全文をquoryのファイルへ出す

日付: 2026-12-13
状態: **Coordinator確定。Implementerへ渡せる**(Yoshinobuの依頼文が目的・ゴール・進め方を指定し、置き場所・保存期間・上限の扱いの決定をCoordinatorへ委ねた)

## 1. 背景

2026-12-07の週次ダイジェスト(#2155)は、error 89件のうち18件しか本文に出なかった(`[TRUNCATED] error全文は89件中18件のみ表示(文字数予算6000字への到達により残りは省略)`)。本文の大半はUniFi Protectの`smartAudioDetect`のように、可変部(eventId・timestamp・時刻)だけが違う同じ事象の繰り返しで占められ、**週全体でどの事象が何件あったかが判断できない。**

Yoshinobu(2026-12-13): Slackには集計だけを出し、全文はファイルへ。

## 2. ゴール

1. **Slack `#syslog` には集計だけを出す。**
   - level=error行を「host × program × 正規化メッセージ」のパターンにまとめ、件数の多い順に並べる
   - 冒頭に総行数とパターン数を出す
   - 予算に入らないパターンは「残りNパターン(M件)」と出して、全体の量が分かるようにする
   - job×host×levelの表は短くして残す
2. **全文はquoryのファイルへ出す。** その週のlevel=error全行(現行と同じ`ts [job/host] line`の形)にjob×host×levelの表を添えてquoryに保存し、Slack本文にそのパスを書く。quoryのOperatorが読める場所に置き、古いものは消す。

## 3. 確かめた事実(2026-12-13、Coordinator)

| 事実 | 確認した手段 |
|---|---|
| 本番のSemaphoreはquoryで動き、サービスの実行ユーザーは`yoshi` | `docs/ai/context/system/semaphore.md`(`unit-cat semaphore.service`の実測を記録した節) |
| SemaphoreはGitHubから`/opt`配下へcloneして実行する。`/home/yoshi/homelab-ansible`は`reports/`の置き場として使われる | `docs/ai/context/operations/code-delivery-to-production.md:137` |
| `reports_base_dir`は`/home/yoshi/homelab-ansible/reports`(homelab・sandboxの両inventory) | `inventories/*/group_vars/all.yml` |
| quory上の`reports/`には、既にcontroller側で書いたレポートの先例がある(dirは0755、fileは0644) | `roles/semaphore_templates/tasks/report.yml` |
| 開発側(Coordinator)は`report-show`で`reports/<name>/<file>.json`を読める。**読めるのは`.json`だけ**(`FILE_RE='^[a-zA-Z0-9_+-]+\.json$'`) | `roles/recovery_exec/files/recovery-reports-helper` |
| quoryのOperatorは`yoshi`として動く。`settings.json`の`allow`にある読み取りは`~/operator-runtime/**`と`~/homelab-ansible/docs/**`などで、**`~/homelab-ansible/reports/**`は含まれない**(`defaultMode=default`なので、読むたびに確認画面が出る)。`deny`にも含まれない | `docs/ai/reviews/initramfs_rebuild_reboot/2026-12-13_002_*.md`(OPRESで取得したoperator-runtimeの現物) |
| collectorはLokiに`direction=forward`・`limit=300`で問い合わせる。300に達したときは、**期間の古い側から300行**が返る | `roles/syslog_weekly_digest/files/syslog-weekly-digest-collect.py:357` |
| 実際のerror行の形 | 2026-12-07の`#info`の投稿(Slackから読み取り)。§6に抜粋 |

## 4. 決めたこと(Coordinator)

### 4.1 置き場所はquoryの`reports/syslog-weekly-digest/`

**`{{ reports_base_dir }}/syslog-weekly-digest/`に、`delegate_to: localhost`・`run_once`で書く。** 本番ではcontrollerがquoryのSemaphore(`yoshi`)なので、quoryの`/home/yoshi/homelab-ansible/reports/syslog-weekly-digest/`になる。

- quoryは筋が良い。Semaphoreのcontrollerそのものであり、`reports/`という先例と、開発側が読む経路(`report-show`)が既にある。monnieに置く案は採らない。Operatorはmonnieを`homelab-investigate-monnie`の語彙でしか見られず、任意のファイルを読めないため。
- ファイルは2つ書く。中身は同じで、形だけが違う。
  - `<YYYYMMDD_HHMMSS+0900>.txt`: 人とOperatorが読む本体。
  - `<YYYYMMDD_HHMMSS+0900>.json`: 開発側が`report-show`で読むためのもの。`report-show`は`.json`しか読めない。
- 時刻は窓の終端(`window.until`)をJSTで表したもの。
- モードは先例に合わせ、dirを0755、fileを0644にする。recovery-execがACLで`reports/`を読む経路が、この前提で動いている。
- **Operatorが読むには確認画面への応答が要る。** 確認画面なしで読めるようにするには、operator-runtimeの`settings.json`の`allow`へ`Read(~/homelab-ansible/reports/syslog-weekly-digest/**)`を1行足す。これはquory側の変更なのでYoshinobuが当てる(本案件では変更しない。ADR-018/019と同じ扱い)。

### 4.2 保存期間は12週

窓の終端から**84日より古い**`.txt`と`.json`を消す。対象は同じディレクトリで、名前が上の形に一致するものだけ。直近12週分と今回分が残る。週次で年に52本になるが、1本は300行以下なので大きさは問題にならない。12週あれば、四半期のあいだ「先月の同じ事象」と見比べられる。

### 4.3 上限300(`ERROR_QUERY_LIMIT`)は据え置き、到達を明示する

- **上げない。** 2026-09-04の独立レビューが、この値を`recovery-loki-helper`の出力量制限と揃えることを契約とし、Coordinatorがそれを受け入れた(`_001` §5)。今回の目的である「全体を判断する」に必要なのは、全行ではなく**どの事象が何件あるかが分かること**である。総数はcollectorの`error_total`(上限に依存しない集計クエリ)で正確に取れている。直近の実績は89件/週で、上限の3分の1以下である。
- 上限に達した週は、次のように扱う。
  - **Slack**: 冒頭の総数の行に「Lokiの総数N件のうち、取得できたのは古い側から300件。パターン集計とファイルはその300件だけが対象で、残りM件は未取得」と明記する。
  - **ファイル**: 先頭に同じ注記を書く。
  - パターンの件数は「取得分の内訳」であって、週全体の内訳ではないことが読み手に分かるようにする。
- 行長300字(collectorの`MAX_LINE_LENGTH`)も据え置く(`_001` §5の同じ制約)。ファイル内の行もこの長さまでで、切られた行は現行と同じく`...`で終わる。

### 4.4 マスクは現行と同じ

ファイルにも、Slackと同じIPv4マスク(`syslog_weekly_digest_redact_ipv4`)を、整形後の文字列へ当てる。IPv4以外の秘密についての残存リスクの受容(`_001` §5、Yoshinobu決定)は、宛先が`#syslog`とquoryのファイルになっても範囲は変わらない。いずれも内部であり、ファイルの読み手は`yoshi`とrecovery-execである。

### 4.5 `--check`では書かない・消さない

`--check`ではファイルの書き込みも古いファイルの削除も行わない。書くはずだったパスと、消すはずだったファイルの数をdebugで出す。Slack本文には、本番と同じ形でそのパスが入る(common_slackが`--check`で送信を止め、本文を表示する)。

### 4.6 書き込みに失敗したとき

ファイルが書けなかった場合も、Slackには必ず送る(現行のAC5「無通知にしない」)。そのとき本文のパスの位置に「[保存失敗]」と理由を出し、playbookは最後に失敗させる(現行のAC4と同じく、緑で終わらせない)。収集に失敗した週も、取れた分だけをファイルに書き、取得失敗の事実をファイルにも書く。

### 4.7 tester-gateは`check-mode-native`へ、テンプレートのclassは`SAFE`のまま

副作用がSlack通知だけではなくなる。controllerへのファイルの書き込みと削除が加わるため、`role-guarded`(TS-005「副作用がSlack通知のみ」)には当たらなくなる。書き込みと削除は`ansible_check_mode`で止め、読み取りの収集は`--check`でも実際に行う。これは`check-mode-native`の定義に当たる。

Semaphoreテンプレートのclassは`SAFE`のまま変えない。`SAFE`は「押しても本番の状態が変わらない」という分類で、controllerにレポートを残す収集系が既に`SAFE`になっている(`proxmox_healthcheck`の`local report保存`)。classとtester-gateは別の軸で、照合の検査は無い(`roles/semaphore_templates/defaults/main.yml`の該当コメント)。classを変えるとテンプレート名も変わり、scheduleの付け替えが要る。それは本案件の範囲外(§8)である。カタログのコメントにあるtester-gateの記述は、実態に合わせて直す。

## 5. Slack本文の形

```
対象期間: <since> 〜 <until> (JST、直近7日)
error: 総数 89 行(Loki集計) / パターン 14
全文: quory:/home/yoshi/homelab-ansible/reports/syslog-weekly-digest/20261207_090011+0900.txt (12週保存)

--- error パターン(件数の多い順) ---
 38  uckg2  UniFi Protect/smartAudioDetect  ... eventId=<id> ... timestamp=<n> msg="G5 P...
 ...
(残り 3 パターン(5 件)は予算に入らないため省略。全文はファイル参照)

--- job×host×level 件数 ---
pve-nodes/pve2: info 114355 / warning 4 / error 11
network-devices/u7-1f: (no level) 28340
...
```

- パターンの並びは件数の降順とする。件数が同じときは、host、program、正規化メッセージの順に比べて決め、毎回同じ並びになるようにする。
- 各パターン行には、件数・host・program・正規化メッセージを出す。正規化メッセージは、1行の長さを現行と同じ300字以内に収める。
- job×host×levelの表は、現行の「1 level 1行」をやめ、「job/host 1行に、levelごとの件数を並べる」形にする。`(no level)`も同じ行の中に出す。これで現行の「levelラベルを持たない系統」節は不要になるので削る。
- 6,000字の予算は通知全体に効かせる(現行の契約を維持する)。固定部分(冒頭の総数の行、全文のパス、見出し、注記)を先に確保する。表とパターンのうち予算に入らない分は省略し、省略したことを本文に明示する。
- 収集に失敗した場合は、現行と同じく、失敗した箇所に`[取得失敗]`を出す。
- error 0件の週も「0件」と分かる形で送る。

## 6. パターンの作り方(正規化)

対象は、マスクを当てる前の行本文。正規化のあとにマスクも当てる。

- **host**: Lokiのhostラベル。
- **program**: 行頭から取り出す。
  - 行頭が`name[pid]`または`name:`の形なら、その`name`を使う。例: `pvescheduler[3714602]`、`sshd-session[171304]`、`canonical-livepatch.canonical-livepatchd[1074]`、`systemd[1]`。
  - UniFiのCEF行は、行頭に埋め込まれた時刻と機器名を飛ばす。そのうえで`CEF:0|vendor|product|version|signatureId|name|...`の`product`と`name`をつないで使う。例: `UniFi Protect/smartAudioDetect`。
  - どちらにも当たらない場合は`-`とする。例: monnieの`daemon shutting down`。
- **正規化メッセージ**: programより後ろの本文の可変部分を、固定の印に置き換える。
  - pid
  - IPv4とIPv6(`[ip-redacted]`のようにマスク済みのものも含む)
  - ポート番号(`:61655`、`port 61655`)
  - 時刻(ISO8601、行頭に埋め込まれた時刻)
  - UniFiの`eventId=`、`timestamp=`
  - 16進のID、UUID
  - 単独の長い数字列(VMIDのような短い数は残す。目安は5桁以上を置き換え)
- 置き換え後の連続空白は1つにまとめる。
- 正規化のルールは filter側(Python)に置き、collectorは観測だけを行う(責務分離は現行どおり)。
- 実データの抜粋(2026-12-07、IPv4はマスク済み):
  ```
  2026-12-01T01:02:52+09:00 [pve-nodes/pve2] pvescheduler[3714602] VM 2000 qga command failed - VM 2000 qga command 'guest-ping' failed - got timeout
  2026-12-01T01:38:28+09:00 [ubuntu-nodes/monnie] daemon shutting down
  2026-12-01T01:48:38+09:00 [ubuntu-nodes/ansy] canonical-livepatch.canonical-livepatchd[1074] daemon shutting down
  2026-12-01T14:20:30+09:00 [unifi/uckg2] 2026-12-01T14:20:30+09:00 Cloud Key Gen2 Plus SSD CEF:0|Ubiquiti|UniFi Protect|7.3.74|2161|smartAudioDetect|7|UNIFIcategory=detection eventId=6b0e590a026fbf03e4026468 eventType=smartAudioDetect category=detection severity=7 timestamp=1796102394594 msg="G5 P...
  2026-12-01T21:06:28+09:00 [ubuntu-nodes/quory] systemd[1] Failed to start worktree-sync.service - Sync quory working tree with origin/main (git pull --ff-only).
  2026-12-01T21:07:04+09:00 [ubuntu-nodes/quory] sshd-session[171304] error: bind [[ip-redacted]]:61655: Address already in use
  2026-12-01T21:07:04+09:00 [ubuntu-nodes/quory] sshd-session[171304] error: channel_setup_fwd_listener_tcpip: cannot listen to port: 61655
  ```
  `[ts] [job/host]`の前置きは表示のためのもので、collectorが返す`line`には含まれない。programは`line`の先頭から取り出す。

## 7. 受入条件

- **AC1**: Slack本文に、error全文の行が1行も出ない。出るのは次のものだけである。
  - 冒頭の総数の行(Lokiの総数とパターン数)
  - ファイルのパス
  - パターンの一覧(件数の降順)
  - 省略分の「残りNパターン(M件)」
  - 短くしたjob×host×levelの表
- **AC2**: 正規化によって、§6の実データの型が次のように1パターンにまとまる(テストで固定する)。
  - smartAudioDetectは、eventId・timestamp・時刻が異なっていても1パターンになる。
  - livepatchは、pidが異なっていてもhostごとに1パターンになる。
  - sshdのbindは、IP・ポートが異なっていても1パターンになる。
- **AC3**: 次の性質を満たす。
  - パターン件数の合計は、取得した行数に一致する。
  - 表示したパターン件数と「残りM件」を足すと、取得した行数に一致する。
  - 通知全体は6,000字以内に収まる。500パターン・長いhost名でも同じ。
- **AC4**: ファイル(`.txt`と`.json`)を`{{ reports_base_dir }}/syslog-weekly-digest/`に、0755/0644で書く。
  - 中身は、対象期間、総数、上限到達の有無、job×host×levelの表、そしてマスク済みのerror全行(`ts [job/host] line`、時刻順)。
  - Slack本文のパスは、実際に書いたファイルと一致する。
- **AC5**: 上限(300)に達した場合、その事実と未取得の件数を、Slackとファイルの両方に明記する。
- **AC6**: 窓の終端から84日より古いファイルを消す。対象は名前が一致するものだけで、それ以外のファイルとディレクトリは残す。
- **AC7**: `--check`では、ファイルの書き込みも削除もしない。書くはずだったパスはdebugに出す。
- **AC8**: 現行の契約を維持する。
  - 取得に失敗したら`[取得失敗]`を出し、playbookを失敗させる(緑で終わらせない)。
  - 0件の週も通知する。
  - IPv4マスクを当てる。
  - collectorはLokiを読むだけ。
  - collectorのstdoutにはno_logを付ける。
- **AC9**: ファイルが書けなかったときも、Slackへは送る。本文には`[保存失敗]`を出し、playbookは失敗させる。
- **AC10**: `scripts/tests/syslog_weekly_digest/`のテストを、上の性質に合わせて更新し、追加する。既存の性質(予算、マスク、取得失敗の扱い)のテストも引き続き通る。

## 8. 範囲外

- `ERROR_QUERY_LIMIT`・`MAX_LINE_LENGTH`・`MAX_SERIES`を変えない(§4.3)
- Semaphoreのテンプレート、schedule、本番ジョブを変えない。quoryへの反映(push)と本番実行もしない
- operator-runtimeの`settings.json`(Operatorの読み取り許可)を変えない。必要な1行は報告に書き、Yoshinobuが当てる
- 検知(alerting)はしない。件数の多寡でSlackのstatusを変えない(現行どおり)
- Policy `log_observability_policy.md`の本文は、送り先と「要約を送る」という記述のままで成り立つため、変えない(実装後に読み直して確かめる)

## 9. 工程

計画Reviewerは省く(既存roleの出力形式の変更で、新しい実行経路・権限・本番の状態変更を持ち込まないため)。工程は次のとおり。

- Implementer: Codex
- 差分Reviewer: 別体
- Tester
- commitはansyのローカルまで
