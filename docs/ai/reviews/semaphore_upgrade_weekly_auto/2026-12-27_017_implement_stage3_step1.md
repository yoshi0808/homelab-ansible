# Implement: 3段目の1歩目 1a・1b

2026-12-27 / Implementer(Codex)。入力: 015_plan_stage3_step1の1a・1b、014_fix_review_stage2、019_diff_review_stage3_step1と今回の試験補強依頼。2段目の確定版は依頼の6fb6becを前提とし、現物のコードを読み直した。Gitコマンドは使っていない。

1a・1bを実装し、019のSuggestion 1〜4を反映した。今回の追加変更は試験と017の更新、prepare_only.ymlのタスク名の文法修正だけで、処理の挙動は変えていない。1c・1d、ADR、Policy、Role、Context、status、inventory、scheduleは変更していない。実機・本物のAPI・Slack・sudo実行・commit/pushは行っていない。必須のansible-implementation-styleに従った。初回編集前の対象を `/tmp/stage3-step1-before-vlrlsj4d`、今回の3ファイルを `/tmp/stage3-test-review-before-0697x5kt` に保存し、bytes比較・difflibで差分を確認した。

## 1a: quory_prepare_only

- 最初のlocalhost assertで `quory_prepare_only=true` と `proceed_to_quory=true` の同時指定を拒否する。roleでも真偽値と排他を検査する。従来のSEMAPHORE_TASK_ID非空、対象存在、quory上実行の条件も維持した。
- 通常実行のprepare-onlyはquoryにhelperを配置し、共通のprovision入力を書いてPythonの `prepare-only` を呼ぶ。通常のstageも同じ `provision_inputs.yml` を使う。入力にはtokenのパスだけを含め、値は含めない。
- Pythonは既存のprovisionで専用非admin user、project task_runner membership、TTL 1hのtokenを用意する。確認templateはplaybook/marker/dependency/survey/argumentsに加え、`SAFE: Semaphore upgrade quory check` の名前も照合する。
- 既存のrun_smokeを1回だけ使い、新しいnonceでjobを1つ起動する。successとnonce出力が必要で、確認失敗・nonce欠落・取得失敗は再試行せず失敗にする。
- Pythonのfinallyでcleanupを呼び、失敗経路でも失効を試みてtoken fileを削除する。DELETEが失敗しても既存cleanupのfinallyでファイルを除去し、jobは失敗する。既存token fileがあれば処理開始前に止め、別の実行のtokenを引き取らない。この前提を実helper関数で検証し、既存token fileの内容・inode・mtime・modeを保持し、provision・API・smoke・cleanupが一切呼ばれないことを確認した。専用userとmembershipは消さない。
- 成功時はJSONとAnsible debugで1行の要約、失敗時は固定文のJSON要約と非ゼロrcを出す。生のAPI/CLI例外やtokenは出さない。prepare-onlyから通知taskやdetached mainは呼ばない。
- 探索を分岐で外し、後続ansyとquory upgradeのincludeも外す。台帳、package、サービス操作には入らない。check modeでは入力検査と段取り表示のみでhelperを配置・実行しない。019対応では通常実行の分岐もAnsibleを通して検証した(下記)。
- catalogは既存weekly templateのsurveyにquory_prepare_onlyを追加しただけで、classはUN-SAFEのまま。templateやscheduleを増やしていない。

## 1b: 014の残件

