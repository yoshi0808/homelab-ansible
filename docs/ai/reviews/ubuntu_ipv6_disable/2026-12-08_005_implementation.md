# Ubuntu IPv6禁止 — 実装記録

Implementer、2026-12-08。契約は `_001_requirement.md` R1〜R10 / AC1〜AC5、計画承認は `_004_plan_review_r3.md`。実装とローカル自己検証を完了。実機ACの成立は未判定で、Coordinator / Tester / Yoshinobuへ引き継ぐ。

## 変更したファイル

- `playbooks/ubuntu_ipv6_disable.yml`: 単一の明示的 `target_host` を接続前に検査する入口。CLIの `rollback` / `rollback_to` をrole固有変数へmap。
- `playbooks/README.md`: 一覧へ1行追加。
- `roles/ubuntu_ipv6_disable/defaults/main.yml`: mode、timeout、ホスト別service/port/HTTP要件。
- 同role `tasks/main.yml`, `preflight.yml`, `transaction.yml`, `verify.yml`: 観測、判断、実行、レポート。
- 同role `files/state.py`: 設定の観測、隔離netplan計画、immutableな初回backup、PID1用の適用・復旧engine。
- 同role `files/controller.py`: 制御ノードからの新規IPv4 SSH、HTTP、monnieへのUDP syslog送信とLoki照合。
- 同role `filter_plugins/ipv6_guard.py`: ss / qnetdの純粋な解析と要件判定、SSH設定の取得。
- 同role `tests/test_guard.py`, `tests/test_playbook.py`: ローカル単体試験とdecoyのタスク経路検証。
- 同role `README.md`: CLI、証跡入力、backup識別子、制約と失敗時の動作。
- 本実装記録。

着手時の作業ツリーには案件フォルダの既存4文書が未追跡で存在した。それらは変更していない。stage / commit / push、他の既存ファイルの変更は行っていない。

## 設計判断

### netplan / cloud-init（R2〜R4・R7）

別ファイルによる配列の上書きには頼らない。`netplan get` のマージ結果を取得し、各deviceの `link-local` からIPv6だけを取り除く。明示的なIPv4 link-localは維持する。候補を `/tmp` の別rootへ書き、同じ `netplan get --root-dir`（libnetplanのparser + State検証）で読み直す。読み直した木と「元の木のlink-localだけを変更したもの」の完全一致を確認するため、IPv4アドレス・経路・DNSを含む他の値の変化は受理しない。元ソースの内容・mode・uid/gidも再照合し、計画後のdriftを適用前に拒否する。

`netplan generate --root-dir` は採用しなかった。インストール済み `/usr/share/netplan/netplan_cli/cli/commands/generate.py` を読んだところ、root指定にかかわらず `udevadm control --reload` を呼ぶためである。これを実行する前に静的調査で発見し、実行していない。`get.py` / `state.py` の `NetplanConfigState` は指定rootのparser/State構築とdumpだけであることを確認した。実際の `get` を使う試験も `/tmp` のfixtureだけを対象にした。

適用時は `/etc/netplan/*.yaml` をマージ済みの `99-ubuntu-ipv6-disable.yaml` へ統合し、cloud-initのネットワーク生成を `99-ubuntu-ipv6-disable.cfg` の `network: {config: disabled}` で抑止する。cloud-init生成の元ファイルの名前・コメント・分割形態を維持する必要はないと判断した。これにより初期生成ファイルへの編集が再生成で失われる経路を除く。rollback時は元ファイルを内容・所有者・mode・存在状態ごと復元する。`/run/netplan` / `/lib/netplan` に追加YAMLがある場合、未対応device種別、後続cloud-init設定が抑止を上書きする場合は変更前に停止する。未知の構成を推測で変換しない。

sysctl drop-inは all=1 / default=1 / lo=0。即時にもall→default→各interfaceの順で明示的に書く。rollbackも初回backupの実効値を同じ順で書き戻す。`sysctl --system` による暗黙の復元に頼らない。消滅した元interfaceの再作成は扱わず、rollback後の元interface不足は比較失敗として報告する。GRUB・ufwは変更しない。

