# 実装記録: discoverのpagination・旧tag・失敗段階と実機確認の棚卸し

2026-12-27 / Implementer。core、implementer、実行境界Policyを確認し、ansible-implementation-styleに従った。実ホスト・外部ネットワーク・sudo・Git操作・commitは実行していない。Policy/ADR・catalogの分類は変更していない。

## 変更

| ファイル | 内容 |
|---|---|
| `roles/semaphore_upgrade_weekly/files/semaphore-upgrade-weekly.py` | paginationの許可条件、2部tagの比較、discover失敗時の固定JSON |
| `roles/semaphore_upgrade_weekly/tasks/discover.yml` | rescueで固定語のstageを表示 |
| `roles/semaphore_upgrade/files/test_weekly.py` | 既存の偽releaseにAPI urlを追加し、ページ送りfixtureを正規のhost/queryに合わせる |
| `roles/semaphore_upgrade/files/test_discover_pagination.py` | 新規。3ページ275件、旧tag、不正なnext、失敗段階とAnsible rescueの試験 |
| 本ファイル | 判断、試験結果、Coordinator向けの未確認一覧 |

- release APIのbaseはHTTPSのapi.github.com・正規repositoryのpathに限定。nextも同じscheme/hostを要求し、userinfo・port・fragmentを許さない。pathは正規baseまたは`/repositories/<数字>/releases`。数値IDは最初に現れた値に固定し、以後の変更を拒否する。queryはper_page=100と直前+1のpageのみで、重複値・余計なキーを拒否する。既存の循環検出に加え100ページ(最大1万行)で停止する。各行のurlには正規repositoryのAPI prefixを要求し、別repositoryの行を拒否する。
- stableのvX.Yだけ比較用にX.Y.0へ正規化する。現在より新しい同majorの最大候補に2部tagがあれば、3部の古い版へフォールバックせず停止する。2部と3部が同じ最大値を表す場合も停止する。古いv2.0とv2.0.0の共存は許可し、同じtag自体の重複は拒否する。v無し・4部・suffix等の不明なstable形式は停止する。draft/prereleaseの扱い、除外、同major、ansyの版下げ拒否を維持した。
- discover失敗時だけstdoutへJSON 1行(status=failed、固定summary、stage)を返す。stageはinput/release_page/release_pagination/release_parse/select/asset_url/download/digest/extract/binary/ledger_reuse。API本文・URL・例外文は転記しない。成功時および他のコマンドの出力形式は維持した。
- discover.ymlのcommandにはno_logがなく、失敗stdoutが見える。さらにrescueでstageを表示する。JSONの生表示や例外文のdebugは増やさず、固定語だけを正規表現で抽出する。不正JSON・helper実行前の失敗はinputとし、通知・fail・alwaysの片付けを妨げない。
- assetのURL照合、proxy不使用、APIのredirect拒否、downloadのHTTPS確認、SHA256照合、応答/assetの256MiB上限、期限、deb抽出、通常版上げ側の再照合は外していない。

## ローカル試験

`PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_discover_pagination test_weekly test_quory_key_type test_stage3 test_weekly_ansible`

54件中53件合格、既存のroot専用台帳試験1件skip、rc=0。API/CLI/downloadはすべて偽物。Ansibleはlocalhost/local接続のfixtureだけを実行した。

ページ内件数の上限を明示した最終変更後は`PYTHONPATH=roles/semaphore_upgrade/files python3 -B -m unittest test_discover_pagination test_weekly.DiscoveryTests`で12件合格、rc=0。`ansible-lint --offline roles/semaphore_upgrade_weekly/tasks/discover.yml`はrc=0、failure/warning 0(依存pathspecのDeprecationWarningのみ)。上記変更5ファイルを各々`gitleaks dir --redact --no-banner`へ指定し、すべてrc=0・検出なし。

