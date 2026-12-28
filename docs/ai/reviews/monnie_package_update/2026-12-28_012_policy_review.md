# 規範レビュー: Policy文面の起草(UV-096〜UV-098ほか、EXEC-060)

2026-12-28 (JST)、Reviewer(sonnet subagent、document-norm-reviewの観点)。対象は未stageだった `docs/ai/policies/ubuntu_vm_patch_policy.md` と `execution_boundary_policy.md` の差分。文面はYoshinobuの承認前。

## 1回目: Request Changes

| # | 指摘 | 対応 |
|---|---|---|
| 1 | 表のSemaphore行が「週次で自動」と読め、ADR-021(承認のあとOperatorが起動)と食い違う。週次のjobはSemaphoreを当てない | 表から外した。Semaphoreの同じメジャー内の自動化は別案件 `semaphore_upgrade_weekly_auto` で扱う |
| 2 | UV-098が存在しないADRとwrapperを前提に「Operatorが起動する」と書いている | 「承認する前に当てない。起動の経路はEXEC-060に従う」だけにした |
| 3 | UniFiダッシュボード行の正本欄が実在しない規定を指す | 表から外し、1文にした |
| 4〜7 | UV-035、UV-019、UV-085の表、UV-002、UV-028が旧前提のまま | 改めた |
| 8 | EXEC-060の「有効にすること」が実装(既存scheduleのactiveは観測値を保つ)より広い | 絞った |
| 9 | 変更履歴の並び | 直した |
| 10 | Grafanaの例外の理由(前例)を本文に置いている | 変更履歴へ移し、判断軸の1文だけ本文に残した |
| 11・12 | 決定に無い2文(週次の製品も月次に残る、承認材料にリリースノートの要約を添える) | 削った |
| 13 | UV-097は計画11.9(2)の段階途中の再確認を落としている | Policyには書かない(実装の細部) |
| 14 | 週次jobの実行基盤と時刻をOperations Contextへ置く作業が未着手 | 後続として報告する |

## 2回目: Approve

blockingなし。Minor / Suggestion 4件(変更履歴の位置、EXEC-060の「activeの値で作られる」はcanonicalな接続先でだけ成り立つ、UV-086の「Semaphoreは関与しない」の限定、UV-002の「次の範囲に限定する」との整合)は、すべて文面に反映した。