参照: [Netplan YAML](https://netplan.readthedocs.io/en/stable/netplan-yaml/)、[netplan get](https://netplan.readthedocs.io/en/stable/netplan-get/)、[cloud-init network configuration](https://docs.cloud-init.io/en/23.2.2/reference/network-config.html)。

### dead-man switch / rollback（R3b・R7・AC5）

最初のapply前に `/var/lib/ubuntu-ipv6-disable/backups/original.json` をatomicに作り、その後は上書きしない。元netplan全ファイル、管理対象sysctl/cloud-initファイルの存在状態、元sysctlの all/default/lo/各interface とマージ済みnetplanを保持する。再実行時は初回backupも検証する。rollback直前の状態は `pre-rollback-<run_id>.json` として別途退避し、`rollback_to` で選択可能。backup不在・未知の識別子は失敗する。

設定変更前に `systemd-run --on-active=600s --timer-property=AccuracySec=1s` で復旧serviceを予約し、timerがactiveであることを確認する。設定適用も別のtransient serviceに任せ、SSH/Ansibleの接続寿命から切り離した。timerのengine・backupはroot専用。`flock` とpending tokenで同時実行と取消/復旧の競合を制御する。取消直前に起動待ちになった復旧は、取消済みtokenを見たら設定を変えず終了する。

完了markerは設定適用終了後だけに作り、制御ノードがIPv4で新しいSSH接続を開き、無対話sudoでそのmarkerを読み取る。SSHの多重化を無効にし、接続先IPv4・ホスト鍵検証を固定する。さらにR5の自動検証を通してからtimerを止める。各失敗はreportを残して非ゼロ終了する。可能なら同じ独立復旧serviceを直ちに開始して復旧markerと新規IPv4 SSHを確認し、接続不能ならtimerを残す。成功前に再起動しない（transient timerは再起動で失われる）。

apply失敗の復旧先は常に初回適用前。rollback中の接続断は、そのrollback直前の退避へ戻る。rollback結果では元sysctl実効値・netplan一致・新規IPv4 SSHを必須とし、IPv6禁止や旧サービスの健全性をrollback成功条件にはしない。観測したサービス状態はreportへ残る。

### IPv4提供 / qnetd / R5（R5・R6・R9）

`ss -4/-6 -H -O -lntup -e --inet-sockopt` を収集し、lo以外のIPv6待受ごとにprotocol/port/プロセス名・PIDと根拠を表示する。IPv4提供の根拠は、IPv6 wildcardの明示的 `v6only:0`、または同じプロセス/PID・protocol・portの非loopback IPv4待受。`[::]` や `*` だけでは判断しない。取得失敗・未知形式・owner欠落・根拠なしは適用前に停止する。rollbackではIPv6-only状態が復旧を妨げないようR6の適用判定を要求しない。

qnetdは `corosync-qnetd-tool -l -v` の接続元を、対象側で実行時に解決したpve1/pve2のIPv4へ対応付け、Node IDを推測しない。単一cluster・両接続の一意性・各membershipが両Node IDを含むこと・Ring IDの一致を要求する。欠落・未知形式・不一致は失敗。これは適用前・適用後・verifyで実行する。再起動はplaybookに実装せず、再起動直前の同じ確認はYoshinobuへ引き継ぐ。参照: [qnetd-tool manual](https://manpages.ubuntu.com/manpages/noble/man8/corosync-qnetd-tool.8.html)。

R5は非lo IPv6アドレス、全interfaceのsysctl、failed units、ホスト別service/port、fresh IPv4 SSH、HTTPのIPv4応答を検査する。HTTPのredirect/proxyを無効にする。9096はgRPC、5403はqnetdなのでHTTP probeに含めない。monnieのsyslogは制御ノードからIPv4/514へ固有tokenを送り、IPv4宛Lokiの全job streamからそのtokenの新規行を検索する。

monnieは既存 `monitoring-healthcheck.sh` をそのままstdinから実行し、既存SAFE healthcheckと同じcritical条件（service/port/収集成功/memory・disk <90%）をAnsibleで照合する。既存 `check.yml` はcollectorを配置するtaskも含むため、verifyの無変更性を守るため直接includeしない。この事情でcritical条件の比較だけを新roleへ置いた。既存collectorの変更はしていない。

authyのWi-Fi新規認証は自動判定に含めず、reportの `manual_followup` に未確認として出す。`after.latest_operation_completed_at` が実際の適用/rollback完了時刻（JST）なので、認証成功ログの比較にはreport開始時刻ではなくこれを使う。

### モード・証跡・復旧準備（R1・R3c・R5b・R8・R10）

apply（既定）/ verify / CLI `rollback=true` を用意した。verifyは設定・backup・timer・collector配置を変更しない。SSH/HTTP/テストsyslogと制御ノードへのJSON保存は実行する。`--check` は設定・backup・timer・reportの保存をせず、観測と隔離計画を実行して予定を表示する。`# tester-gate: check-mode-native`、変更blockは `not ansible_check_mode` と `destructive` tag。

consoleとJSONは同じreport変数から出力し、host、Git revision、JST時刻、適用前/後/再起動後、各自動項目、手動未確認事項を含める。保存先は制御ノードの `reports/ubuntu_ipv6_disable/<host>/<run_id>.json`。既存 `recovery-reports-helper` の名前制約と1階層hostディレクトリに適合する。dispatch側identityからも読める既存慣例のdirectory 0755 / JSON 0644とし、秘密を含み得るnetplan原文・backupをreportへ含めない（該当taskはno_log）。backupとengineはroot専用の別領域に置く。

変更前に独立した新規IPv4 SSHを実証し、R3c証跡入力を要求する。VMは実際のguest-exec経路・完了・rc=0・確認時刻、quoryは物理コンソール前にいる事実と確認時刻をreportへ記録する。R3cの実行をこのplaybookがPVEへ接続して代行することはない。sandbox/ansyの適用・rollbackはCoordinator、本番3台はquory端末のYoshinobu。Testerはcheckとverify。CLI例はrole READMEを参照。

## ローカル自己検証

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v`: **21件成功**。ssのdual-stack/IPv6-only/別PID/loopback/取得失敗、qnetdの両layout・分断・片側欠落・Ring不一致・曖昧な名前対応、初回backup不変、rollback前退避、drift停止、netplan失敗時もsysctl復元、取消条件と取消後の復旧no-op、新規SSHのargvを検証。
- 実際の `netplan get --root-dir /tmp/...` でfixtureのbefore/afterを取得し、IPv4 link-local・DHCP4・DNS searchを保持してIPv6 link-localだけが消えること、元fixtureのbytesが不変なことを確認。実ホストのnetplan設定は読み書きしていない。
- decoy inventoryは `decoy_one` / `decoy_two`、local接続、become=false。roleのコピーを/tmpへ作り、state/controllerの観測programだけをfixtureへ置換。実際のtask/filterのapply `--check`、rollback `--check`、verify成功、verify失敗、0台/複数台拒否を完走。checkは `safe-ansible-check.sh` 経由、changed=0、report非作成。verifyは/tmpへのJSON保存と失敗時の非ゼロを確認。空list・None・dictなどを実際の下流filter/length/assertへ通した。fixture検証は実際のSSH、timer、sudo、サービス、ネットワークへの成立証明ではない。
- `ansible-playbook playbooks/ubuntu_ipv6_disable.yml --syntax-check -i /dev/null`: 成功。
- `ansible-lint --offline roles/ubuntu_ipv6_disable/tasks/*.yml playbooks/ubuntu_ipv6_disable.yml`: **0 failure / 0 warning**（依存pathspecのDeprecationWarningは別）。全YAML task fileは単体試験でも読込済み。
- `bash scripts/check-tester-gate.sh`: 成功、64 playbooks。
- `git diff --check`: 成功。新規YAML/Pythonも最終確認対象。

途中、decoyのbecomeを無効化し忘れた実行が、sandboxの `no new privileges` によってsudo段階で拒否された。rootとしてfixtureを実行する結果は不要なので、特権検証を捨て、become=falseの一般ユーザーによるfixtureのタスク経路検証へ縮小した。特権の再取得・sandboxの変更・別経路の昇格は行っていない。SSH設定lookupの誤りと試験側のJSON選択順依存もdecoyで検出し修正した。

実ホストへのAnsible/SSH/systemctl/sysctl/netplan apply、再起動、通知は実行していない。実行したnetplanは/tmp rootのgetのみ。作業ツリーと/tmp以外への変更はない。

## Coordinator / Testerへ引き継ぐ実機確認

1. **sandboxを先に**: 実際のguest-execを実復旧経路から完了rc=0まで確認して証跡を入力。check → Coordinator apply → Tester verify → Coordinator再起動 → Tester verify → Coordinator rollback。元の実効値とfe80の復帰、初回backup不変を確認する。
2. **dead-man switchを実証**: sandboxでtimerがactiveになった後にIPv4を故意に切断し、Ansible/SSHが切れても期限に復旧することを確認する。失敗させる設定は本roleへテスト用の迂回変数を設けず、Coordinatorの隔離された実機試験として用意する。適用途中失敗→即時/期限復旧→明示的rollbackも検証する。元backupが消えないこと、取消後に期限を過ぎても戻らないこと、復旧markerとjournalも確認する。
3. **ansy**: 指定のlocal接続でも新規IPv4 SSH・marker読取が機能することを事前確認。apply → R5 → 再起動 → verifyに加え、Docker network/container再作成後のbridge/vethにIPv6が無いことを確認する。
4. **本番**: quoryからYoshinobuが monnie → authy → quory を1台ずつ。各ホストの実際のnetplan構成・ssのv6only表記・HTTP応答・port/service名、monnieのsyslog経路とLoki labelを確認する。未対応netplanはpreflightで止まるので、そこで変更せず実装の再検討へ戻す。
5. **authy**: 自動check成功だけで次へ進まない。Wi-Fi端末を再接続し、実際の適用完了後の新しい認証成功ログをCoordinatorが確認して案件記録へ残す。
6. **quory**: 実出力でNode IDと両接続の対応、両membership、同一Ring IDのparser成立を確認する。再起動直前はYoshinobuが同じ条件を再確認し、不明なら再起動しない。物理コンソール/GRUB復旧を用意する。
7. 本番のapply後・再起動後はconsoleとquory上JSONを照合し、Coordinatorが既存dispatchのreport-list/report-showで実際に読めることを確認する。問題が出れば同ホストを復旧/rollbackして止め、次ホストへ進まない。時限復旧の確認前には再起動しない。

残る未検証範囲は上記実機AC、実際のSSH/sudo/known_hosts、PID1のtimer/service、起動時sysctl/cloud-init、Docker再生成、本番固有サービスと人による認証確認である。ローカル試験の成功を実機の承認・受入と扱わない。
