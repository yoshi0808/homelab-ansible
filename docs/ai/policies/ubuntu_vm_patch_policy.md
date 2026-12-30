# Ubuntu VM Patch Policy

本書はhomelabのUbuntu nodeに対するpatch、reboot、healthcheck、通知、および全nodeに共通の設定の許可、禁止、停止条件、判断軸の正本である。環境事実と実装・運用詳細は対応Contextを参照し、競合時は本Policyを優先する。

## 1. 目的

<!-- UV-001 -->
homelabのUbuntu nodeに対するpatch運用方針を定義する。

<!-- UV-002 -->
Ubuntu nodeはUbuntu Proによる自動patch適用を基本とする。monnieの監視製品は、UV-096の範囲で週次のjobも当てる。

Ansibleの役割はpatch適用そのものではなく、基本として次の範囲に限定する。例外はUV-096の週次のjobである。

<!-- UV-003 -->
- nodeの特性に応じたreboot timingを制御する。
<!-- UV-004 -->
- sensitive VMのreboot後にservice疎通を確認する。
<!-- UV-005 -->
- sensitive VMの日次healthcheckを行う。
<!-- UV-006 -->
- 異常時とreboot実行時に通知する。

## 2. 対象と実行範囲

nodeごとに方針1「計画的reboot」または方針2「自動reboot」を選ぶ。

<!-- UV-007 -->
停止影響の大きいserviceを持つVMは方針1とし、深夜の計画的rebootをAnsibleで管理する。

<!-- UV-008 -->
開発、backup、検証、infra管理node等は方針2とし、自動rebootとする。

<!-- UV-009 -->
`authy`は方針1とし、`reboot_required`の場合だけ計画的にrebootしてhealthcheckする。

<!-- UV-010 -->
`monnie`は方針1とし、`reboot_required`の場合だけ計画的にrebootしてhealthcheckする。

<!-- UV-011 -->
`ansy`は方針2とし、rebootのタイミングを固定時刻で決めずunattended-upgradesに委ねる。`ubuntu_nightly.yml`の管理対象にしない。

<!-- UV-012 -->
`quory`は方針2とし、固定時刻に自動rebootさせ、`ubuntu_nightly.yml`の管理対象にしない。

<!-- UV-013 -->
Ubuntu nodeを追加する場合はSystem Contextの対象表へ追記し、方針1または方針2のどちらを採用するか明示する。

<!-- UV-014 -->
security patch、ESM patch、ESM Apps patchの定常更新はUbuntu Proとunattended-upgradesが自動実行する。

<!-- UV-025 -->
non-apt productはgeneric registryへ登録済みの対象だけを、`ubuntu_vm_full_upgrade_operation=inspect`のmonthly実行時に確認する。

<!-- UV-026 -->
non-apt productの初期対象は`monnie`へmanual installされたPrometheusだけとする。

## 3. 対応するPlaybook

次の11入口を本Policyに関連する索引として列挙する。列挙自体は変更操作の許可を意味せず、実行可否は本Policyの各UV規範、playbook先頭のtester-gate、入力gateをすべて満たす場合に限る。

| Playbook | Policy上の役割 |
|---|---|
| `radius_healthcheck.yml` | `authy`のread-only healthcheck |
| `monitoring_healthcheck.yml` | `monnie`のread-only healthcheck |
| `ubuntu_nightly.yml` | 方針1 VMのreboot lifecycleに従属する条件付きrebootとpost-check |
| `ubuntu_vm_full_upgrade.yml` | monthly read-only判定と確認付きsingle-node manual apply |
| `prometheus_update_check.yml` | non-apt Prometheusの確認・manual update・rollbackの専用入口。UV-035〜UV-039が許可・禁止境界を定める |
| `monnie_package_update.yml` | monnieの監視製品(Grafana / Loki / Alloy / unpoller)を1製品ずつ確認・update・rollbackする入口。UV-096が範囲を定める |
| `monitoring_weekly_update.yml` | UV-096の「承認なしで当てる範囲」を、人の承認なしに1製品ずつ当てる週次の入口。UV-097が条件を定める |
| `ubuntu_ipv6_disable.yml` | IPv6を禁止する設定を1台へ入れる・確かめる・戻す入口(UV-099) |
| `dracut_no_network.yml` | 起動の途中でネットワークを動かさないdracutの設定を1台へ置く入口(UV-100) |
| `serial_getty_mask.yml` | 使わないシリアル端末(COMポート)のログイン待ち受けを無効にする入口(UV-101) |
| `initramfs_rebuild_reboot.yml` | 起動用ファイル(initramfs)を作り直し、中身を確かめてから1台を再起動する入口(UV-103) |