- 3ページ275件、数値IDのnext/last、v2.0、2.20.26のasset名とsha256 digest、最終応答URLがrelease-assets側という条件でdiscoverが2.20.26を選ぶ。debとbinaryは/tmpに偽の内容を作る。実302応答・実debの試験ではない。
- nextのrepository ID変更・別host・userinfo・HTTP・fragment・余計なquery・重複query・ページ飛ばし/逆戻り、異なるrepositoryの行、100ページ上限で停止する。
- 古い2部tagは通り、新しい最大2部tagと不正形式は停止する。既存のdigest不一致・除外・版下げ・同版の合格記録再利用の拒否試験も合格。
- 各stageで実際の境界に失敗を注入し、JSONのstageが一致すること、URLや乱数の秘密値役・raw例外がstdout/stderrに出ないことを確認した。実rescue taskをローカルAnsibleで実行し、stageが見え、生データが見えず失敗を維持することも確認した。

## 外部応答・照合の棚卸し(E)

対象コード: weekly helper全体、collect/discover/stage/ansy/quory/cleanup/notifyのtasks、upgradeの診断・capture_origin・配備/切り離し、detachedの待機・health・smoke・台帳・通知・結果。参照した既存の実行証拠は005、012、013、018、024、および今回と直前の依頼にあるCoordinatorの観測。以下の「未確認」はその範囲に実機で通した証拠が無い契約・分岐。fake合格を実機合格には数えない。

区分: **読**=ansyで読み取りだけで確認可能、**試**=ansyで試験用ファイル/API資源/版上げ等を使う試験が必要、**quory固有**=共通部分はansyで確認できても本番の実値・接続・権限・サービス停止をansyでは確定できない。ここでの分類は実行承認ではない。token/config/API本文は表示せず、型・ID一致・bool・件数・HTTP status・成功/失敗だけを結果へ残す。