| 項目 | 対応・確認 |
|---|---|
| 通知文 | 手動rollbackの復元検証に通った結果にversionがあり、除外記録だけ失敗した場合も「復元は成功し、旧版Xで動いている」を明記。自動復元の通知を含めexclusion_errorを独立した「除外記録エラー」行へ出す。元の失敗理由も残す。復元・台帳の動作は変えていない |
| 実inventoryの接続 | InventoryManager/VariableManagerでinventories/homelabを読み、ansyのansible_connection未定義をassertする。既存の仮inventoryでのssh/local解決試験も維持。実ホストへの接続はしない |
| 空ID・結果待ち | Semaphore内で空IDかつ候補複数/0件の拒否を実Ansible式の行列に追加。実slurpタスクのretries式とuntilを使い、ファイル不在から再試行→今回のtransactionに一致→result_received=true→cleanup許可、最後まで不在→rescue→失効抑止、をlocalhostで通した。待ち上限の式は従来のまま、試験で短い値を与える |
| project id | notification_checkは問い合わせたproject idを保存し、応答のidが正のintかつ一致することを要求。空dict、欠落、別id、bool、文字列、floatは拒否。alertのomitempty解釈は一致するproject応答だけに適用する |

## 試験

手元の新規試験はsudo不要。APIはfake transport、CLI発行はmock、token役は実行時に生成する乱数、ファイルは/tmpだけを使った。実API・実ホスト・実サービスへは接触していない。

019のSuggestion 1では、本番playbookの順序・role呼出し・whenとmain.ymlの2つの分岐タスクを読み込み、実Ansibleの通常実行でquory_prepare_only=trueを渡す。mainのpreflightは既存試験に任せ、このfixtureでは分岐だけを対象とする。hostsはfixture_controller/fixture_peer(local)、becomeはfalseへ置換し、prepare本体は到達印、discover/ansy/quory本体は到達したら失敗するスタブにする。正常ケースではprepareだけに到達する。次にdiscover・ansy・quoryの条件をコピー上で1つずつ外し、それぞれ該当スタブへの到達でrc=2になることも確認した。リポジトリの本番条件は変更していない。

Suggestion 2ではprepare_only.ymlのblock/always全体をそのままfixtureへコピーし、配置・入力生成のincludeだけを/tmp用スタブにする。helperは/tmp内でtoken役の値を実行時生成し、finallyでファイル除去とcleanup到達印を書き、正常時はrc=0、失敗時はrc=7を返す。Ansibleはそれぞれrc=0/2となり、どちらもhelper cleanup到達とtoken不在、alwaysの入力ファイル除去を確認した。command失敗をrescueで成功扱いにせず検証している。この試験では実APIの失効を主張せず、実helperのAPI cleanupは従来のfake API試験を根拠にする。

Suggestion 3は上記の既存token file保護の単体試験。Suggestion 4はタスク名を `Provision, run one nonce check and always revoke its token` に修正した。Minor 1はwrapper要件、Minor 2はTTLへ任せるという今回の指示に従い、動作の変更はしていない。


| コマンド | 結果 |
|---|---|
| `PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_stage3` | 019対応の7件合格。通常実行の分岐と3変異、block/alwaysとhelper失敗、既存token保護を含む。ログ `/tmp/stage3-review-tests.log` |
| `PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_stage3 test_weekly_ansible` | 初回実装時14件合格。check modeの実--check、排他assert、共通入力のJinja→JSONと型、失敗要約の非露出、実inventory、結果待ちループを含む。ログ `/tmp/stage3-final-tests.log` |
| `PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_detach_boundary test_sqlite_restore test_smoke_unit test_metadata test_smoke.QueryTests test_weekly test_weekly_ansible test_weekly_transaction test_stage3` | rc=0、97件中96件合格、既存root所有権試験1件skip。既存の非socket試験と新規試験を組み合わせた回帰。ログ `/tmp/stage3-review-regression.log` |
| `ansible-lint --offline roles/semaphore_upgrade roles/semaphore_upgrade_weekly playbooks/semaphore_upgrade_weekly.yml playbooks/semaphore_upgrade_quory_check.yml` | rc=0、43ファイル、0 failure/0 warning、production。pathspecのDeprecationWarningのみ |
| `ansible-playbook -i localhost, --syntax-check playbooks/semaphore_upgrade_weekly.yml` | rc=0。ansy/quory不在の警告は想定どおり。task実行なし |
| `bash scripts/check-tester-gate.sh` | rc=0、66 playbooks OK |
| `gitleaks dir --redact --no-banner roles/semaphore_upgrade` / `gitleaks dir --redact --no-banner roles/semaphore_upgrade_weekly` | 両方rc=0、no leaks found。Gitを使わないdirectory scan |

