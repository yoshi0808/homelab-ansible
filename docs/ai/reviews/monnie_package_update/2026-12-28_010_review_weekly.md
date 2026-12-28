# 差分再レビュー: 次の段(週次)の差し戻し対応

査読: 差分Reviewer(Claude Code subagent、sonnet、fresh context)/ 2026-12-28 (JST)
転記: Coordinator(最終メッセージの要旨。判定と指摘は原文どおり)

## Verdict
**Approve**(non-blocking Minor 2件)。

実行(ansy・ローカルfixtureのみ。実ホストへは接続していない): run-tests.py 72/72、test_weekly.py 26/26、test_weekly_query.py 9/9、test_weekly_catalog.py PASS、test_monnie_package_lock.py OK。実行前後で `git status --short` は同一。

## 解消の確認
008 Major 1(時刻の解釈はProxmoxの行だけ、行形式の検証は全行)、Minor 2(理由の初期化、見送りはskipped、lock案内はlock_released偽のときだけ、日本語固定文)、Minor 3(共有lock操作にbecome)、Minor 6(3.11未満の拡張に依存しない時刻解釈と、通る側の単体試験)、カタログのコメント位置、009の試験の隙間、11.12(active確認に成功したときだけ `failed_before_apply` で続ける)。月次apply.ymlのmonnie以外の経路と、単製品の既定挙動は不変。試験の緩みは無い。

## Minor / Suggestion
1. (Minor)lockを取得できなかった製品(競合、取得時にmonnieへ届かない)も `lock_released=false` のまま残り、まとめに「共有lock…人が消す必要」が出る。届かなかった場合はこちらのlockは存在しない。`test_weekly.py:162` の検査は実装と同じ式でトートロジー。
2. (Minor)再確認失敗でskippedになった後に解放確認が失敗するとoutcomeは `stopped` になるが、理由欄は「前提再確認が通らないため見送りました」のまま。
3. (Suggestion)11.12の実role fixtureはgrafanaだけ。stopを伴わない製品で観測したactiveが前提になる経路(`update.yml:130-143`)の実roleの試験が無い。
4. (記録)008 Minor 4/5はcommit/反映の前にCoordinatorが決める。

## 未確認
実Semaphore APIの履歴、quoryのPython版と旧版での実行、monnieの `/run/lock` の権限とbecomeの実動、実Prometheus role・実aptの週次経路、実Slack、実reconcile。

## Coordinatorの追加確認(2026-12-28)
`scripts/tests/apply_timeout/run-tests.sh` pass=5 fail=0、task_flow 11シナリオOK、`scripts/tests/semaphore_schedules/run-tests.py` OK、`scripts/check-tester-gate.sh` OK(69)、`check-doc-consistency.py` check1〜4 OK、`git diff --check` OK、IPv4 0件、新規23ファイルのansible-lint 0件。