`prometheus_update_check.yml`はmonnieのnon-apt Prometheusを対象に、`prometheus_update_check_operation=inspect|update|rollback`を1本のplaybookで扱う。

<!-- UV-053 -->
`ubuntu_nightly.yml`は方針1 VMだけを対象とする。`ubuntu_vm_full_upgrade.yml`は方針2 nodeも月次の点検と確認付きsingle-node manual applyの対象に含め、manual applyでrebootが必要になった場合は、そのapplyがrebootまで行う(quoryは遅延reboot)。この経路は人の判断によるmanual applyであり、UV-011 / UV-012のreboot契機の規定は変えない。

<!-- UV-054 -->
方針1 VMには、そのVMが提供するserviceに応じた専用healthcheck playbookを用意する。

<!-- UV-058 -->
healthcheck playbookはmanualで単体実行してよい。

<!-- UV-059 -->
`ubuntu_nightly.yml`は方針1 groupだけを対象とする共通の深夜reboot入口とする。

## 4. 判断軸

### アップデートとアップグレード

<!-- UV-085 -->
**アップデートとアップグレードを同じ判定に混ぜない。**

| | アップデート | アップグレード |
|---|---|---|
| 動くもの | 系統内のリビジョン・シリアル番号 | バージョン(系統を跨ぐ) |
| aptの担い手 | Ubuntu Pro / unattended-upgradesが当てる。**その対象外はmonthly full-upgradeへ回る**(UV-018) | monthly full-upgrade |
| apt以外の担い手 | 週次に機械が検知する(UV-035〜UV-038) | monthlyの判定で提示する |
| monnieの監視製品(UV-096) | 表の範囲は週次のjobが当てる | 人が承認して当てる |

**aptはこの2つのレーンに跨がる。** Ubuntu Pro / unattended-upgradesが当てない通常更新はmonthlyへ回るため、apt側は周期だけでレーンを決められない。

<!-- UV-086 -->
**Ubuntu Pro / unattended-upgradesが対象とするaptのアップデートは、人の判断を経ずに当たる。** この経路にSemaphoreは関与しない。**その対象外のapt更新はmonthly full-upgradeへ回り、適用は人が行う**(UV-018、UV-085)。人が承認したapplyをOperatorが起動する形も、人が行う適用に含む(UV-095)。**例外として、UV-096の表に載せた製品は、表の「承認なしで当てる範囲」の版を、週次のjobが当てる**(UV-097)。表に載せていないapt以外のプロダクトのアップデートは、機械が検知するところまでとし、適用は人がnamespaced operationを明示して行う。

<!-- UV-087 -->
**アップグレードの採否と適用する版の指定は人が行う。** 製品ごとの系統の幅はUV-096が定める。機械は検知して提示するところまでとし、**「上げるべき」を表すStatusを持たない。** 系統を移すかどうかを機械に判定させない。

<!-- UV-088 -->
**アップデートの検知は、運用中の系統の中だけを見る。系統外の版を、週次の通知に出さない。**
**ただし、検知の対象が系統の外にあることを伝えるときは、いま入っている版を示してよい。**
系統が古びたことは、アップグレード側の判定が示す。

<!-- UV-089 -->
**apt以外のプロダクトが運用する系統は、明示された値で持つ。** UV-096の製品の系統の幅も、表の正本欄に挙げた値で持つ。release本文などの自由文から系統の性質を判定しない。系統に該当する版が1件も無い場合は、更新なしと区別できる状態として扱う。

