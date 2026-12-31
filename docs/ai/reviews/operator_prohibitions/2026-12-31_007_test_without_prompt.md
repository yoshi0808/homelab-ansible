# 試験を確認画面なしで動かす(EXEC-060の改訂)

2026-12-31 / Coordinator。Yoshinobuの決定(2026-12-31)。理由と失うものはADR-020「operator-runtime の変え方」にある。

## 変えたもの

- `execution_boundary_policy.md` EXEC-060: 試験の項目を決まった文面にした。sudoの項と「確認なしで行ってよいもの」の一覧を合わせた。EXEC-065にEXEC-060への参照を足した。
- ADR-020と `docs/ai/roles/operator.md`: 同じ項目を揃えた。

隔離のスクリプト、ジョブ、operator-runtimeは変えていない。Operatorの権限の設定は、別の確認を受けて変える。それまでは確認画面が出る。

## レビュー: Approve

実装とは別の文脈のReviewerが見た。CriticalとMajorは無い。

| 重大度 | 指摘 | 対応 |
|---|---|---|
| Minor | EXEC-065の「登録していないsudoは確認画面を通す」に、EXEC-060への参照が無い | 足した |
| 提案 | `operator.md` で、隔離が効かないときの扱いが重複している | 削った |
| 提案 | Policyから「commitを取り出したものを動かす」が無くなった | 決まった文面のままとした。ADR-020と `operator.md` には残る |
