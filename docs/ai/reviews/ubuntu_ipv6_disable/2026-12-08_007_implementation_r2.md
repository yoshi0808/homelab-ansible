# Ubuntu IPv6禁止 — 差分レビュー対応 r2

Implementer、2026-12-08。入力は `_006_diff_review.md` 全文と今回のCoordinator判断。blocking 3件とsuggestion 9件をすべて対応した。レビューの採否・実機受入は未判定。`_005_implementation.md` は変更していない。

## Findingごとの対応

| # | 対応 | 実装・確認 |
|---|---|---|
| 1 rollback時のinterface集合 | **修正** | `state.py` の `restore_comparison()` / `compare()` をrestoreとAnsible側の両方から使う。all/default/loは必須。現存する元interfaceは退避値、追加interfaceは退避したdefaultを明示的に書いて比較する。消滅したvethなどは失敗条件にせず、`disappeared` / `added` / `mismatches` としてreportへ残す。適用→元veth消滅・新veth追加→rollback→取消完了を実際のタスクで通した。既存interfaceの値不一致・lo欠落は失敗する単体試験も追加。 |
| 2 単発復旧・pendingによる閉塞 | **修正** | timerに関連付ける復旧serviceと再開serviceへ `Restart=on-failure`, `RestartSec=15s`, `StartLimitIntervalSec=0` を設定。復旧失敗時はpendingを保持し再試行する。`resume` は既存pendingから独立したretry serviceを作成/開始でき、旧transient timer消失後も使える。playbookのrollbackはR3c・新規IPv4 SSH確認後にpendingを復旧してから通常rollbackを続ける。復旧初回失敗→成功、timer喪失→pending復旧→rollbackをローカルで通した。 |
| 3 中心経路未実行 | **修正** | `test_engine.py` と `test_transaction.py` を追加。production engineを/tmp内のnetplan/proc/stateへ向け、systemd-run/systemctl/netplan/ip/ss/qnetdの外部効果だけをstub化。正常apply/rollback、apply失敗、verify失敗、cancel失敗、retry、pending再開、arm到達不能をAnsible経路で完走。`state.main()` のarm/apply/recover/resume/cancelを実際のflock込みで実行。後述の境界・限界を参照。 |
| 4 rollbackのqnetd gate | **Coordinator判断に従い修正** | rollbackのpreflightではqnetd健全性を要求せず、verifyでも健康判定はreportのみ。qnetdコマンド不在・timeout・名前解決失敗を観測結果として保持し、rollbackを収集段階で妨げない。qnetd不健全なfixtureでrollback成功、JSONに `qnetd.ok=false` が残ることを確認。apply/通常verifyのgateは維持。 |
| 5 snapshot書込前検証 | **修正** | `validate_backup()` をsnapshotの書込前とloadの共通入口にした。interface名、実効値、必須キー、保存先、base64、metadataを検証する。拒否するinterface名を注入し、immutableなoriginalが作られず、入力修正後の再snapshotが成立することを確認。 |
| 6 pending/timer順序 | **修正** | flock中にtimerを作成しactiveを確認してからpendingをatomicに確定する。途中で復旧serviceが起動しても同じflockを待つ。予約失敗時はtimerを止め、pendingを残さず、ネットワーク設定も変更しない。timer予約/active確認時点でpendingがまだ無いことと、予約失敗後の無変更を試験。 |
| 7 適用完了時刻 | **修正** | `latest_completed()` は対応するrecovered markerがあるtokenを除外する。復旧済みtokenしか無い場合はNone、新しい未復旧tokenがある場合はその完了時刻を返すことを確認。 |
| 8 armedの根拠 | **修正** | armの戻り値をregisterし、到達不能でないこと・rc=0・armed=true・token一致をassertしてからarmedを立てる。初期値false、reportにacknowledged/unreachableを記録する。arm応答がUNREACHABLEのstubを注入し、armed=false、apply未起動、即時復旧要求なし、非ゼロ終了を確認。実際に予約済みだが応答だけ失われた場合も新規applyを依頼せず、既存timerへ任せる。 |
| 9 IPv6-onlyでもports成功 | **修正** | required portsはIPv4 socketとIPv4提供の根拠があるIPv6 socketだけで満たす。適用後も全IPv6待受の `ipv4_provided` を要求する。RADIUS相当のUDP 1812にv6only=1だけを注入するとports/ipv4_servicesが失敗し、v6only=0または同一ownerのIPv4待受では成功する試験を追加。実認証は従来どおりWi-Fi新規接続と成功ログが必要。 |
| 10 サービス名等の事前確認 | **対応** | READMEと下の実機引継ぎへ、applyより前にverifyを「適用前」で実行し、service/port/HTTP経路・failed unitを確認する手順を追加。IPv6項目による想定内の非ゼロと、service項目の不成立を区別する。 |
| 11 cloud-init抑止の影響 | **対応** | READMEへ、適用中はProxmoxのcloud-init設定からのIP/経路/DNS変更がVMへ反映されなくなること、その管理へ戻す場合はrollbackすることを明記。 |
| 12 pendingの手作業復旧 | **対応** | READMEへ、IPv4到達時のrollback、guest-exec/物理コンソールからのrootによるresume、PID1不在時のbackupからのファイル/実効値の復元コマンドを記載。pending/backupを削除してgateを外す手順は採用しない。通常起動後にresumeで復旧全体を完了する。 |

