# Implement: Semaphore週次入口の2段目

2026-12-27 / Implementer(Codex)。入力は008、009、001〜007の記録と今回の依頼。8aを2〜6節より優先し、9節の決定と、011の差分レビューに対するCoordinatorの判断・Yoshinobuのダミー秘密値の指示と、ansy実機のproject.alert省略についての今回の修正依頼を反映した。

入口・停止条件・試験を実装し、Coordinatorの追加決定に従って失敗・中止世代の成否記録と掃除も実装した。所有権を実際にrootで確かめる試験と、sudoを要するAnsible fixtureはCoordinator実行待ち。偽HTTPサーバーの試験はsandboxと承認機構に拒否された。したがって実機適用可能とする報告ではない。

## 実装と設計判断

入口は `semaphore_upgrade_weekly` という1つのroleに集約し、探索・ansy・quory・通知をtask fileで分けた。新規playbookは `--check` で入力検証と段取り表示だけを行い、API、台帳、ファイル配置、パッケージ、通知を実行しない。探索自体もダウンロードを含むので通常実行だけとした。探索playのconnection: localは外し、controllerのlocal接続はinventoryに従う。ansyへの委譲はansy側の接続設定で解決する。入口ではSEMAPHORE_TASK_IDが非空であることを要求する。通常実行はcontrollerのhostnameがquoryであることを確かめてから進む。対象がinventoryに無い場合はlocalhostの入口assertで止める。

### 8aとの対応

