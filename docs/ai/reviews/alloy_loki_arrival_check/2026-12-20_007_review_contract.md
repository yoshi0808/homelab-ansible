# 差分レビュー: Alloyの起動契約を新旧両方へ(Reviewer subagent、2026-12-20)

経緯: `2838ca1` の本番配備(Semaphoreタスク2329)が、既存の契約assertで止まった。上流Alloy 1.22.0のdeb unitがwrapper起動へ変わったため。計画 `_001` 追補2(Yoshinobu承認)に従って直した。

判定: **Approve**(blocking 0、non-blocking 5)。

確認した手段(Reviewerの報告から): 差分・`test_service_contract.py`・`tasks/main.yml` の該当範囲・追補2の通読、`ExecStart` 抽出の正規表現のlocalhostでの実測、テスト7ケースの再実行(PASS)。

結論: 直接起動の判定は従来より厳格(`exec_path == alloy_binary_path` で絞る)。wrapper側の条件は上流wrapperの本文で成り立ち、別binary・storage.pathの欠落で失敗する。check modeの未導入時は同じ `when` で一括skip。`alloy.default.j2` のコメント変更で配備時にAlloyは1回再起動し、到達確認はその後に走る。

| # | 指摘 | 処置 |
|---|---|---|
| M1 | `(\S+)` は空の `ExecStart=`(リセット)を拾わず、直前の値で誤成功しうる | 採る。`(\S*)` に改め、最後が空なら不一致で失敗する形にした(Coordinator、1文字の変更)。テスト再実行PASS |
| M2 | unit/drop-inの `Environment=ALLOY_BIN=` 等は検査外 | 採らない。手でdrop-inを足した場合だけの話で、上流debには無い |
| M3 | OTel否定は今のtemplateでは常に真 | 意図どおり(templateへの将来の混入に対する歯止め) |
| M4 | wrapperが欠落しているとslurpの素のエラーで止まる | 採らない。止まる側に倒れており、配備は失敗する |
| T1 | OTel有効・`"$CONFIG_FILE"` 欠落・ExecStartの接頭辞/複数/空の失敗側fixtureが無い | 採らない。今回の修正の回帰検出に要るのは7ケースで足りる。次にこの判定を触るときに足す |

未確認: 上流タグの実ファイルとmonnieの実物の一致、Semaphore上の `role_path`。本番の配備で確かめる。