直さないfindingはない。新しいCLI `resume` は復旧をPID1へ再登録するためのもので、check-modeを迂回する変数は追加していない。verify / --checkはpendingがあっても復旧を起動しない。

## 変更範囲

今回変更したのは以下のみ。

- `roles/ubuntu_ipv6_disable/files/state.py`: 共通比較/backup検証、retry/resume、timer/pending順序、時刻、qnetd収集失敗の保持。
- `files/controller.py`: 即時復旧を既存timerの直接startからengineのresumeへ変更。
- `filter_plugins/ipv6_guard.py`: portsとIPv4提供の適用後gate。
- `tasks/main.yml`, `preflight.yml`, `transaction.yml`, `verify.yml`: pending再開、armed確認、rollback判定、report。
- 新規 `tasks/pending_recovery.yml`: 復旧再開→新規IPv4 SSH/marker→再観測→source再取得。R3c確認後、rollbackの非check経路だけから呼ぶ。
- `tests/test_guard.py`: 新しいarm結果に追従、IPv4 ports試験追加。
- 新規 `tests/test_engine.py`, `tests/test_transaction.py`: engineとtransaction/rescue経路の実行試験。
- roleの `README.md` と本記録。

既存のplaybook、role defaults、`playbooks/README.md`、既存 `_001`〜`_006`、その他ファイルは今回変更していない。Gitのstage/commit/push等の更新操作は実施していない。

## ローカルで通した経路と検証の限界

