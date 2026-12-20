# 現在地(status)

状態: **正本**(2026-07-27新設)

このファイルは「**今どこにいて、何を待っているか**」の正本である。規範(どう振る舞うか)はここに書かない。対話セッションは `/clear` のたびに文脈を失うが、このファイルとgitの現物があれば現在地を復元できる状態を保つ。

## このファイルの規律

1. **完了したら行を消す。履歴を残そうとしない。** 履歴は `git log` が持つ。
2. **値を二重に持たない。** 他に正本があるものは参照だけ書く。

## Now(進行中)

**Semaphore 2.20.23(`docs/ai/reviews/semaphore_upgrade_2_20/`): ansy・quory とも版上げ済み、観測待ち**。2026-12-05。最初の定期ジョブ群は 2026-12-06 に9件とも成功した(`_013`)。残りは、版上げ後に最初に生じた失敗ジョブで障害捕捉の bundle が作られることの観測だけで、失敗が出るまで持ち越す。Coordinator が dispatch(`bundle-list` / `bundle-show`)で証拠を取り、揃ったら Tester の判定を経て Auditor で閉じる(requirement R6 の表)。

## Next(着手候補) — 工程・体制

| 項目 | 内容 | 根拠 |
|---|---|---|
| **Policy監査の実装側の案件** | 2026-09-26の監査で、実装がPolicyより危ない側・足りない側にずれていたもの。実装を直す案件2〜5(Proxmoxパッチの判定と停止 / 障害捕捉の書き込み / ubuntu系 / 小粒の束)と、仕分けCから実装へ回した3件 — ubuntu月次のStatus判定の順序をPolicyの表に合わせる(ubuntu系へ)、Alloy配備でLokiへの到達を確かめる、Semaphoreカタログのtester-gate理由文を参照へ置き換える(小粒の束へ)。急がない | `docs/ai/reviews/playbook_catalog_policy_audit/2026-09-26_005_summary.md`、`docs/ai/reviews/policy_revision_c/` |
| **`docs/ai/roles/` 5本のプロンプト最適化(継続案件)** | Coordinator / Implementer / Reviewer / Tester / Auditorの各Role文書を、**実際に運用してみて出てきた歪みを持ち寄って協議しながら**直し続ける。対象は①**やること・やらないことの衝突**②**何を言われているのか読み取れない箇所**③**細かく指示するよりAIに任せた方が結果が良い箇所**の3クラス。一度に全部やる案件ではなく、気づいたものを溜めて定期的に議論する形を採る | Yoshinobu表明(2026-08-01)「ある程度最適化して随分良くなってきたが、まだ矛盾・不明瞭・非効率が残る」。**歪みの実例はCoordinatorが運用中に気づいた時点で書き溜める**(置き場は本行)<br><br>**実例1(2026-09-14)**: 計画Reviewerが承認の「後ろ」に置かれているため、**Yoshinobuの承認が出た瞬間に実装へ行きたくなり、査読が飛ぶ**。実際この日、dispatch語彙の案件で計画Reviewerを一度も起こさなかった(依頼文の「既存20件」が現物23件と食い違う誤りは、1工程後ろのImplementerが拾った)。2つのゲートは見ているものが違う — Yoshinobuは**やってよいか**、計画Reviewerは**計画として成立しているか**。Yoshinobuがどれだけ丁寧に読んでも後者の誤りは出てこない。**直す方向は「気をつける」ではなく順序** — requirementを書いたら、Yoshinobuへ計画を出すのと**並行に**計画Reviewerへ投げる。直列に足すと承認から着手までが伸び、同じ力がまた働く。Yoshinobu了承のうえ本案件で扱う(2026-09-14) |
| **Alloy Phase 3(Lokiのログから不調の予兆をアラートする)** | 2026-07-20に**意図的に保留**した。閾値(error/warningの急増など)を先に決め打ちすると誤検知が多いため、ログを溜めて分布とノイズを見てから閾値を設計する。**着手するときは最初に「データは溜まったか」を確かめる**。**AIがPrometheusを読み取る手段(`monnie-investigate`の語彙など)も、着手時に用意する**(`docs/ai/context/operations/grafana-alerting-tuning.md` 手順1。Yoshinobuの手作業で埋めない、EXEC-053)。Lokiのデータは2026-07-26に一度消去しているので、溜まっているのはそれ以降の分である | 要求仕様 `docs/ai/reviews/promtail_to_alloy/2026-07-19_phase3_alerting_requirement.md`、棚卸し `2026-07-19_loki_content_survey.md`、消去の記録 `2026-07-26_031_test_result_loki_data_wipe.md`。status.mdへの記載はYoshinobu了承(2026-09-26) |
