# 差分レビュー: 事前確認のquery_range化(Reviewer subagent、2026-12-20)

経緯: `79b12d8` の本番1回目の配備が、事前確認でLokiの `/ready` が503を返して止まった(何も変えていない)。計画 `_001` 追補(Yoshinobu承認)に従い、事前確認を `query_range` へ替えた。

判定: blockingなし、non-blocking 3件。

確認した手段(Reviewerの報告から): 差分・`loki_preflight.yml`・`test_preflight.py`・追補の通読、`grep -rn alloy_loki_ready_url|loki_ready`(repo全体、残りは「無いこと」の検査と過去の記録だけ)、`run-tests.py`・`test_preflight.py` の再実行(PASS)。

結論: 追補どおり(selector、直近60秒、`limit=1`、HTTP 200かつ `status: success`、行の有無は問わない、最初の変更より前・切り替えblockの外、check modeでも流れる)。`failed_when` はHTTP失敗・非JSON・mappingでないJSONを例外でなく失敗として扱う(本体taskを通すテストで7ケース確認)。

| # | 指摘 | 処置 |
|---|---|---|
| 1 | テストのHTTPハンドラが事前確認を `limit=1` で見分けているのが暗黙 | 採る。コメントを足した(Coordinator) |
| 2 | `test_preflight.py`・`test_static.py` は `run-tests.py` から呼ばれない | 変えない。各テストは個別に実行する形で、Coordinatorがすべて個別に流した |
| 3 | `date +%s` を管理対象ホストで取る | 変えない。Lokiは同じホスト(`localhost:3100`)で時計は1つ |

検証(Coordinatorがansyで実行): `run-tests.py` 全件PASS(事前確認6ケースを含む)、`test_recovery.py`・`test_positions.py`・`test_static.py`・`test_removal.py`・`test_preflight.py` OK。

`/ready` が503を返し続ける原因は本案件の範囲外とし、`docs/ai/status.md` へ観測事項として足した。