実行: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v`。**36件成功**（最終実行結果）。

engine試験では、state/netplan/sysctlの保存先とproc相当ファイルを/tmp配下にし、外部コマンド結果だけをmockする。設定を消して統合YAMLを書き、apply/restoreが同じファイルを読み、実効値を戻し、marker/pendingを更新する処理自体はproduction関数を使う。CLIの `main()` をstdin/argv込みで呼び、実際の/tmp lockファイルへのflockを通している。既存の隔離netplan試験だけは実際の `netplan get --root-dir <tmp>` を使い、ホスト設定を読まない。

Ansible transaction試験では、使い捨てのroleコピーについて保存先を/tmp、owner/groupを実行ユーザー、DNS/OS観測をfixtureへ差し替える。inventoryは `decoy_tx`、local接続、become=false。外部コマンドは/tmpのPATHに置いたstubのみを使う。適用/復旧engineは固定応答へ置換せず、productionの処理を実際に別Python processで動かす。systemd-run stubは起動引数・再試行propertyを記録し、非timer serviceを子processで起動する。flockによってresume側と子のrecover側が直列化される経路も通る。controller fixtureは実際に作られたmarkerを待ち、無条件に成功を返さない。

Ansibleで実走したケースは次のとおり。

1. apply成功→cancel→veth旧名消滅/新名追加→qnetd不健全でrollback成功→cancel。rescueによるrollback取消が起きないこと、復元値と比較結果、pending消滅、JSONを確認。
2. apply失敗、verify失敗、cancel失敗のそれぞれで、`main.yml` rescue→resume→recover成功→失敗report保存→最終非ゼロ。元ファイル/実効値と復旧markerを確認。
3. 復旧の初回netplan失敗→同じretry設定による次回実行→復旧成功。serviceのattempt数が2以上であることも確認。
4. timer喪失相当のpendingを用意→rollbackがpending復旧を再開→再観測→通常rollback成功。PID1未稼働/停電そのものは模擬していない。
5. arm taskのモジュール応答だけをUNREACHABLEにする一時action stubを注入→ack検査失敗→armed=falseでreport保存→非ゼロ。実際のSSH断や「timer予約済み・応答喪失」の発生自体は模擬していない。

これはタスクの引数、分岐、値の型、engineの変更順序、rollback比較、rescue/JSON経路の確認であり、実際のPID1、SSH、sudo、NIC、Docker、netplan backendの成立証明ではない。systemdのRestartSec=15秒とstart limitは引数を検査し、stubでは短い待ち時間で再試行を模擬する。実機側のproperty解釈・期限・接続復帰はsandboxでの受入が必要。

追加チェック:

- `PYTHONDONTWRITEBYTECODE=1 ansible-lint --offline roles/ubuntu_ipv6_disable/tasks/*.yml playbooks/ubuntu_ipv6_disable.yml`: 0 failure / 0 warning、7ファイル。依存pathspecのDeprecationWarningは別。
- `PYTHONDONTWRITEBYTECODE=1 ansible-playbook playbooks/ubuntu_ipv6_disable.yml --syntax-check -i /dev/null`: 成功。
- `bash scripts/check-tester-gate.sh`: 成功、64 playbooks。
- 新規・変更YAML/Pythonのparse、対象ファイルの行末空白、`_005`/`_006`のSHA-256不変を最終確認。

`_005`のSHA-256は着手時・終了時とも `8ea4dfcea0f310df4e544727b06dbe1768a82bc6466b6c9e401b567ecb813d4e`。今回、実ホストへのAnsible/SSH/systemctl/sysctl/netplan apply、通知、実機再起動は一切実行していない。特権実行は試験設計から不要とし、sudoも使っていない。

## Coordinator / Testerへの実機引継ぎ

1. **applyより前に**、sandbox/ansyと本番各ホストで `ubuntu_ipv6_disable_mode=verify` と `ubuntu_ipv6_disable_phase=適用前` を指定する。IPv6アドレス/sysctlの不一致だけによる全体非ゼロは想定内だが、reportのservices / ports / IPv4提供 / failed_units、controllerのSSH/HTTP/syslog、monnieのMonitoring healthcheckは通ることを確認する。誤ったservice名やURL、既存failed unitはこの段階で解消する。これは設定を変えない診断であり、適用可否の最終判断と分ける。
2. **sandbox**で、実際のRestart/RestartSec/StartLimitIntervalSec property、timer期限と取消、新規IPv4 SSH、途中失敗からの復旧を確認する。最初のnetplan applyを一時的に失敗させた後の再試行、timer消失/pending保持からのresume/rollbackも確認する。永久エラーはjournalへ残り再試行し続けるため、原因を解消して同ホストを復旧させ、次ホストへ進まない。
3. **ansy**でDockerのbridge/veth再生成、再起動後の名前消滅/追加を含むrollbackを検証する。消滅・追加名のreportと、現存interfaceの元値、新規interfaceの元default、netplan復元、新規IPv4 SSH、pending消滅を照合する。
4. **quory**のrollbackはqnetd不健全でも実行可能になった。applyと再起動前のR9は従来どおり必須。qnetd不調はreportへ残し、rollbackを次ホストへ進む理由にしない。物理コンソール・GRUB復旧はREADMEのpending復旧手順を手元で使える状態にする。
5. **cloud-init抑止の影響**（Proxmoxからのネットワーク更新が反映されない）を運用上認識し、将来その管理へ戻す場合はrollbackする。authyのWi-Fi新規認証・適用後の成功ログ確認、各ホストの再起動後verify、dispatchでのJSON読取は従来どおり未検証であり、必要な実機受入を省略しない。
