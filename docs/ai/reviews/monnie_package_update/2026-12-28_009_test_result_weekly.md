# 試験結果: 次の段(週次)

試験: Tester(Claude Code subagent、sonnet)/ 2026-12-28 (JST)
範囲: ansy上のローカルfixtureと静的検査のみ。実ホストへは接続していない。
転記: Coordinator(最終メッセージの要旨)

## 結論
記録の試験はすべて再現した。**実の `monnie_package_update` roleを週次playbookから呼ぶ3経路が通った。** Blockingは無し。Minor 1件と試験の隙間がある。

## 再実行(記録と一致)
run-tests.py 70/70、test_weekly.py 20/20、test_weekly_catalog.py PASS、test_monnie_package_lock.py 6経路、apply_timeout pass=5 fail=0、test_status_order 8、task_flow 11、catalog系3本、semaphore_schedules 143。

## 実roleでの週次(Prometheusと通知だけスタブ)
| 経路 | 終了コード | 結果 | 共有lock |
|---|---|---|---|
| (a) grafanaに同系列の新版 | 0 | grafana `applied`、他は `no_update` | 解放 |
| (b) grafanaの確認失敗 | 2 | grafana `rolled_back_verified`(旧版でactive)、次の製品へ続く | 解放 |
| (c) grafanaのapt時間切れ | 2 | grafana `stopped`、後続は `skipped`。まとめは失敗のassertの前に出る | **残る**(案内文あり) |
追加: 前回の `apply_started` が残る再実行は拒否されて残りは見送り、前回の `verified` が残る場合は適用される。

## Minor
`weekly_product.yml` の「Initialize product attempt」で `monnie_package_update_weekly_reason` が初期化されず、`skipped` の製品が前の製品の停止理由を持つ。

## 試験が無いもの
Prometheusの自動復帰でPrometheusのlockが残る場合、Prometheusの `upgraded` → `applied` とその他のstatus(track_not_found、track_installed_mismatch、未知)、週次でaptの個別通知が送られないこと、まとめに系列外の版が出ないこと(UV-088)、`skipped` の理由文、11.11(1)の14日の確認(人の手順)。

## 静的検査
syntax-check 2本OK、新規ファイルのlint 0件(既存prometheus_update_checkの15件はgit上未変更)、tester-gate OK(69)、doc-consistency OK、IPv4 0件、diff --check rc=0。