<!-- UV-096 -->
**monnieの監視製品の版の上げ方は、製品ごとに次の表で定める。** マイナーはセキュリティ対応として上げ、メジャーは破壊的な変更を想定して確認の上で上げる。Grafanaだけは、マイナーも確認の側に置く。「承認なしで当てる範囲」は、週次のjob(`monitoring_weekly_update.yml`)が当てる。「承認の後で当てる範囲」は、UV-098で当てる。**表のaptの製品は、monthly full-upgradeの判定とapplyでは今の版に留め、その候補は通知でほかの候補と分けて示す。** 版の変わらない入れ直しは止めない(UV-023)。版が変わるとき、削除されるとき、または今の版に留められたかを確かめられないときは、monthlyの判定は`BLOCKED`とし、applyは当てずに止める。**表に無いパッケージは、今までどおりmonthly full-upgradeで扱う。**

| 製品 | 承認なしで当てる範囲 | 承認の後で当てる範囲 | 系統の幅の正本 |
|---|---|---|---|
| Loki / Alloy / unpoller(apt) | 同じメジャーの中(マイナーを含む) | メジャー | `roles/monnie_package_update/defaults/main.yml` |
| Grafana(apt) | 同じマイナーの中 | マイナーとメジャー | 同上 |
| Prometheus(apt管理外) | 運用中の長期サポート系統の中 | 次の長期サポート系統 | `roles/prometheus_update_check/defaults/main.yml` |

**UniFiダッシュボードの上流の版は、自動では取り込まない。** 取り込むかどうかは、毎回人が決める。

<!-- UV-097 -->
**週次のjobは、UV-096の表の製品を1つずつ当てる。** 当てる前に、Proxmoxの週次パッチとmonthly full-upgradeのapplyが動いていないこと、Proxmoxの週次パッチが直近24時間に失敗していないことを、Semaphoreの履歴で確かめる。**確かめられないときは、何も当てずに見送る。** 1製品が失敗しても、自動で戻して動作を確かめられたとき、または当てる前に失敗してserviceの起動を確かめられたときは、残りの製品を続ける。それ以外の失敗では、残りを見送る。

<!-- UV-098 -->
**UV-096の「承認の後で当てる範囲」の版は、Yoshinobuが承認する前に当てない。** 起動の経路はEXEC-060に従う。

### Statusとreason

<!-- UV-090 -->
**Statusはmonthly full-upgradeの判定結果を1語で表す。取りうる値は次の5つだけである。**

| Status | 意味 | apply | 通知先 | 重大度 |
|---|---|---|---|---|
| `BLOCKED` | 判定が信用できない、または止めるべき理由がある | 不可 | `#alerts` | critical |
| `MAJOR_UPGRADE_DETECTED` | 通常の月次では起こらない規模の変化を検出した | 不可 | `#patches` | warning |
| `REVIEW_REQUIRED` | 適用してよいが、当てる前に人が中身を見る | 可 | `#patches` | warning |
| `UPGRADE_READY` | 重要コンポーネントの更新もremoveも無い | 可 | `#patches` | ok |
| `NO_UPDATES` | 適用候補が無い | 可 | `#patches` | info |

<!-- UV-091 -->
**`UPGRADE_READY`は適用の推奨ではない。** 重要コンポーネントに該当が無いことだけを表す。適用するかどうかは人が決める(UV-087)。

<!-- UV-092 -->
**判定は上から順に当て、最初に該当したものを採る。** 個々の判定条件と閾値は実装を正本とし、本Policyへ写さない。

<!-- UV-093 -->
**reasonはそのStatusになった理由を人へ伝える自由文である。** Statusと対で出し、reasonを根拠にした自動判定を行わない。**Statusが同じでも理由が異なる場合があるため省略しない。**

<!-- UV-094 -->
**Statusを昇格させてよいのは、applyの可否・通知先・重大度のいずれかを変える必要があるときだけである。** 人に知らせることだけを理由に昇格させない。知らせる場所はreasonと通知本文とする。

### Monthly full-upgradeとnon-apt

