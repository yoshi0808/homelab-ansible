# Grafana更新後のログ確認 — 誤検知の修正

依頼: 2026-12-29、Yoshinobu「直してpush、再実行まで」(quory側のセッション経由。DEVREQは出さない)。ansyの担当は修正からpushまで。

## 起きたこと(quoryのOperatorの報告による。ansyからは確かめていない)

- ジョブ2477(grafana 13.3.2 → 13.3.4)が、再起動後のログの確認で失敗した。版とDBの確認は通っていた。
- 自動で13.3.2へ戻り、版とDBの確認も通ったが、同じログの確認でまた失敗し、`rollback_failed` になった。Grafanaは13.3.2で動いている。状態の記録は `rollback_started`。
- 13.3.2で当たったのは、`logger=featuremgmt` の `level=info` の起動時の行だけだった。設定名 `provisioningFolderMetadata` と `newPanelQueryErrorsUI` が、`provision` と `error` を含む。13.3.4のログは取れていない。

## 実測(ansy。公式パッケージの13.3.2と13.3.4を、通信できない隔離環境で一般ユーザーが起動)

| 設定 | 出方(2つの版で同じ) |
|---|---|
| 正常 | 直す前の判定に当たるのは、FeatureTogglesの1行だけ。**13.3.4も正常な起動で必ず落ちる** |
| 壊れたdashboard JSON | 起動は続く。`logger=provisioning.dashboard … level=error` |
| datasource / alerting / plugin の誤り | 起動失敗。`logger=provisioning … level=error` と、`logger=backgroundsvcs.managerAdapter … level=error`(本文に `provisioning`) |
| dashboard providerの設定の誤り(YAMLの構文) | 起動失敗。`logger=provisioning.stub … level=warn` と、**levelの無い** `Error: ✗ Failed to create provisioner: …` |
| dashboard providerの設定の誤り(type) | 起動失敗。levelの無い `Error: ✗ …` だけ |

- `logger=` と `t=` と `level=` の順は一定しない。`t=… level=info caller=… logger=…` の行もある。
- ソース(13.3.4)では、dashboardの置き場所が無いときの `Failed to provision config` が `level=warn` で出て、起動は続く。folder APIの一時的な不通は `level=warn` で `…; retrying` と出て、やり直しても駄目なら `level=error` が出る。
- HTTPの受付はprovisioningの完了を待って始まる。版とDBの確認が通った時点で、起動時のprovisioningの結果はログに出ている。

したがって、`level=error` だけを見る形は、warnとlevelの無い行を見逃す。

## 直し方の要件

1. 今の判定(同じ行に `provision` と `error` か `fatal`)を土台に、次の行だけを外す。ほかは今のまま落とす。
   - 重大度が `debug` か `info` だけの行。1行に別の重大度が重なっていれば外さない。
   - `level=warn` で、やり直し中と書かれた行(`; retrying`)。
2. 判定は1か所に置き、`monnie_package_update` と `grafana_provisioning` の両方が使う。
3. 落ちたとき、当たった行の件数・logger名・levelだけを、ジョブの出力と通知に出す。ログの本文は出さない。前進の確認と戻しの確認の両方の分を残す。

## 実装

- 判定は新しい共有role `common_grafana_log_check` に置き、`monnie_package_update` と `grafana_provisioning` が使う。重大度で外すのは、`msg=` を持つ構造化された行だけとした。levelの無い失敗の本文に `level=info` が混じっても外れない。引用符が崩れて読めない行も外さない。
- 当たった行の件数・logger名・levelを、失敗したtask、roleの最終の失敗メッセージ、通知、週次の理由の欄に出す。新しい版の確認と戻しの確認を分けて残す。全部0件なら通知に行を足さない。logger名は識別子の形のものだけを出す。
- 実装はCodex。差し戻し1回(想定外のlogger名を隠していた、0件でも通知に出ていた)。

## 確かめたこと(ansy)

- 実際のログ15本: 正常な起動2本と、13.3.2のデータを13.3.4で起動した1本は0件。壊した設定の12本はすべて検出。
- 直す前の判定は、FeatureTogglesの行で落ちる(2つのroleとも)。
- 更新の試験81件、週次30件、判定・問い合わせ・カタログの試験に合格。syntax-check合格。
- 差分レビュー(Claude、fresh context)はApprove。Minor 1件(levelの無い失敗の本文に `level=info` があると外れる)はCoordinatorが直し、試験を足して流し直した。再レビューはしていない。

確かめていないこと: monnieの実物の設定・プラグイン・DBでの13.3.4の起動ログ。`grafana_provisioning` のplaybookを通しで流すこと。

ほかの製品の確認: loki / alloy / unpoller / prometheus の更新の確認は、ログの語で合否を決めていない。`roles/alloy` の設定の配備は、固定の失敗文と `component…(unhealthy|failed)` で見ており、重大度は見ていない。誤検知の報告は無く、今回は変えていない。

## `rollback_started` の片付けと、もう一度の適用

`rollback`(grafana)を1回、続けて `update`(grafana 13.3.4)で進められる。試験 `journal_recovery` が、確認の失敗で `rollback_started` に止まった状態から同じ順で `verified` まで通る。

- 自動の戻しは退避したdebとDBを読むだけで、消さない。もう一度戻すときも、ハッシュを照合してから使う。
- 入っている版と戻す版が同じでも通る。aptは「すでに最新」で終わる(ansyで、入っているjqの同じ版のdebを `apt-get -s` に渡して確認)。
- **戻すと、GrafanaのDBは、ジョブ2477がGrafanaを止めた時点の中身になる。** 自動の戻しのあとに画面で変えたものは消える。直前のDBは `before-rollback-*/grafana.db` に残るが、次の `update` がaptの前に古い退避をまとめて消す。
- `rolled_back` になるまで、grafanaの `update` は断られる。週次もgrafanaで止まる。

手順: (1) quoryのrepoにこの修正が届いたことを確かめる。(2) 自動の戻しのあとに画面で変えたものが無いかをYoshinobuに確かめる。あれば止める。(3) rollbackを1回流し、`rolled_back` と版を確かめる。(4) 13.3.4を適用し、`verified` を確かめる。(5) ダッシュボードを1枚開く。(3)か(4)が落ちたら繰り返さず、出力の `Grafana provisioning:` の行を見る。
