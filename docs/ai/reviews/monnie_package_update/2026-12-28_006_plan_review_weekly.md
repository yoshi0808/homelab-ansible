# 計画査読: monnie_package_update 001 の11章(週次)

査読: 計画Reviewer(Codex、`scripts/codex-role.sh plan-reviewer`、session 01a2bb37-733a-7ce1-8237-aba07b6f3b18)/ 2026-12-28 (JST)
転記: Coordinator(最終メッセージを原文のまま)

判定は **Request Changes** です。11章だけを査読しました。Bの決定自体は評価対象にしていません。以下のMajorは、解消まで承認不可の指摘です。

**Blocking：独立した指摘なし。**

**Major**

1. **11.6：カタログの変更だけでは、作成済みscheduleを有効化できません。**  
   [計画383行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:383)の手順は現行reconcileでは成立しません。本番の既存scheduleは、カタログ値ではなく観測した`active`を保持します（[filter 768行](/home/yoshi/homelab-ansible/roles/semaphore_templates/filter_plugins/semaphore_schedules.py:768)、[PUT直前の処理32行](/home/yoshi/homelab-ansible/roles/semaphore_templates/tasks/schedules_apply_item.yml:32)）。無効での新規作成は可能ですが、後日の有効化には別途、成立する操作経路を計画へ明記する必要があります。

2. **11.4：既存のqueryには「対象テンプレートの最新task」を取得する操作がありません。**  
   [計画362行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:362)の前提に不足があります。公開操作は`recent-failed`、`running`、既知IDへの`task-time`等で、成功taskを含む最新履歴を検索できません（[操作一覧94行](/home/yoshi/homelab-ansible/roles/recovery_exec/files/homelab-semaphore-query:94)、[履歴処理314行](/home/yoshi/homelab-ansible/roles/recovery_exec/files/homelab-semaphore-query:314)）。incident側も既知のtask IDを渡しています（[1169行](/home/yoshi/homelab-ansible/roles/incident_investigate/files/incident-investigate.py:1169)）。既存のguest認証・API経路は再利用できますが、必要な読み取り操作と配備範囲の追加が必要です。

3. **11.4：「最新taskが今日のもの」という条件は、継続中・未復旧のパッチを見落とします。**  
   [計画362行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:362)では、前日開始の実行中task、開始時刻がまだ空の待機task、`stopped`を安全側に分類できません。また、最新taskだけでは、それ以前の未終了taskを除外できません。実際のqueryは開始時刻の空を許容し、`stopped`を独立した終端状態として扱っています（[285行](/home/yoshi/homelab-ansible/roles/recovery_exec/files/homelab-semaphore-query:285)、[322行](/home/yoshi/homelab-ansible/roles/recovery_exec/files/homelab-semaphore-query:322)）。日付に依存しない未終了判定と、停止・不明・履歴なし・失敗後の再実行成功の扱いを定義してください。5サービスの`active`だけでは退避完了を確認できません。

4. **11.2／11.3：継続可否を判定する「今回の結果」の契約が不足しています。**  
   [計画351行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:351)のBは実装可能ですが、既存apt roleは復旧成功後もfailします（[update 172行](/home/yoshi/homelab-ansible/roles/monnie_package_update/tasks/update.yml:172)、[main 144行](/home/yoshi/homelab-ansible/roles/monnie_package_update/tasks/main.yml:144)）。週次側の捕捉と結果保存が必要です。保存済み`phase`だけの判定も不十分で、前回の`rolled_back`を読んだ後の点検失敗を今回の復旧成功と誤認し得ます。さらに`aborted`はサービス再起動失敗時にも保存されます（[update 121行](/home/yoshi/homelab-ansible/roles/monnie_package_update/tasks/update.yml:121)）。  
   今回の復旧・確認成功、lock解放、途中状態なしを明示的に返し、未確認は停止へ分類する必要があります。353行の適用前失敗からの継続は、決定済みBに追加する挙動なので、未決のまま組み込めません。