| 項目 | 実装・停止条件 | 手元の確認 |
|---|---|---|
| 1 再開 | 候補の比較元はquory。ansyの同版はhost/version/binary SHA256/transactionが一致する台帳と稼働binaryを要求し、新規結果待ちを省く。新版を当てた回は結果JSONにも4値を要求する。古い結果、失敗、中止、不一致はquoryを許可しない | `test_weekly.py` の候補・再開・結果照合、`test_weekly_transaction.py` の結果生成 |
| 2 起動元 | diagnoseとcaptureで手動・weeklyを認める。service cgroup内では候補1行が必須。SEMAPHORE_TASK_IDが空なら旧来どおり進み、非空ならID一致も要求する。CLIは候補0件だけ。weekly入口には非空assertを追加 | 実Ansible式で空・一致・不一致・複数・CLIを確認。手動upgradeとrollbackは同じcaptureを通る。weekly入口の空拒否/非空許可も試験 |
| 3 確認ジョブ | quoryの旧版確認は起動元の終了待ち後、stop境界より前。失敗・判定不能ならbinaryだけ戻してaborted、除外しない。新版ではerror/stoppedの終端を観測した場合だけ、新しいjob/nonceで1回再試行。同じjob IDの再利用を拒否。起動応答不明、未知状態、取得失敗、timeout、nonce欠落では次を起動せず復元へ進む | `RetryTests`、`test_weekly_transaction.py`、既存smokeのtransport単体試験。旧版失敗時にstop・除外が無いこと、新版失敗時の除外→復元の順を確認 |
| 4 台帳 | DB外のroot専用state.jsonとblocked印。復元前にblockedを先にfsyncし、台帳を更新する。全文失敗でも復元を続行し、結果はfailed、exclusion_errorを残す。blockedすら書けない場合も復元を続けてその旨を結果へ残す。既存blockedも勝手に解消せず残し、次回探索で必ず停止。除外対象は復元直前の実測版 | /tmpの印作成・読取/更新失敗、印作成不能、手動/自動の記録失敗後の復元続行を確認。root所有権の実確認は実行待ち |
| 5 世代記録・掃除 | weeklyの版上げは最終状態をsuccess / failed / abortedに分けて `outcome.json` に記録。成功時の掃除は削除前に全対象記録を検証し、successの新しい2世代より古いsuccessと、その古い方よりさらに古いfailed/abortedだけを削除する。対応するwork directoryも消す。今回のbackup_dir(このtransactionの復元先)・記録なし・symlinkを保護。不正記録が1件でもあれば削除前に中止。successが2世代未満なら保留 | `StateTests` の混在・successちょうど2世代/2未満・保護対象・不正記録・symlinkの/tmp試験と、transactionの成功/復元成功/復元失敗/BoundaryTimeout/片付け失敗/記録失敗の試験 |
| 6 tokenと通知 | 毎回専用非adminユーザーのproject task_runnerへCLIでTTL=1hのtokenを発行。値はPython内だけで扱い、root専用ファイルへ置く。/userとproject一覧で持ち主・余分なprojectへの権限が無いことを確認。ansyは切り離し未受理または今回の終端結果を確認したときだけ入口のalwaysで失効・削除。待ちを超えても終端不明ならtokenを保持してTTLに任せ、失敗を通知する。待ちはjob待ち+smoke×2+health×2+失効API+300秒より長くする。quoryはsystemd-run成功時点でdetachedへ責任を渡し、そのfinallyで失効・削除。起動前失敗は入口が片付ける。失効できなくてもファイルをfinallyで削除し失敗にする。ansyへのwebhook配置をrole内部で強制抑止。quoryの最終通知はdetached | fake APIでTTL引数、持ち主、再利用、削除失敗時のファイル除去、出力への合成token非露出。quory引渡しのsudo fixtureは受理成功・受理照会失敗・起動失敗の3通りを用意し未実行 |
| 7 更新なしと判定不能 | GitHub releasesをLinkの最後まで取得。同一origin/path以外のnext、不正header、ループ、100件の満杯ページでnext欠落、途中失敗・不正応答を拒否。両hostのmajor不一致を拒否。同majorでquoryより新しい最大版を選び、asset欠落・重複、digest欠落・不正、download/hash不一致を拒否。検証済みdebを展開してbinary SHA256を計算。全部取得でき候補0のときだけno_update。上位majorは通知だけ | 偽GitHub transport、偽download/extractでページ末尾、途中失敗、形、候補、major、asset、digest不一致、再開を確認。実GitHubへの通信なし |
| 8 試験資源 | ansyの鍵なしHTTPS repository、専用ユーザー、project membership、smoke templateを無ければ作り、作成後に再取得して検証。同名重複、URL・branch・key、template marker/playbook/survey/arguments/dependency、user identity/admin/role違いで止める。quoryはcatalogの確認templateを一意に解決し、登録済みSSH keyを指すinventoryを要求。確認playbookのリモート対象はansyだけで、pingによる接続とnonce出力を行う | `ResourceTests` のfake APIで作成、無変更再利用、各不一致・重複を確認。確認playbookは構文・lint検査。実登録鍵の接続は未確認 |
| 9 ansy通知 | 入口とdetachedの停止境界前にslack_alert=false/project alert=0を検査。APIのproject.alertはomitemptyのため省略をfalse扱いとし、存在する場合はbool falseまたはint 0だけを許可する。ローカルconfigとSQLiteの検査は変更しない。復元後はサービスを起動・検証してから通知設定不一致を失敗報告する | 実際と同じキー形のfake project応答で省略/false/0を許可、true・null・文字列・floatなどを拒否。停止前拒否と復元後の起動も既存試験で確認 |
| 10 push影響 | catalogに入口UN-SAFEと確認SAFEを追加し、scheduleは変更していない。手動upgradeの版下げ拒否はdiagnoseに置く。rollback分岐はそのdiagnoseを通らない | catalog差分、tester-gate lint、実Ansible式で古い/同じ/新しいtargetの判定とrollback分岐を確認 |

同じ版の更新は従来のno-install/no-restartのまま。smoke/weekly無指定の通常経路には、weeklyの確認job、合格記録、掃除、token操作を足していない。除外台帳への記録は計画3節・8a-4に従い、手動upgradeの自動復元と手動rollbackにも適用する。復元前の記録が失敗しても復元は続行し、記録できなかった事実と失敗を報告する。blocked印も書けなかった場合は次回探索をその印で止める保証がないため、その旨をexclusion_errorへ残す。

9節の `allow_excluded_version=X.Y.Z` は、指定版だけを今回の有効な除外集合から外す。台帳の除外そのものは消さない。除外時点で旧合格記録は削除される。明示overrideで再試験に通ったあとの合格記録は、同じoverrideを明示した回だけ再開に使える。別の版や、合格記録が無い・壊れた状態を許可するものではない。

既存path・project/inventory/repository名・admin token pathは既存roleのdefaultsを参照し、並行した一覧を持たせない。ansyの試験repositoryのHTTPS URLは、project内の一意な既存homelab repositoryを正本としてcredentialなしHTTPSへ変換し、GitHub上のhomelab-ansibleというrepo pathであることも要求する。URLのownerやIDを推測で固定しない。