check-doc-consistencyはGit indexをgit ls-files/git showで読むため、これまでのGit操作禁止を維持し、Implementerでは実行していない。Coordinatorのstage後の確認へ渡す。偽HTTPサーバーを使う既存test_smoke全体とsudo fixtureも、以前の実行境界を越えず未実行とした。今回、承認要求の追加や制限の迂回はしていない。

## Coordinatorへ渡すコマンド

リポジトリ根で実行する。root試験は/tmp内の所有権だけを扱い、以下のfixtureのsystemd/queryは偽物である。

```bash
PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_stage3 test_weekly_ansible
sudo -n python3 -B -m unittest discover -s roles/semaphore_upgrade/files -p 'test_weekly.py'
SEMAPHORE_TASK_ID=986 ansible-playbook -i localhost, roles/semaphore_upgrade/files/test_capture_origin.yml
SEMAPHORE_TASK_ID=986 ansible-playbook -i localhost, roles/semaphore_upgrade/files/test_capture_origin.yml -e semaphore_upgrade_fixture_weekly=true
ansible-playbook -i localhost, roles/semaphore_upgrade/files/test_weekly_handoff.yml
python3 -B -m unittest discover -s roles/semaphore_upgrade/files -p 'test_*.py'
# Coordinatorがstageした後。indexを検査するため、未stageの新規ファイルは対象にならない。
python3 scripts/check-doc-consistency.py
```

期待値: Pythonは全てOK(rootでは所有権のskipなし)、Ansibleはfailed=0、意図した失敗はrescueされる。check-doc-consistencyもrc=0を確認すること。上のコマンドは本番適用ではない。quoryでprepare-onlyを実行するのは本件の範囲外(次の歩)で、ここでは実行していない。

## 未確認・制約

- 実quoryの専用ユーザー作成、TTL token発行/失効、確認template同定、登録鍵によるansyへのjob、実nonce出力は未確認。
- 既存provisionのCLI token出力の解釈ができない場合、発行済みtokenを特定できず失効できない制約は残る。今回provisionは同じ方式を使い、TTL=1hを維持した。失効APIに届かない場合も即時失効の保証はなく、失敗報告とファイル除去を行う。
- check modeの入力検査と、通常モードの先行ジョブ等の運用条件は従来のまま。prepare-onlyは既存user/membershipを保持する。
- 1c/1dの文書とoperator-runtime、schedule、長寿命wrapper用tokenは今回作っていない。

## 変更ファイル

| ファイル | 区分 |
|---|---|
| `docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_017_implement_stage3_step1.md` | 新規 |
| `playbooks/README.md` | 変更 |
| `playbooks/semaphore_upgrade_weekly.yml` | 変更 |
| `roles/semaphore_templates/defaults/main.yml` | 変更 |
| `roles/semaphore_upgrade/files/semaphore-upgrade-detached.py` | 変更 |
| `roles/semaphore_upgrade/files/test_stage3.py` | 新規 |
| `roles/semaphore_upgrade/files/test_weekly.py` | 変更 |
| `roles/semaphore_upgrade/files/test_weekly_ansible.py` | 変更 |
| `roles/semaphore_upgrade_weekly/files/semaphore-upgrade-weekly.py` | 変更 |
| `roles/semaphore_upgrade_weekly/tasks/main.yml` | 変更 |
| `roles/semaphore_upgrade_weekly/tasks/prepare_only.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/provision_inputs.yml` | 新規 |
| `roles/semaphore_upgrade_weekly/tasks/stage.yml` | 変更 |