5. **11.5：「aptを使わないので月次とはぶつからない」は成立しません。**  
   [計画375行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:375)の専用lockはPrometheus同士しか排他しません。月次は共有lockを外した後でmonnieの再起動へ進みます（[apply 242行](/home/yoshi/homelab-ansible/roles/ubuntu_vm_full_upgrade/tasks/apply.yml:242)、[264行](/home/yoshi/homelab-ansible/roles/ubuntu_vm_full_upgrade/tasks/apply.yml:264)）。Prometheusのbinary差し替え・復旧中に再起動が重なる経路が残ります。週次と月次の再起動を含む排他範囲を定義し、既存roleのlock再取得と衝突しない設計が必要です。

6. **11.2／11.5：roleの正常終了だけでは、Prometheusの成功を判定できません。**  
   [計画339行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:339)の再利用時、取得失敗は`collection_failed`になりますが、末尾のfail対象には含まれていません（[状態分類358行](/home/yoshi/homelab-ansible/roles/prometheus_update_check/tasks/main.yml:358)、[fail条件502行](/home/yoshi/homelab-ansible/roles/prometheus_update_check/tasks/main.yml:502)）。例外捕捉だけでは「新版なし」や週次成功に誤分類します。statusを明示的に対応付け、失敗を捕捉した後もまとめ通知と最終的な失敗終了を保つ必要があります。monnieが`UNREACHABLE`になった場合の通知も、monnie上の通常の後続taskだけに依存できません。

**Minor**

7. **通知数の扱いがapt側で未整理です。**  
   [計画340行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:340)に対し、apt roleも毎回通知します（[main 134行](/home/yoshi/homelab-ansible/roles/monnie_package_update/tasks/main.yml:134)）。Prometheusだけでなく、最大4製品分の個別通知が追加されます。週次の個別通知を残すか抑止するかを決めてください。

8. **11.7の関連条項にUV-088、UV-079が抜けています。**  
   UV-088は週次通知、UV-079は定常jobの実行基盤・時刻の扱いとして確認対象です。特に既存apt通知は系列外の版を出します（[notify 15行](/home/yoshi/homelab-ansible/roles/monnie_package_update/tasks/notify.yml:15)）。Policy本文の提案はしていません。

9. **週次の統合経路を検証する計画がありません。**  
   [11.8](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:395)へ、最低限「復旧成功後の続行」「復旧失敗・lock保持後の残り見送り」「前回状態を持つ再実行」「Prometheus取得失敗」「前提確認失敗時の通知」「無効scheduleの作成と後日の有効化」を追加してください。9.7の単製品試験だけでは今回の接続部分を検証できません。

指定role・query・カタログ・reconcileの現物を静的確認しました。新しい予約・追跡機構など、要求外の機能追加は見当たりません。実ホストへの実行、通知送信、リポジトリ変更は行っていません。
## 再査読(11.9に対して、同session)

判定は **Request Changes**。11.9で大半は解消していますが、Majorが2件残ります。

**Blocking：独立した指摘なし。下記Majorは承認を妨げます。**

**Major**

1. **queryの件数制限により、「対象taskなし」を誤判定できます。**  
   対象：[計画415行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:415)〜421行。  
   `running`／`recent-failed`は全件列挙ではなく、必須引数`n`件で打ち切ります。上限は200件です（[query 118行](/home/yoshi/homelab-ansible/roles/recovery_exec/files/homelab-semaphore-query:118)、[314行](/home/yoshi/homelab-ansible/roles/recovery_exec/files/homelab-semaphore-query:314)）。他のtaskで取得枠が埋まると、対象のProxmox／月次taskが出力から落ちても正常終了します。  
   **取得件数と、取得範囲の完全性を確認できない場合の見送り条件が必要です。** 件数上限に達した出力を使ったfixtureも追加してください。006 #2／#3は部分解消です。