今回のprovision停止は、Coordinatorがansy実機で確認した `GET /api/project/3` の応答にalertが無いことが原因(今回の依頼を根拠とし、Implementerは実APIを呼んでいない)。v2.20.23のdb/Project.goの `Alert bool` は `json:"alert,omitempty"` であり、省略をfalseと解釈する。`notification_check` に根拠コメントを1行置き、存在する値は型も検査してfalse/0だけに限定した。fake APIの既定project応答もcreated/id/name/typeの4キーにし、provisionの作成・再利用と結果検証まで通した。

project以外でAPI boolを必須としている専用userとtoken ownerのadminも確認した。[v2.20.23のUser.go](https://raw.githubusercontent.com/semaphoreui/semaphore/v2.20.23/db/User.go)では `json:"admin"` にomitemptyが無く、UserWithProjectRolesもUserを埋め込む。両方のadmin省略は引き続き拒否し、その試験を追加した。他に同様の省略対応を加えたbool項目は無い。slack_alertはローカル設定、project.alertの復元検査はSQLiteの値であり、GitHubのdraft/prereleaseもSemaphoreのomitemptyとは別なので従来の厳格な検査を維持した。今回変更したのはweekly helper、test_weekly.py、本記録の3ファイルだけ。

## 世代記録と掃除の確定内容

Coordinatorの追加決定(今回の依頼)により8a-5を読み替え、判断待ちは解消した。011への今回の対応では、以下の変更一覧の範囲で接続・起動元・復元・待ち・ダミー秘密値を修正した。

weekly upgradeのdetachedは、token片付け後の最終statusを `outcome.json` に書く。自動復元できた失敗と復元できなかった失敗はともにfailed、BoundaryTimeoutなど安全に引き返した回はabortedとする。手動upgradeとrollbackには書かない。合格台帳は従来どおり検証成功時に書き、成否記録とは分ける。

掃除は最終statusがsuccessの回だけ行う。先にすべての対象成否記録のstatusとhost/version/hash/transactionを検証し、その後に削除する。記録を持つsuccessが2つ以上ある場合に、新しい2つのうち古い方を境界とし、それより古いsuccess/failed/abortedを削除する。successが2つ未満なら削除しない。outcomeなし(既存・手動の世代を含む)、今回の世代(このtransactionの復元先でもあるbackup_dir)、世代またはoutcomeのsymlinkは保護する。work directoryのsymlinkも追わない。不正JSON・形・statusなどが1つでもあれば、他の削除可能な世代も含め削除前に停止する。

成否記録や掃除に失敗した場合は、結果をfailedとして固定理由を報告し、書ける場合は成否記録もfailedへ更新する。この段階では追加のサービス停止・復元を行わない。成否記録への保存に失敗しても、通知・結果JSONの保存は引き続き試みる。除外対象と復元前の書込み順序は維持した。011へのCoordinator判断により、記録失敗時も復元を続けるよう改めた。abortedを除外する処理は足していない。

011への対応では、使われていなかったrollback_referenceキーとその試験を除去した。weekly upgradeの復元先はbackup_dirそのもので、これを引き続き保護する。他のnitは対応していない。

`test_smoke.py` / `test_smoke_unit.py` のFIXTURE_TOKEN、`test_metadata.py` のsynthetic_token、2段目のSYNTHETICと不正token入力の非空値は、secrets.token_hexによる実行時生成へ変更した。非露出のassertは残し、GitGuardian設定・除外は追加していない。

## 手元の試験

実ホストへのAnsible実行、本物のSemaphore/GitHub APIへの通信、sudo実行、Gitコマンド、通知送信は行っていない。初回編集前の対象を `/tmp/semaphore-stage2-before-x5jho9hz`、世代掃除対応前を `/tmp/semaphore-outcome-before-of93mf5o`、011対応前を `/tmp/stage2-review-before-8xmfisjn`、今回の3ファイルを `/tmp/stage2-omitempty-before-u1yjsk74` にコピーし、Pythonのbytes比較とdifflibで今回の編集範囲を確認した。Git status/diffは依頼の禁止を優先して使っていない。

| コマンド | 結果 |
|---|---|
| `PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_detach_boundary test_sqlite_restore test_smoke_unit test_metadata test_smoke.QueryTests test_weekly test_weekly_ansible test_weekly_transaction` | 今回の再実行はrc=0、87件中86件合格、root所有権試験1件skip。fake transport、実SQLite、localhostの実Ansible式を含む。ログ `/tmp/stage2-omitempty-regression.log` |
| `PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_weekly` | rc=0、28件中27件合格、既存のroot所有権試験1件skip。省略されたalertを含むfake API、存在するalertの型/値の拒否、admin省略拒否を確認。ログ `/tmp/stage2-omitempty-tests.log` |
| `ansible-lint --offline roles/semaphore_upgrade roles/semaphore_upgrade_weekly playbooks/semaphore_upgrade_weekly.yml playbooks/semaphore_upgrade_quory_check.yml` | rc=0、40ファイル、0 failure/0 warning、production。pathspecのDeprecationWarningのみ |
| `ansible-playbook -i localhost, --syntax-check playbooks/semaphore_upgrade_weekly.yml playbooks/semaphore_upgrade_quory_check.yml playbooks/semaphore_upgrade.yml roles/semaphore_upgrade/files/test_capture_origin.yml roles/semaphore_upgrade/files/test_weekly_handoff.yml` | rc=0。localhost inventoryにansy/quory/semaphore_serversが無い警告は想定どおり。task実行なし |
| `bash scripts/check-tester-gate.sh` | rc=0、66 playbooks OK |
| `ansible-playbook -i localhost, --check playbooks/semaphore_upgrade_weekly.yml` | rc=2。localhostの入口assertが対象不在で停止。changed=0、実ホストへの接続なし |
| `ansible-playbook -i localhost, playbooks/semaphore_upgrade_quory_check.yml` | rc=2。同様にansy不在で停止。changed=0、実ホストへの接続なし |

011で追加した接続試験は、本物のAnsible InventoryManager/VariableManager/PlayContextで仮のcontroller(local)とpeer(ansible_connection指定なし)を解決し、local/sshとpeerの宛先を確認する。socketや実ホストへ接続しない。空のIDによるweekly入口停止、待ち時間の上限式、終端不明時にcleanupしない条件もlocalhostの実Ansible式で確認した。

今回追加した試験はsudo不要で、/tmp内の実ファイルとmockのサービス/APIを使った。既存のsudo fixtureと偽HTTPサーバー試験は引き続き未実行(下記参照)。

開発途中のlint違反(変数prefix、key order、blank line、長いfixture行)は修正し、上記で再確認した。

### ブロックされた試験

`python3 -B -m unittest discover -s roles/semaphore_upgrade/files -p 'test_*.py'` は、その時点の77件のうち12件が既存 `test_smoke.py` の偽HTTPサーバーを作るsocketで `PermissionError: [Errno 1] Operation not permitted`。残り64件は合格、root 1件skip、全体rc=1だった。

`python3 -B -m unittest discover -s roles/semaphore_upgrade/files -p 'test_smoke.py'` のsandbox外での再実行を要求したが、承認機構が `Rejected("approval request failed")` で拒否した。追加の理由は返されていない。別の手段でsocket制限を越えていない。新規のfake transport試験と既存の非socket試験は、通信自体の検証を代替したという扱いにはしていない。全体ログは `/tmp/semaphore-stage2-tests.log`。

## Coordinatorが流す試験

以下はいずれも **本番へ適用するコマンドではない**。rootを要するものはfixtureの/tmpの所有権操作だけで、API・systemd・package操作はfake/mockとした。Implementerは実行していない。

```bash
# 実root所有権を含む台帳の破損・未完了write・mode・欠落の拒否。
sudo -n python3 -B -m unittest discover -s roles/semaphore_upgrade/files -p 'test_weekly.py'

# 実capture includeを通す。fixtureのsystemctl/cat/query/sqlite3はすべて偽物。
SEMAPHORE_TASK_ID=986 ansible-playbook -i localhost, roles/semaphore_upgrade/files/test_capture_origin.yml
SEMAPHORE_TASK_ID=986 ansible-playbook -i localhost, roles/semaphore_upgrade/files/test_capture_origin.yml -e semaphore_upgrade_fixture_weekly=true

# 実prepare_detachedを通す。偽systemd-run/systemctlだけをPATHから起動。
ansible-playbook -i localhost, roles/semaphore_upgrade/files/test_weekly_handoff.yml

# socket制限の無い環境で、ループバックの偽HTTP APIだけを使う既存試験。
python3 -B -m unittest discover -s roles/semaphore_upgrade/files -p 'test_smoke.py'
```

期待値: PythonはすべてOK(root試験はskipなし)、Ansibleはfailed=0。handoff fixtureは意図した2件の失敗をrescueし、起動成功後の照会失敗ならhandoff=true、起動失敗ならfalseを要求する。実systemd unitやSemaphoreには接触せず、fixture自身の/tmpを最後に削除する。capture fixtureの既存/tmpは固定名なので、今回のために他者のfixtureを消さない。

## 確かめていないこと・適用前の前提

- 実APIでの専用task_runnerユーザー作成・membership・token発行/失効。CLIの `users token create --help` で `--login`、`--name`、`--ttl` はローカル確認したが、発行自体はfake。CLIのstdoutから一意なtoken候補を得られない場合は停止する。発行済みで応答を解釈できなかった場合や失効APIに届かない場合は、即時失効を保証できずTTLが最後の制限となる。
- ansyにadmin token用root専用ファイルがあるか、API上の実際の既存資源の形、現時点の通知設定・schedule状態。無ければ推測・補修せず止まる。
- 各実Semaphore版からSEMAPHORE_TASK_IDが供給されること。手動upgrade/rollbackは空なら候補1行で進む。weeklyは入口で非空を要求する。
- quory→ansyの登録鍵での実接続、packageの実install/stop/start、DBの実復元、tokenのDB復元後の失効、detached unitの実挙動、実Slack通知。
- 終端不明で保持したansy token fileは、実行中に削除せずTTLへ任せる。期限後の残存ファイル回収は今回実機では確認していない。各期限の和を超えて待つ設計だが、systemctl/SQLite/外部コマンド自体に有限の総実行時間を保証するものではない。
- 新規weekly playbookを本実行で全段通す試験。手元では実Ansible式、個別transaction、resource lifecycleを分けて検証した。sudo fixtureは上記のとおり実行待ち。
- 古いcommitのrelaunchは新コードを使わない。push後は既存の毎朝04:00 reconcileが新しい2templateを自動作成し得る。scheduleは追加していないためこの変更だけで週次入口が自動起動することはない。新コードを使う手動upgradeには版下げ拒否が効き、rollback=trueはその拒否を通らない。これらはコードと指定記録の照合で、quoryの現在の実行状態を観測したものではない。

## 変更したファイル

| ファイル | 区分 |
|---|---|
| `docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_010_implement_stage2.md` | 新規 |
| `playbooks/README.md` | 変更 |
| `playbooks/semaphore_upgrade.yml` | 変更 |
| `playbooks/semaphore_upgrade_quory_check.yml` | 新規 |
| `playbooks/semaphore_upgrade_weekly.yml` | 新規 |
| `roles/semaphore_templates/defaults/main.yml` | 変更 |
| `roles/semaphore_upgrade/defaults/main.yml` | 変更 |
| `roles/semaphore_upgrade/files/semaphore-upgrade-detached.py` | 変更 |
| `roles/semaphore_upgrade/files/test_capture_origin.yml` | 変更 |
| `roles/semaphore_upgrade/files/test_weekly.py` | 新規 |
| `roles/semaphore_upgrade/files/test_weekly_ansible.py` | 新規 |
| `roles/semaphore_upgrade/files/test_weekly_handoff.yml` | 新規 |
| `roles/semaphore_upgrade/files/test_weekly_transaction.py` | 新規 |
| `roles/semaphore_upgrade/tasks/capture_origin.yml` | 変更 |
| `roles/semaphore_upgrade/tasks/main.yml` | 変更 |
| `roles/semaphore_upgrade/tasks/prepare_detached.yml` | 変更 |
| `roles/semaphore_upgrade/tasks/rollback.yml` | 変更 |
| `roles/semaphore_upgrade/tasks/upgrade.yml` | 変更 |
| `roles/semaphore_upgrade/tasks/upgrade_diagnose.yml` | 変更 |
| `roles/semaphore_upgrade_weekly/defaults/main.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/files/semaphore-upgrade-weekly.py` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/ansy.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/cleanup.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/collect.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/deploy.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/deploy_pair.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/discover.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/main.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/notify.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/quory.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/stage.yml` | 新規 |
| `roles/semaphore_upgrade/files/test_smoke.py` | 変更 |
| `roles/semaphore_upgrade/files/test_smoke_unit.py` | 変更 |
| `roles/semaphore_upgrade/files/test_metadata.py` | 変更 |
