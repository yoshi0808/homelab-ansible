# 現在地(status)

状態: **正本**(2026-07-27新設)

このファイルは「**今どこにいて、何を待っているか**」の正本である。規範(どう振る舞うか)はここに書かない。対話セッションは `/clear` のたびに文脈を失うが、このファイルとgitの現物があれば現在地を復元できる状態を保つ。

## このファイルの規律

1. **完了したら行を消す。履歴を残そうとしない。** 履歴は `git log` が持つ。
2. **値を二重に持たない。** 他に正本があるものは参照だけ書く。

## Now(進行中)

**Semaphore 2.20.23(`docs/ai/reviews/semaphore_upgrade_2_20/`): ansy・quory とも版上げ済み、観測待ち**。2026-12-05。最初の定期ジョブ群は 2026-12-06 に9件とも成功した(`_013`)。残りは、版上げ後に最初に生じた失敗ジョブで障害捕捉の bundle が作られることの観測だけで、失敗が出るまで持ち越す。Coordinator が dispatch(`bundle-list` / `bundle-show`)で証拠を取り、揃ったら Tester の判定を経て Auditor で閉じる(requirement R6 の表)。

**incident-inspect の codex モデルを `gpt-6.1-sol` へ上書き中**(`docs/ai/reviews/codex_model_override/2026-12-21_005_acceptance.md`)。2026-12-21から、Yoshinobuの判断。戻したら(IC-045)この行を消す。recovery-exec は既定のまま。

## Next(着手候補) — 工程・体制

| 項目 | 内容 | 根拠 |
|---|---|---|
| **Policy監査の実装側の案件** | 2026-09-26の監査で、実装がPolicyより危ない側・足りない側にずれていたもの。実装を直す案件2〜5(Proxmoxパッチの判定と停止 / 障害捕捉の書き込み / ubuntu系 / 小粒の束)。急がない | `docs/ai/reviews/playbook_catalog_policy_audit/2026-09-26_005_summary.md` |
| **`docs/ai/roles/` 5本のプロンプト最適化(継続案件)** | Coordinator / Implementer / Reviewer / Tester / Auditorの各Role文書を、**実際に運用してみて出てきた歪みを持ち寄って協議しながら**直し続ける。対象は①**やること・やらないことの衝突**②**何を言われているのか読み取れない箇所**③**細かく指示するよりAIに任せた方が結果が良い箇所**の3クラス。一度に全部やる案件ではなく、気づいたものを溜めて定期的に議論する形を採る | Yoshinobu表明(2026-08-01)「ある程度最適化して随分良くなってきたが、まだ矛盾・不明瞭・非効率が残る」。**歪みの実例はCoordinatorが運用中に気づいた時点で書き溜める**(置き場は本行) |
| **monnieのLoki `/ready` が503を返し続ける** | 2026-12-20のAlloy配備で判明。Lokiの取り込み・flushは正常で、warning以上のログも無い。理由は応答本文にあるが、AIの調査手段(`monnie-investigate`)はHTTPの本文を読めないため未確認。調べるには、Lokiの `/ready` の本文を読む手段を足す(EXEC-053)。Alloyの配備の事前確認は `/ready` を使わない形へ替えた | `docs/ai/reviews/alloy_loki_arrival_check/2026-12-20_001_plan.md` 追補 |
| **Alloy Phase 3(Lokiのログから不調の予兆をアラートする)** | 2026-07-20に**意図的に保留**した。閾値(error/warningの急増など)を先に決め打ちすると誤検知が多いため、ログを溜めて分布とノイズを見てから閾値を設計する。**着手するときは最初に「データは溜まったか」を確かめる**。**AIがPrometheusを読み取る手段(`monnie-investigate`の語彙など)も、着手時に用意する**(`docs/ai/context/operations/grafana-alerting-tuning.md` 手順1。Yoshinobuの手作業で埋めない、EXEC-053)。Lokiのデータは2026-07-26に一度消去しているので、溜まっているのはそれ以降の分である | 要求仕様 `docs/ai/reviews/promtail_to_alloy/2026-07-19_phase3_alerting_requirement.md`、棚卸し `2026-07-19_loki_content_survey.md`、消去の記録 `2026-07-26_031_test_result_loki_data_wipe.md`。status.mdへの記載はYoshinobu了承(2026-09-26) |
