**判定: Request Changes。blocking 6件、should 4件です。**

査読中に計画§9の更新を検出したため、更新部分の判断は保留しました。以下は変更前に確認した計画1〜75行と現行コードの照合結果です。

1. **blocking — ansyだけ更新した後、同じ版でquoryへ進めません。**  
   「両ホストの現在版より新しい」条件では、ansyまで成功した版が次回の候補から外れ、同版の合格記録を使う経路に到達できません。quory直前で中止した場合も同様です。ansy同版・quory旧版からの再開条件が必要です。  
   根拠: [計画:25](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:25)、[計画:42](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:42)。

2. **blocking — 起動元判定の変更箇所が不足しています。**  
   `capture_origin.yml`だけを広げても、先行する`upgrade_diagnose.yml`がweekly入口を「他ジョブ」と判定して拒否します。また、cgroupと候補1件だけでは、その行が実際の起動元であることまでは証明できません。旧手動・weekly・CLI・複数候補に加え、無関係な起動元と復活した古い候補1件の組合せを確認してください。  
   根拠: [計画:47](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:47)、[upgrade_diagnose.yml:60](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/tasks/upgrade_diagnose.yml:60)、[capture_origin.yml:70](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/tasks/capture_origin.yml:70)。

3. **blocking — 「2回続けて失敗」の数え方が未定義です。**  
   現行smokeは、ジョブの終端失敗だけでなく、起動応答不明・取得失敗・timeout・nonce不一致も同じ例外にします。単純に2回繰り返すと、最初のジョブが実行中のまま次を起動し、DB復元へ進めます。別job ID・nonceによる失敗の数え方と、判定不能時の停止方法が必要です。旧版の事前確認失敗も、現行の停止境界を越える前に扱う必要があります。  
   根拠: [計画:49](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:49)、[detached.py:369](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/files/semaphore-upgrade-detached.py:369)、[detached.py:530](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/files/semaphore-upgrade-detached.py:530)、[detached.py:597](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/files/semaphore-upgrade-detached.py:597)。

4. **blocking — 除外・合格記録の更新順と、書込み失敗時の扱いが不足しています。**  
   DB外でも、復元後に除外記録の保存だけ失敗する窓や、過去の同版合格がrollback後も有効になる窓は残ります。記録異常時は次の適用を止め、合格をhost・版・edition/hash・transactionに結び付け、復元時の扱いを定義してください。手動rollbackで除外する版は、保存metadataのtarget版ではなく、実際の復元前の版が必要です。  
   根拠: [計画:30](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:30)、[計画:42](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:42)、[detached.py:556](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/files/semaphore-upgrade-detached.py:556)。

5. **blocking — 掃除に必要な「世代別の成功記録」が現状にはありません。**  
   `transaction.json`は実行前、`semaphore-final.db`は不可逆点到達時に作られ、成功の証拠ではありません。結果ファイルは毎回上書きされ、同版で何もしない回にもディレクトリができます。成功世代の永続記録、既存の成否不明世代の保護、実行中の復元参照先の保護を先に定義しないと、必要な退避を消し得ます。  
   根拠: [計画:56](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:56)、[select_rollback_candidate.yml:10](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/tasks/select_rollback_candidate.yml:10)、[upgrade.yml:132](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/tasks/upgrade.yml:132)、[detached.py:641](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/files/semaphore-upgrade-detached.py:641)。

6. **blocking — quory切り離し後のtoken片付けと最終通知の担当が未定義です。**  
   detachedは入口ジョブの終了を待ちます。入口の`always`でtokenを消すと確認ジョブが使えず、入口が完了を待つと待ち合いになります。現行detachedにはsmoke tokenの片付けがありません。責任を引き渡す時点、引渡し前失敗、DB復元後の失効、後日の復元によるtoken復活への対応が必要です。  
   根拠: [計画:38](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:38)、[計画:51](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:51)、[prepare_detached.yml:85](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/tasks/prepare_detached.yml:85)、[detached.py:626](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/files/semaphore-upgrade-detached.py:626)。

7. **should — 探す段階の「候補なし」と「判定不能」の区別が不足しています。**  
   ページ途中の取得失敗、不正応答、asset欠落・重複、両hostのmajor不一致、除外記録の読取不能をどう扱うか未記載です。完全に探索できた場合だけ「更新なし」とし、それ以外は失敗にする条件を追加してください。既存update-checkは`latest`専用で、そのまま候補選定には使えません。  
   根拠: [計画:25](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:25)、[update_check/main.yml:143](/home/yoshi/homelab-ansible/roles/semaphore_update_check/tasks/main.yml:143)。

8. **should — 「既存の試験資源は変えない」だけでは誤った資源を再利用します。**  
   同名repositoryが別URL、テンプレートが別playbook・survey不足、専用userが想定外権限でも再利用できます。一意性・所有marker・URL/key・playbook・survey・project roleを検証し、不一致なら停止する条件が必要です。quory確認ジョブの接続先もansyだけに限定してください。  
   根拠: [計画:37](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:37)、[計画:48](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:48)、[detached.py:350](/home/yoshi/homelab-ansible/roles/semaphore_upgrade/files/semaphore-upgrade-detached.py:350)。

9. **should — roleの通知抑止だけではSemaphore自身の通知を止められません。**  
   1段目では別途`slack_alert=false`を確認し、projectの`alert`も切っています。2段目には再確認・不一致時停止がありません。DB復元でproject設定が戻る場合も含め、試験資源が通知しない条件を確認する必要があります。  
   根拠: [計画:40](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:40)、[semaphore.md:33](/home/yoshi/homelab-ansible/docs/ai/context/system/semaphore.md:33)、[1段目実行記録:17](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_005_execution.md:17)。

10. **should — push後の説明が既存の日次reconcileを落としています。**  
    既存04:00のreconcileは、新しい2テンプレートを自動作成し得ます。2件は現在の作成上限内です。また、共通roleの版下げ拒否は既存手動upgradeにも直ちに効き、自動更新後は固定2.20.23のボタンが失敗します。この副作用と、`rollback=true`を妨げないことを明示・試験してください。「次のジョブから新しくなる」にも、古いcommitを使うrelaunchの例外があります。  
    根拠: [計画:64](/home/yoshi/homelab-ansible/docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_008_plan_stage2.md:64)、[カタログ:1074](/home/yoshi/homelab-ansible/roles/semaphore_templates/defaults/main.yml:1074)、[カタログ:1110](/home/yoshi/homelab-ansible/roles/semaphore_templates/defaults/main.yml:1110)、[配布Context:151](/home/yoshi/homelab-ansible/docs/ai/context/operations/code-delivery-to-production.md:151)。

実ホスト、API、GitHub digest、現在の通知設定、日次scheduleの有効状態、専用`task_runner`でのtoken発行は**未確認**です。テストは実行していません。

査読記録の新規保存は、追加権限要求が`approval request failed`で拒否され、未保存です。