2. **月次の再起動との競合は、隙間を記載しただけで残っています。**  
   対象：[計画422行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:422)〜426行。  
   `running`確認後に月次が始まり、aptを終えて共有lockを解放すると、その後に週次がlockを取得でき、月次の再起動とPrometheus更新が重なります。月次の解放は実際に再起動判定より前です（[apply 242行](/home/yoshi/homelab-ansible/roles/ubuntu_vm_full_upgrade/tasks/apply.yml:242)、[264行](/home/yoshi/homelab-ansible/roles/ubuntu_vm_full_upgrade/tasks/apply.yml:264)）。  
   **共有lock取得後にも`running`を再確認し、月次が未終了なら更新せず解放して見送る**など、確認とlockの順序を定めてください。この競合をfixtureで再現する必要があります。006 #5は未解消です。

**Minor**

3. **Prometheusの復旧成功分類と、role失敗時の分類が矛盾しています。**  
   対象：[計画440行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:440)〜442行。  
   既存roleは、自動復旧成功でもstatusを`upgrade_failed`にし、最後にfailします（[upgrade 536行](/home/yoshi/homelab-ansible/roles/prometheus_update_check/tasks/upgrade.yml:536)、[main 502行](/home/yoshi/homelab-ansible/roles/prometheus_update_check/tasks/main.yml:502)）。442行を優先すると、440行の`rolled_back_verified`には分類できません。  
   rescueで`automatic_rollback_state == succeeded`とlock解放結果を確認して分類する、と優先順位を明記してください。Prometheusは最後なので後続実行への影響はありませんが、まとめ通知が誤分類されます。

006の **#1、#4、#7、#8、#9は計画上解消**。#6も取得失敗・UNREACHABLEへの対応方針は解消していますが、上記Minorが残ります。無効schedule作成後のUI有効化は、現行reconcileの挙動と整合しています。

指定された現物を静的確認しました。実ホストへの実行・通知送信・リポジトリ変更は行っていません。
## 再々査読(11.10に対して、同session)

判定は **Request Changes**。前回#2・#3は計画上解消、#1は部分解消です。

**Blocking：独立した指摘なし。**

**Major**

1. **API側の取得範囲が未確認のままで、「対象taskなし」の安全性を保証できません。**  
   [計画478〜482行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:478)の200行判定は、query側の切り詰めには対応しています。しかしqueryはAPI応答を取得してから状態で絞り込むため、API側で履歴が制限されている場合、古い未終了taskが欠けても出力は200行未満になります（[query 270行](/home/yoshi/homelab-ansible/roles/recovery_exec/files/homelab-semaphore-query:270)、[322行](/home/yoshi/homelab-ansible/roles/recovery_exec/files/homelab-semaphore-query:322)）。  
   482行に未確認事項として残すだけでなく、**必要な履歴範囲の取得を確認することを本番有効化の条件とし、確認できなければ見送る**と明記してください。前回#1はこの点が残っています。

**Minor**

2. **lock解放を外側へ移したため、継続判定の順序を補足する必要があります。**  
   [計画489〜491行](/home/yoshi/homelab-ansible/docs/ai/reviews/monnie_package_update/2026-12-28_001_plan.md:489)ではrole終了後に週次側がlockを外します。一方、11.9ではroleの結果に「lockを解放したか」を含め、解放済みを継続条件としています。  
   呼び出し元所有の場合は、**週次側が解放成功を確認してから最終結果・継続可否を確定し、解放失敗なら停止する**と明記してください。現行roleの解放処理は自己所有の場合だけです（[main 134行](/home/yoshi/homelab-ansible/roles/monnie_package_update/tasks/main.yml:134)）。

確認できた解消点は次のとおりです。

- **前回#2：解消。** 共有lock取得後のquery確認により、月次のlock解放から再起動までの競合へ対応しています。
- **前回#3：解消。** rescueで復旧成功と専用lock解放を先に判定する優先順は、既存Prometheus roleの挙動と整合します。

静的レビューのみです。実ホストへの実行・通知送信・リポジトリ変更は行っていません。