| 段/応答・照合 | 偽データだけで確認した部分・残ること | ansyでの確認 | quoryでしか分からない部分 |
|---|---|---|---|
| GitHub releases/Link/行url | 今回の受理・拒否ルールを通す新実装。Coordinatorは3ページ275件と形式を実測済みだが新helperは未実測 | 読: 公開GETの各ページとnext/行urlの照合、修正helper相当の解析 | quoryのDNS/TLS/到達性・API制限はquory固有 |
| stable tag/asset/digestメタデータ | 正規化、古い2部/最大2部、重複・除外。実一覧に通す新selectは未確認 | 読: 取得した一覧でselect、候補/majorだけ報告 | 現在版・除外台帳が異なるので実際の選択はquory固有 |
| browser download/302/サイズ | 偽の最終HTTPS応答とbyte列のみ。302→release-assetsはCoordinator観測 | 試: /tmpへ公開assetを取得、HTTPS・期限・サイズを確認(サービス変更不要) | quoryの通信制限・転送時間はquory固有 |
| SHA256/deb/extract/binary | 最新2.20.26の実deb digest・抽出先・binary hashは未確認 | 試: /tmpだけでdigest照合、dpkg-deb抽出、usr/bin/semaphoreの実体/hash確認 | CPU/OS/実行可否はquory固有。quory配備時に再照合 |
| collect: semaphore version | 2.20.23のsuffix付き版は013で実測済み。新しい版の出力/解析は未確認 | 読: versionの解析結果とfile hash。実出力全体を通知へ転記しない | quoryの現在binary/版/hashはquory固有 |
| collect: ledger JSON/所有者 | schema/host/excluded/passed、重複、hash/transaction、blocked、0700/0600・symlinkの拒否はfixtureのみ | 読: 既存ファイルのmeta/JSON検査。試: /tmpのroot所有fixtureで全分岐 | quoryの実台帳・blocked/世代状態はquory固有 |
| collectの初期化/書込probe | helperはstate_readで初期化とprobe書込をする。単なるread-onlyではない | 試: /tmpへstate_rootを差し替え、rootで実collect | 本番path・FS権限・空き容量はquory固有 |
| quory→ansy collect delegate | 接続層・変数解決はlocal/decoyで試験済み。2435がdiscoverへ到達した事実だけでは応答内容の証跡は不足 | 読: ansy側入力・返すJSONの型/host相関 | 実SSH、delegateの実行主体・become・rootファイルはquory固有 |
| admin token/APIのTLS/status/JSON | GET/POST/DELETE形は012/018/024で一部実測。redirect拒否・timeout・壊れた応答はfixtureのみ | 読: 管理用tokenで必要なGET、権限/metaのbool確認。試: 偽応答の境界試験 | quoryのtoken/CA/接続先/権限はquory固有 |
| project/通知フラグ | ansyのalert省略=false、config slack_alert=falseは012/018で確認。誤型拒否はfixture | 読: 指定project ID・alert/configのboolだけ確認 | quoryのproject解決はquory固有(本番の通知設定をansyと同じに変えない) |
| 専用user/membership | ansyで作成/再利用と非admin・task_runner経路は012/018で成功。衝突・壊れた返答はfixture。quoryは2432がkeyまで進んだ観測あり | 読: 現在identity/role。試: 試験userで作成/再利用/拒否 | quoryに残る既存user/roleの実値はquory固有 |
| inventory/environment/repository | ansy HTTPS/noneの作成再利用は012/018で確認。quoryのgit@/main等は依頼の実測値。別値の拒否はfixture | 読: 現在の名前/ID/branch/key参照。試: 隔離した資源で照合拒否 | 本番homelab/default/repositoryのID対応はquory固有 |
| inventory key/確認template | none対応後の成功、唯一性・type/依存/description/survey/arguments拒否は028のfixtureのみ。旧2432はkeyで停止 | 読: keys/templatesの型と相関。試: quory型の隔離fixture | quoryのinventory key1=none、repo key3=ssh、template65の実値と新provision成功はquory固有 |
| CLI token create --ttl 1h/解析 | 週次provisionは012/018で実CLI成功。最新binaryでの出力/TTLは未確認。余計な出力の拒否はfixture | 試: 専用試験userで発行、出力をメモリだけで解析、TTL/owner/projectを照合して失効 | quoryのbinary/config/実行権限はquory固有 |
| token_fileの権限・持ち主検証 | root0600は012/018で確認。既存token拒否・symlink/不正meta等はfixture | 試: /tmpで新規・既存・異常パス | 本番/runのpath衝突・残存ファイルはquory固有 |
| smoke POST/GET/task status/output | 005/012で成功・error・nonceを実測済み。未知status/誤ID/nonce欠落/全deadlineはfixture | 試: 試験template・userでsuccess/error/nonceとAPI形を確認 | quory→ansyの確認playbook実行、OS側SSH鍵の権限/到達性はquory固有 |
| prepare-only全体 | 分岐skip/排他・失敗段階・cleanupはfixture。quory none対応後の通し成功証跡なし | 試: provision/CLI/API共通部分はansyの隔離資源で確認(prepare-only自体はhost=quoryを要求) | 実prepare-onlyの1回起動→success/nonce→cleanupはquory固有 |
| 起動元識別/終端・他ジョブ待ち | SEMAPHORE_TASK_IDとAPI/SQLite行照合、task-time6列/running5列、成功/error/stopped以外の扱いは現weekly用fixture | 読: query CLI/API出力の列/状態/ID。試: 試験ジョブで起動元と同時ジョブの終端照合 | 実quoryのquery user/ACLとサービス停止前の待機はquory固有 |
| upgrade診断/edition/インストール | 005で2.19.12↔2.20.23は実測。2.20.26・community/pro比較・Pro状態照合は未確認 | 読: DBのPro要素/件数・現binary hash。試: ansyで新版の隔離/版上げ試験 | quoryのProデータ・package/FS状態・停止影響はquory固有 |
| detached handoff/期限/result | systemd-run切り離し自体は1段目で実測。weekly metadata/transaction・待機の和+300秒・未終端token保持はfixture | 試: ansyの週次相当起動→終端result相関、遅延/異常終了 | quory再起動をまたぐunit/権限・本番result pathはquory固有 |
| health/version/journal/counts | 005でactive/HTTP/版/hash/復旧は実測。最新版journalマーカー、安定時間・weekly通知抑止DB検査は未確認 | 読: 現journalのversion/Server is running、HTTP、DB3件数。試: 新版start後照合 | 本番schema/active schedule/healthと安定継続はquory固有 |
| consumer query baseline | ansyの005はskip_reading_path_check=true。非owner consumerのtemplate-list JSON keys検証はfixtureのみ | 読: 実consumer権限でqueryの単一JSON/key集合、ACL。試: 版上げ前後の比較 | quory consumer/service ownerの分離と再起動後の読取経路はquory固有 |
| quory旧版事前smoke/新版再試行 | 旧版1回・新版は確実なerror/stoppedのみ最大2回、DB巻戻り時のtask_id再利用拒否はfixture | 試: ansyに隔離した同等ジョブ/復旧DBで契約確認 | 自分を止めるquoryでの前後順序・nonce・実task IDはquory固有 |
| 台帳record_success/除外/blocked | weekly JSON書込・rollback前の除外・書込失敗でも復元継続・aborted非除外はfixtureのみ | 試: /tmpの台帳、失敗注入。読: 実台帳のschema/相関 | quoryの実FS障害/復旧/除外運用はquory固有 |
| outcome/世代掃除 | success/failed/aborted、success2つ保持、古い失敗世代のみ削除、不正/未記録/symlink保護はfixture | 試: /tmpの世代ツリー。読: 既存世代meta/参照を照合 | quoryに残る世代・容量・本番削除はquory固有 |
| verify-result/ansy再利用 | resultとhost/version/hash/transaction/passed・実binary・除外の相関はfixtureのみ | 読: resultと台帳JSON/実binaryの相関を別の読取処理で照合。試: helperを試験pathで実行 | quoryがansyの合格を根拠に進める実際のゲートはquory固有 |
| rollback/SQLiteコピーと復旧 | 005で旧版復旧は実測。weekly印/除外・最終snapshot・故障注入の分岐はfixture | 試: ansyのバックアップ/復旧試験。読: snapshotのschema/整合性/mtime | quoryのDB/最終世代・サービス権限・業務影響はquory固有 |
| cleanup/TTL/失効 | 012/018で週次token削除・ファイル不在は記録上確認。024は別jobだがユーザー削除401も確認。DELETE失敗でもfile削除/期限満了はfixture | 試: 短命試験tokenで失効→401・TTL確認、ファイル後始末 | quory detachedによる最終失効、途中終了時のTTL経過はquory固有 |
| 通知/通知用webhookと結果保存 | 005はsuppressedのみ。本物への成功/失敗/復旧/中止・除外失敗文、送信失敗時result fallbackはfixtureのみ | 試: 本番以外のHTTP受信先/偽transportでpayload/200/失敗・削除・resultを確認。本番webhookをansyへ置かない | quoryの通知用一時ファイル・実配送・制御側Slackはquory固有 |
| ansy stage→quory stage全体 | discovery→週次版上げ→passed→verify-result→明示proceedまでの実機連結証跡なし | 試: ansyだけの週次版上げを通し、結果/台帳/hash/失効を確認 | quoryの明示gate・版上げと最終通知までの連結はquory固有 |

優先順は、公開GitHub応答→/tmpでdeb/digest/binary→versionと台帳shape→provision/TTL/smoke/cleanup→ansyだけの週次版上げとverify-result→quory固有の接続とgate。collectとverify-resultはstate_readのprobe書込があるため、**コマンド名だけで読み取り専用と判断しない**。台帳破損や例外分岐を本番pathに作る試験はせず、試験用pathへ差し替える。未確認の値や失敗を既定値で補う変更は加えていない。