<!-- UV-018 -->
Ubuntu Pro / unattended-upgradesの対象外となる通常更新はmonthlyにnode単位で判定し、`#patches`へ通知する。

<!-- UV-021 -->
hold packageはread-onlyで収集し、1件以上ある月だけphasing保留の直後に件数とnameを表示する。

<!-- UV-022 -->
hold一覧をStatus、重要package、件数閾値、apply判断に使用しない。

<!-- UV-023 -->
`unpoller`の同一version文字列候補は既知のrepository metadata事象として候補表示に残す。

<!-- UV-024 -->
同一version文字列だけを根拠とする専用除外判定を設けない。

<!-- UV-027 -->
non-apt versionはcurrentとlatestをread-only GETし、両方を数値versionとして取得できた場合だけ比較する。

<!-- UV-032 -->
両方の取得成功と数値比較によりupdateありが確定した場合、reasonを追加する。**Statusは昇格させない**(UV-094)。apt以外のプロダクトのアップグレードの採否は人が決めるものであり(UV-087)、monthlyの判定は事実の提示に留める。

<!-- UV-033 -->
既存の`BLOCKED`または`MAJOR_UPGRADE_DETECTED`をnon-apt結果によって降格させない。

<!-- UV-034 -->
取得、JSON parse、version比較の失敗はbest-effort / fail-quietとして通知とreportだけに残し、Statusを変更せずplaybookも失敗させない。

<!-- UV-084 -->
方針1 VMの主力serviceに影響するpackageがmonthly full-upgrade候補に含まれる場合、通知でその影響を明示し、他候補に埋没させない。対象serviceと具体的package patternはrole defaultsを正本とする。

### Rebootとhealthcheck

<!-- UV-042 -->
方針1はnightlyで`reboot_required`を確認し、必要な場合だけrebootする。

<!-- UV-047 -->
方針2はunattended-upgradesが`reboot_required`を検出した場合に自動rebootする。

<!-- UV-051 -->
方針1ではreboot-required fileが存在すればreboot要と判定する。

<!-- UV-052 -->
方針1ではneedrestartがreboot要と判定した場合もreboot要とする。UV-051と本条件の関係はORである。

<!-- UV-056 -->
healthcheckが`WARNING`または`CRITICAL`なら通知対象と判定する。

### Ubuntu nodeの共通設定と、反映のための再起動

この項の設定と再起動は、UV-002が定めるAnsibleの役割の範囲の、もう1つの例外として行う。

<!-- UV-099 -->
**IPv6を禁止する。新しく立てるUbuntuにも必ず入れる。** 自分自身との通信に使う `::1` を除き、どのネットワークの口にもIPv6アドレスを持たせない。IPv6は使っておらず、IPv6の通信でファイアウォールを避けられる脆弱性(CVE-2026-139281)への対応として禁止した。

<!-- UV-100 -->
**起動の途中でネットワークを動かさないように、dracutを設定する。新しく立てるUbuntuにも必ず入れる。** 動かすと、UV-099のIPv6の禁止が解けることがある。

**例外として、起動の途中でネットワークを使うnodeには入れない。** ネットワーク越しに起動するnodeや、ネットワークを使ってディスクの暗号を解くnodeのことである。`dracut_no_network.yml` は、置く前にこれを確かめ、当てはまるか、判定できなければ、何も変えずに止まる。

> **注釈: dracutと、この設定が要る理由**
>
> - **initramfs**は、Ubuntuが起動の最初に読み込む小さな起動用ファイルである。ディスクの本体を使えるようにするまでの間だけ働く。**dracut**は、このinitramfsを作る道具で、必要な部品(dracutのモジュール)を選んで中に詰める。
> - 2026-12-11にansyでinitramfsを作り直したとき、`systemd-networkd` というモジュールが入った。これは起動の途中でネットワークを動かす部品である。その結果、起動中にeth0(ansyのネットワークの口)の `disable_ipv6` が0に戻り、IPv6の禁止が効かなくなった。
> - そこで、`/etc/dracut.conf.d/90-no-network.conf` に `omit_dracutmodules+=" net-lib systemd-networkd "` と書き、ネットワーク用の2つのモジュールをinitramfsに入れないようdracutに指示する。設定ファイルの中身の正本は `roles/dracut_no_network/files/90-no-network.conf` である。
> - 今のUbuntu nodeは自分のディスクから起動するので、起動の途中でネットワークは要らない。ネットワーク越しに起動するVMには当てはまらない。
> - 出典: `docs/ai/reviews/dracut_no_network/2026-12-13_001_requirement.md`

