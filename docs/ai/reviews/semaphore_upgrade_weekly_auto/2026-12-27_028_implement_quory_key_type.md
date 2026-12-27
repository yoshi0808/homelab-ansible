# 実装記録: quoryのinventory鍵種別とprepare-onlyの失敗段階

2026-12-27 / Implementer。core・implementer・実行境界Policyを確認し、ansible-implementation-styleに従った。対象は依頼の3点だけ。実ホスト・本物のAPI・sudo・Git操作・commitは実行していない。Policy/ADRは変更していない。

## 変更ファイル

| ファイル | 変更 |
|---|---|
| `roles/semaphore_upgrade_weekly/files/semaphore-upgrade-weekly.py` | quoryのinventory鍵にssh/noneを許可。prepare-only失敗JSONにstage/cleanupを追加 |
| `roles/semaphore_upgrade/files/test_quory_key_type.py` | 新規。実機条件を模した偽APIと全失敗段階の試験 |
| `roles/semaphore_upgrade/files/test_stage3.py` | 実prepare_only.ymlを通す既存試験を補強。固定の失敗JSONの表示と秘密値の非露出を検証 |
| 本ファイル | 実装・検証・未確認事項 |

## 実装の判断

- quoryはinventoryのssh_key_idをprojectのkey一覧で一意に解決し、typeが`ssh`または`none`の場合に通す。未解決・重複・login_password等は止める。inventoryを名前で解決し、そのIDと確認テンプレートのinventory_idを照合する処理は維持した。type noneはSemaphoreサービスユーザーのOS側の鍵を使う既存構成を許容するもので、repositoryの鍵に置き換える処理は加えていない。
- provisionに任意の進捗callbackを足し、prepare-onlyだけが診断用の段階を保持する。他の呼び出しではcallbackは何もしない。prepare-only以外の成功・失敗出力は変えていない。
- 失敗時の出力は従来のstatus/summaryにstage/cleanupを足したJSON 1行。API応答・例外文・トークン・URLを診断へ転記しない。段階は次の固定語のみ。

| stage | 対象 |
|---|---|
| input | config読み込み、host確認、既存token_fileの検出等の事前条件 |
| admin_token | 管理用トークンの読み取り |
| project | project解決 |
| user / membership | 専用ユーザーとtask_runnerの照合・必要な作成 |
| inventory / environment / repository | それぞれの解決・照合 |
| key | inventoryのkey解決・種別確認 |
| template | 確認テンプレートの取得・属性・survey・argumentsの照合 |
| token_create | CLI発行・解析・token_fileの配置 |
| token_verify | 新トークンの持ち主・project可視範囲の確認 |
| smoke | 確認ジョブ・nonceの検証 |
| cleanup | 本処理成功後のcleanupだけが失敗した場合 |

- cleanupは`cleaned` / `cleanup_failed`。事前条件で止まり片付けを始めていない場合は`not_attempted`。既存token_fileがある場合は今までどおり失効・削除しない。本処理とcleanupの両方が失敗した場合は、本処理の停止段階を残しcleanup_failedを返す。cleanupの失敗もジョブ失敗になる。成功時のJSONは従来のまま。
- prepare_only.ymlのcommandにno_logはなく、非ゼロ終了時にはhelperのstdoutがAnsibleの失敗結果へ表示される。実際のtask全体を偽helperで実行し、stageとcleaned/cleanup_failedが見えること、ジョブが失敗し入力がalwaysで削除されることを確認した。秘密値はhelper内部で捕捉され固定JSONだけが返る既存の契約を保ち、no_logを外す変更やraw出力のdebugは加えていない。YAMLの変更は不要だった。

## 試験

接続は偽API、偽CLI、localhostのlocal接続のみ。Ansible試験では実配備・API呼び出し部分を偽物へ差し替え、/tmp以外のシステム状態を変更しない。トークン役はすべて実行時のsecretsで生成する。

| コマンド | 結果 |
|---|---|
| `PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_quory_key_type test_stage3 test_weekly test_weekly_ansible` | 49件中48件合格、既存のroot専用1件skip、rc=0 |
| `PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_quory_key_type test_stage3.PreparationAnsible.test_real_prepare_block_always_and_failing_helper` | 最終の非露出assert追加後の確認。5件合格、rc=0 |
| `ansible-lint --offline roles/semaphore_upgrade_weekly/tasks/prepare_only.yml` | rc=0、failure/warning 0。依存pathspecのDeprecationWarningのみ |
| `gitleaks dir --redact --no-banner <変更ファイル>` (上記4ファイルを個別指定) | 4件ともrc=0、検出なし |

確認した内容:

- inventory homelabのID 1・ssh_key_id 1、key 1=none、repository用key 3=ssh、既存ユーザー・membership、git@形式のrepository(branch main、ID 1)、確認テンプレートID 65・inventory_id 1・repository_id 1・既存のdescription・smoke_nonce必須・arguments []を偽APIで再現。provision成功、ユーザー等をPOSTで作り直さないことを確認。同じfixtureのinventory鍵がsshでも成功する。
- login_password、key不在、同じidが重複する場合はCLI発行前に停止する。
- admin_tokenからsmokeまで各段階で、トークン・URLを含む例外やAPI本文役の文字列を故意に発生させた。mainの出力がJSON 1行、キーがstatus/summary/stage/cleanupだけであること、停止段階が一致すること、秘密値・本文・URLがstdout/stderrに出ないことを確認。
- cleanupのAPI DELETE失敗でもtoken_fileをfinallyで削除し、cleanup_failedとなる。本処理も失敗した回はその段階を維持し、本処理成功後ならstage=cleanupとなる。
- 既存token_fileの事前条件ではstage=input・cleanup=not_attempted、既存ファイルが維持される。既存のnonce失敗・ジョブ失敗時の片付け、check mode、通常実行で版上げ段を飛ばす試験も合格。

## 未確認事項

quory task 2432の障害は依頼で示された観測を根拠とし、Implementerは実機へ接続していない。修正後のquoryでのprepare-only、OS側のSSH鍵によるansyへの接続、実サービスでの確認ジョブ完走・nonce・トークン失効はCoordinatorの確認待ち。既存のroot専用台帳試験は今回も未実行。Policy/ADR・inventory・catalog・通常の版上げフローは変更していない。
