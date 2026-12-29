# 現在地(status)

状態: **正本**(2026-07-27新設)

このファイルは「**今どこにいて、何を待っているか**」の正本である。規範(どう振る舞うか)はここに書かない。対話セッションは `/clear` のたびに文脈を失うが、このファイルとgitの現物があれば現在地を復元できる状態を保つ。

## このファイルの規律

1. **完了したら行を消す。履歴を残そうとしない。** 履歴は `git log` が持つ。
2. **値を二重に持たない。** 他に正本があるものは参照だけ書く。

## Now(進行中)

**operator-runtimeを作業用コピーで直す仕組み(ADR-020改訂、`docs/ai/reviews/operator_prohibitions/2026-12-29_002_runtime_approval_unit.md`): 試験用のユーザーを quory に作り、届かないことを確かめる段階**。role `operator_test_runner` とテンプレート `SEMI-SAFE: Operator test runner setup` は push 済み(2e41c1d)。最初のジョブはホームのモードの確かめで止まり、その修正が 2e41c1d。quory での作業は Operator が行う: ジョブを流す前後の確かめ、試験用のユーザーから鍵・sudo・通信に届かないことの実機での確かめ(設計ファイルの「使い始める前にquoryで確かめること」)。結果が揃うまで、コピーで直す方法は使わない。

**Semaphore 2.20.23(`docs/ai/reviews/semaphore_upgrade_2_20/`): 観測の条件はそろった。証拠の取得 → Tester の判定 → Auditor で閉じる段階**。版上げ後に最初に失敗したジョブ semaphore-2328 / 2329(2026-12-20、Alloy setup)で bundle が作られ、どちらにも一次調査の結果がある(2026-12-26 に `bundle-list` / `investigation-list` で確認)。Coordinator が dispatch(`bundle-show`)で証拠を取り、Tester の判定を経て Auditor で閉じる(requirement R6 の表)。

**incident-inspect の codex モデルを `gpt-6.1-sol` へ上書き中**(`docs/ai/reviews/codex_model_override/2026-12-21_005_acceptance.md`)。2026-12-21から、Yoshinobuの判断。戻したら(IC-045)この行を消す。recovery-exec は既定のまま。

**本番の観測待ち(実装・配備済み)**。観測が揃ったら、それぞれAuditorで閉じる。見る項目は各案件の記録が正本。

| いつ | 何を見るか | 案件(`docs/ai/reviews/` 配下) |
|---|---|---|
| 12/25 dry-run、12/26 weekly full、12/28 restore verify | Proxmoxの判定・検査・cleanup・通知 | `proxmox_audit_remainder/2026-12-20_001_plan.md` |
| 次にrebootが要ったnightly、次回のcert_renew_quory(12/26 07:15の月次通知は送信されstateが進んだ。timerは同日撤去) | 通知の送信とstate、ジョブの結果 | `policy_audit_small_bundle/2026-12-20_001_plan.md` §4 |
| 次に失敗ジョブが出たとき | 一次調査がcodexで動くこと、codexのエラー表示 | `codex_model_unpin/2026-12-21_006_acceptance.md`、`incident_investigate_codex_error/2026-12-21_001_plan.md` |

## Next(着手候補) — 工程・体制

| 項目 | 内容 | 根拠 |
|---|---|---|
| **Semaphoreの自動版上げ(2段目から)** | 新版を毎週末に自動で当てる(ansyで試し、通ればquoryへ。動かなければ戻す)。1段目(試験用ジョブで確かめ、失敗したら自動で戻す仕組み)はansyで確かめ終えた。続きは、自動化とschedule、quory向けのsmokeテンプレート(surveyで `smoke_nonce` の宣言が要る)、版上げのPolicy文面。**あわせてEXEC-052と `docs/ai/context/system/semaphore.md` の「ansyのSemaphoreはcloneできない」を直す**(実際にはサービスユーザーの鍵でcloneできる) | `docs/ai/reviews/semaphore_upgrade_weekly_auto/`。Yoshinobu決定(2026-12-27) |
| **Policy監査の実装側の案件** | 2026-09-26の監査で、実装がPolicyより危ない側・足りない側にずれていたもの。実装を直す案件2〜5(Proxmoxパッチの判定と停止 / 障害捕捉の書き込み / ubuntu系 / 小粒の束)。急がない | `docs/ai/reviews/playbook_catalog_policy_audit/2026-09-26_005_summary.md` |
| **`docs/ai/roles/` 5本のプロンプト最適化(継続案件)** | Coordinator / Implementer / Reviewer / Tester / Auditorの各Role文書を、**実際に運用してみて出てきた歪みを持ち寄って協議しながら**直し続ける。対象は①**やること・やらないことの衝突**②**何を言われているのか読み取れない箇所**③**細かく指示するよりAIに任せた方が結果が良い箇所**の3クラス。一度に全部やる案件ではなく、気づいたものを溜めて定期的に議論する形を採る | Yoshinobu表明(2026-08-01)「ある程度最適化して随分良くなってきたが、まだ矛盾・不明瞭・非効率が残る」。**歪みの実例はCoordinatorが運用中に気づいた時点で書き溜める**(置き場は本行) |
| **monnieのLoki `/ready` が503を返し続ける** | 2026-12-20のAlloy配備で判明。Lokiの取り込み・flushは正常で、warning以上のログも無い。理由は応答本文にあるが、AIの調査手段(`monnie-investigate`)はHTTPの本文を読めないため未確認。調べるには、Lokiの `/ready` の本文を読む手段を足す(EXEC-053)。Alloyの配備の事前確認は `/ready` を使わない形へ替えた | `docs/ai/reviews/alloy_loki_arrival_check/2026-12-20_001_plan.md` 追補 |
| **Alloy Phase 3(Lokiのログから不調の予兆をアラートする)** | 2026-07-20に**意図的に保留**した。閾値(error/warningの急増など)を先に決め打ちすると誤検知が多いため、ログを溜めて分布とノイズを見てから閾値を設計する。**着手するときは最初に「データは溜まったか」を確かめる**。**AIがPrometheusを読み取る手段(`monnie-investigate`の語彙など)も、着手時に用意する**(`docs/ai/context/operations/grafana-alerting-tuning.md` 手順1。Yoshinobuの手作業で埋めない、EXEC-053)。Lokiのデータは2026-07-26に一度消去しているので、溜まっているのはそれ以降の分である | 要求仕様 `docs/ai/reviews/promtail_to_alloy/2026-07-19_phase3_alerting_requirement.md`、棚卸し `2026-07-19_loki_content_survey.md`、消去の記録 `2026-07-26_031_test_result_loki_data_wipe.md`。status.mdへの記載はYoshinobu了承(2026-09-26) |