<!-- UV-101 -->
**シリアル端末(COMポート、`ttyS0`)のログイン待ち受けを無効にする。** シリアル端末は、画面とキーボードの代わりにCOMポートの線をつないで操作する、古くからある方法である。VMにはつながる先のCOMポートが無いのに、Ubuntuが待ち受けを始めようとして失敗し、約10秒おきにエラーを出し続けるためである。VMの操作はProxmoxのWeb画面で行えるので、無効にしても困らない。

quoryは対象にしない。物理機で実物のCOMポートがあり、このエラーも出ていないためである。`serial_getty_mask.yml` は、対象を省くとquoryにも当たる。**実行するときは必ず対象を指定し、quoryを入れない。**

<!-- UV-102 -->
新しく立てたUbuntuには、UV-099とUV-100の設定を両方入れてから、UV-103を行う。どちらかが欠けていると、UV-103の検査で止まる。

<!-- UV-103 -->
**UV-099とUV-100の設定を入れたら、initramfsを作り直して再起動する。** dracutの設定は、作り直して再起動するまで効かないためである。`initramfs_rebuild_reboot.yml` で1台ずつ、毎回Yoshinobuの承認を得て行う。作り直した中身を確かめ、合格しなければ再起動しない。

このジョブのplaybookは、自分ではSlackへ通知しない(UV-006の例外)。成功も失敗も、Semaphoreが`#semaphore`へ短く知らせる。くわしい結果はOperatorがチャットで報告する。

今の4台でやり直すときは、ADR-019に従う。

## 5. ライフサイクル・処理フロー

### 定常更新とmanual apply

<!-- UV-016 -->
aptのpost-install scriptによるservice自動restartは、更新を深夜の低需要時に行いhomelabでの実害がほぼないことを条件に許容する。

monthly full-upgradeはhealthcheck、simulation、分類、通知の順に判定し、manual applyでは確認gateを先に通す。実装の詳細はcodeと`playbooks/README.md`、運用順序はOperations Contextを参照する。

### 方針1のreboot

<!-- UV-040 -->
方針1 VMは`Unattended-Upgrade::Automatic-Reboot`をfalseにする。

<!-- UV-041 -->
方針1 VMのreboot timingはAnsibleが制御する。

<!-- UV-043 -->
reboot後は対象VMのservice状態と疎通を確認する。

<!-- UV-044 -->
`authy`のpost-checkはFreeRADIUSの状態と1812/udp、1813/udpのlistenを確認する。

<!-- UV-045 -->
`monnie`のpost-checkはPrometheusの9090/tcp、Grafanaの3000/tcp、Lokiの3100/tcpのlistenを確認する。

### 方針2のreboot

<!-- UV-046 -->
方針2 nodeは`Unattended-Upgrade::Automatic-Reboot`をtrueにする。

<!-- UV-049 -->
`ansy`は再構築とbackupを前提に自動rebootを許容する。

<!-- UV-050 -->
`quory`は自身がAnsible実行基盤であるためnightlyで管理せず、`Automatic-Reboot-Time`を固定する。

### Nightlyとhealthcheck

<!-- UV-055 -->
healthcheckはread-onlyでservice状態を収集、判定、reportする。

<!-- UV-057 -->
朝のhealthcheckで前夜reboot後のservice稼働を確認する。

<!-- UV-060 -->
nightlyは最初に`reboot_required`を確認する。

<!-- UV-061 -->
`reboot_required=false`ならrebootせず、通知もしない。

<!-- UV-062 -->
`reboot_required=true`ならreboot実行前に開始通知する。

<!-- UV-063 -->
開始gate通過後にrebootを1回実行する。

<!-- UV-064 -->
reboot後は起動完了を待つ。

<!-- UV-065 -->
起動後に対象VMのservice状態を確認する。

<!-- UV-066 -->
post-check結果を`OK`・`WARNING`・`CRITICAL`として通知する(channel / statusはUV-076)。

### Scheduler

<!-- UV-079 -->
systemd timerを使う場合は`quory`上で実行する。定常job(nightly reboot判定、healthcheck等)の実行基盤(systemd timerまたはSemaphore Schedule)と正確な時刻はOperations Contextを正本とし、実行基盤の変更はpatch / reboot許可を拡張しない。

<!-- UV-080 -->
`authy`のnightly reboot判定(`ubuntu_nightly.yml`)は日次で自動実行する。

<!-- UV-081 -->
`authy`のhealthcheck(`radius_healthcheck.yml`)は日次で自動実行する。

<!-- UV-082 -->
monitoring healthcheck(`monitoring_healthcheck.yml`)は日次で自動実行する。

## 6. 通知方針

<!-- UV-020 -->
monthly判定の通知にはinstall、remove、phasing保留の件数とpackage別versionを表示する。

<!-- UV-028 -->
non-apt updateありの場合はcurrentからlatestへの変化を通知し、reportへ保存する。UV-096の「承認なしで当てる範囲」に無い版は、manual updateが必要であることも通知する。

<!-- UV-029 -->
non-apt latestの場合はcurrent versionとlatest状態を通知し、reportへ保存する。

<!-- UV-030 -->
non-apt取得または比較失敗の場合はcurrent / latestのreturn codeを通知し、reportへ保存する。

<!-- UV-031 -->
reportの`nonapt`にはname、current、latest、state、current / latest return code、HTTP status、noteを保存する。

<!-- UV-067 -->
nightlyで`reboot_required=false`なら通知しない。

<!-- UV-068 -->
reboot後のpost-checkが`OK`なら、reboot実施と`OK`を通知する。

<!-- UV-069 -->
reboot後のpost-checkが`NG`なら`CRITICAL`を通知する。

<!-- UV-070 -->
full-upgradeのmonthly inspectとmanual applyはnode単位で通知し、通常は`#patches`、`BLOCKED`の場合だけ`#alerts`を使う。

<!-- UV-071 -->
healthcheckが`OK`なら通知しない。

<!-- UV-072 -->
healthcheckが`WARNING`なら通知する。

<!-- UV-073 -->
healthcheckが`CRITICAL`なら通知する。

<!-- UV-074 -->
深夜通知は翌朝確認する運用を許容する。

<!-- UV-075 -->
Slack通知は`common_slack` role経由で行い、WebhookはAnsible Vaultで管理する。

<!-- UV-076 -->
nightly、full-upgrade、healthcheckを次のchannel / statusへ割り当てる。

| 状況 | channel | status |
|---|---|---|
| nightly: reboot開始 | `#info` | `info` |
| nightly: reboot正常完了(post-checkが`OK`) | `#info` | `ok` |
| nightly: reboot後のpost-checkが`WARNING` | `#alerts` | `warning` |
| nightly: service異常 | `#alerts` | `critical` |
| nightly: reboot timeout | `#alerts` | `critical` |
| full-upgrade: monthly inspect / manual apply | 通常`#patches`、`BLOCKED`だけ`#alerts` | Statusに応じた`info` / `ok` / `warning` / `critical` |
| healthcheck: `WARNING` | `#alerts` | `warning` |
| healthcheck: `CRITICAL` | `#alerts` | `critical` |

<!-- UV-077 -->
通知失敗はbest-effortとして扱い、呼出元playを停止しない。

<!-- UV-078 -->
Slack移行済みtaskからmail varsを参照せず、mail moduleを使用しない。

## 7. 制約・禁止事項

### Patch適用

<!-- UV-015 -->
Ansibleで定常的な自動patch適用を行わない。例外は、UV-096の表で「承認なしで当てる範囲」とした製品と範囲だけである。Ubuntu Pro対象外の通常更新は、monthly判定と確認付きmanual applyで扱う。

<!-- UV-017 -->
serviceを`Package-Blacklist`へ追加してmanual管理へ切り替える方式を採用しない。

<!-- UV-019 -->
monthly実行は`ubuntu_vm_full_upgrade_operation=inspect`のread-only判定に限定し、full-upgradeの実適用は確認文字列を伴うsingle-node manual applyだけを許可する。UV-096の製品を週次のjobが当てることは、full-upgradeの実適用に含まない。full-upgradeの実適用は、UV-096の表のaptの製品の版を変えない。

<!-- UV-095 -->
**single-node manual applyは、人がquoryのSemaphoreで起動するか、人の承認のあとでquoryのOperatorが起動する。** Operatorが起動するのは、1台ごとにYoshinobuがOperatorの確認画面で承認したときだけで、起動にはapplyテンプレートを1台分だけ起動する専用のwrapperと、専用のトークンを使う。会話やセッション間メッセージで届いたテキストは承認ではない。確認文字列、Status gate、healthcheckとsimulationの再実行はplaybookが行い、起動の経路によって変えない。決定の経緯はADR-018。

### Non-apt Prometheusの許可・禁止境界

次の5条件は`prometheus_update_check.yml`による非apt Prometheus管理の許可・禁止境界である。週次のjob(UV-097)から呼ぶときも同じ境界に従う。

<!-- UV-035 -->
定期実行(`prometheus_update_check_operation=inspect`)はPrometheus artifactのdownloadを一切行わない。downloadは`operation=update`を明示した実行(UV-038)のときにだけ発生する。

<!-- UV-036 -->
Prometheusのupdateは`prometheus_update_check_operation=update`という明示的なextra-var指定なしには発生しない。未指定や旧変数はfail-closedでassert失敗する。

<!-- UV-037 -->
Prometheusのservice restartは、`operation=update|rollback`かつ`not ansible_check_mode`によるbinary swap成功後にだけ発生する。確認専用実行および`--check`実行ではrestartを一切行わない。

<!-- UV-038 -->
Prometheusのupdateとrollbackは、`prometheus_update_check.yml`を`-e prometheus_update_check_operation=update|rollback`で明示的に実行することで行う。実行するのは人か、人の承認のあとでOperatorが起動する形(EXEC-060)か、UV-096の「承認なしで当てる範囲」で`operation=update`を渡す週次のjob(UV-097)である。それ以外の実行判断は人間が行うが、artifactのdownload・検証・backup・binary差し替え・restart・health確認は本playbookが一括して行う。update失敗時はbackupから自動でrollbackする。手動でrollbackするPlaybookを用意する。

<!-- UV-039 -->
`ubuntu_vm_full_upgrade_operation=apply`のapt full-upgrade適用経路(`ubuntu_vm_full_upgrade.yml`)ではnon-apt Prometheusのcheckを実行しない。

### Rebootと対象境界

<!-- UV-048 -->
方針2 nodeを`ubuntu_nightly.yml`の自動適用と、固定時刻のreboot lifecycleの対象にしない。監視と月次のfull-upgrade(点検と確認付きmanual apply)の対象からは外さない。

## 8. 変更履歴

| 日付 | 変更 |
|---|---|
| 2026-05-09 | 初版作成 |
| 2026-07-17 | 旧v1.5へ更新 |
| 2026-07-24 | Git HEADの旧289行版を標準8節へ再編。Policy核を維持して非規範のSystem / Repository / Operations情報をContextへ分離し、§3.4の既知実装不一致を未解決のまま見える化 |
| 2026-07-25 | UV-035〜UV-039を`prometheus_update_check.yml`の現行実装に合わせて再定義 |
| 2026-09-09 | dry_run衝突をnamespaced operationとnative checkの二軸へ移行し、旧入力はreject-only guardとして保持 |
| 2026-07-25 | UV-079〜UV-082をSemaphore移行済みの実態に合わせて再定義し、具体的な時刻表記をOperations Contextへ委譲。単独で浮いていたUV-083をUV-079へ統合し削除。主力product明示の規範としてUV-084を追加し、`ubuntu_vm_full_upgrade`のunpoller対応(実装)と対応付け |
| 2026-08-23 | アップデート(系統内のリビジョン)とアップグレード(系統を跨ぐバージョン)の軸をUV-085〜UV-089として明文化。aptが両レーンに跨がることと、apt以外の適用が人の明示を要すること(UV-035〜UV-038)を、現行の境界どおりに書いた。実装にしか無かったStatus 5値とreasonの定義をUV-090〜UV-094として取り込み、`UPGRADE_READY`が適用の推奨でないことを明記。UV-032からapt以外の結果によるStatus昇格を外し、事実の提示に留めた |
| 2026-12-12 | UV-095を新設し、single-node manual applyの起動を、人の承認のあとでquoryのOperatorが行えるようにした(Yoshinobu決定、ADR-018)。UV-086に、その形も人が行う適用に含むことを足した。承認は1台ごとに人が行い、playbookのgateは変えていない |
| 2026-12-20 | UV-048を「方針2 nodeを`ubuntu_nightly.yml`の自動適用と固定時刻rebootの対象にしない」へ狭め、UV-053を、月次full-upgradeが方針2 nodeを点検と確認付きmanual applyの対象に含める形へ改めた(Yoshinobu決定)。旧文は他の4 Policyが定めるansy / quoryの監視・管理と、本Policy §3の対応playbookの列挙と両立していなかった |
| 2026-12-20 | UV-066にpost-checkの`WARNING`を加え、UV-076にnightlyのreboot後post-checkが`WARNING`のときの行(`#alerts` / `warning`)を足した。実装はWARNINGを`ok`として送っていたので、実装をUV-076に合わせて直した(Yoshinobu決定)。案件記録: `docs/ai/reviews/policy_audit_small_bundle/` |
| 2026-12-28 | UV-096〜UV-098を新設し、monnieの監視製品の版の上げ方を製品ごとの表で定めた(Yoshinobu決定)。Grafanaだけをマイナーも確認の側に置いたのは、Grafanaのマイナー更新でUniFiダッシュボードが描画できなくなった前例による。表の「承認なしで当てる範囲」を週次のjobが当てる例外を、UV-002 / UV-015 / UV-019 / UV-028 / UV-035 / UV-038 / UV-085 / UV-086に足した。UV-087 / UV-089に、系統の幅をUV-096が定めることを足した。§3の索引に`monnie_package_update.yml`と`monitoring_weekly_update.yml`を足した。案件記録: `docs/ai/reviews/monnie_package_update/` |
| 2026-12-28 | UV-096に、表のaptの製品をmonthly full-upgradeの判定とapplyで今の版に留め、候補を分けて示すこと、留められないときは止めることを足した。UV-019に、full-upgradeの実適用がそれらの版を変えないことを足した(Yoshinobu決定)。UV-038の実行者に、人の承認のあとでOperatorが起動する形(ADR-023)を足した。案件記録: `docs/ai/reviews/monnie_package_update/` |
| 2026-12-30 | UV-099〜UV-103を新設し、Ubuntu nodeの共通設定(IPv6の禁止、dracutの設定、シリアル端末の待ち受けの無効化)と、initramfsの作り直しと再起動の決まりを足した。新しく立てるUbuntuにもIPv6の禁止を必ず入れること、dracutのことを注釈で書くこと、シリアル端末の待ち受けを無効にすること、dracutの設定も新しく立てるUbuntuに必ず入れること、initramfsの再起動のジョブの失敗をSlackへ出さずOperatorが報告することはYoshinobu決定(2026-12-30)。今の4台でinitramfsを作り直すときの決まりはADR-019に置いた。§3の索引に4本を足した。既存のUV番号の本文は変えていない。案件記録: `docs/ai/reviews/ubuntu_node_settings_policy/` |
| 2026-12-30 | UV-103の通知の文を直した(Yoshinobu決定)。「失敗してもSlackへ通知しない」は事実と違い、Semaphore自身が成功も失敗も`#semaphore`へ知らせている。通知しないのはplaybookだけである。通知の動きは変えていない。案件記録: `docs/ai/reviews/ubuntu_node_settings_policy/` |
