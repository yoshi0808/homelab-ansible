# 週次更新がmonnieではなくquoryを見ていた — 接続先の修正

依頼: 2026-12-29、Yoshinobu「直してpush、今夜もう1回」(quory側のセッション経由)。ansyの担当は修正からpushまで。流し直しはOperatorが行う。

## 起きたこと(quoryのOperatorの報告による。ansyからは確かめていない)

- ジョブ2480(週次)が、最初の「Require all five services active」で5つともinactiveとなり、何も当てずに止まった。lockを取る前で、monnieに変更は無い。
- 同じコマンドをquoryで流すと同じ結果になる。monnieのサービスは動いていた。
- Slackの通知の「系列外の版」に、古い版が大量に並んだ。

## 原因(ansyで再現)

`playbooks/monitoring_weekly_update.yml` のplayが `connection: local` を持つ。この指定は `delegate_to: monnie` の手順にも引き継がれ、委譲先に `ansible_connection` の指定が無いと、制御側で実行される。inventoryのmonnieには指定が無い。

本番と同じ形のinventoryに、遠隔と分かる印を付ける接続プラグインを既定の接続にして、小さなplaybookで比べた。

| 手順 | playに `connection: local` あり | なし |
|---|---|---|
| `delegate_to: monnie` の手順 | 制御側 | monnie |
| `include_role` の `apply: delegate_to: monnie` のrole、その中のinclude_tasks、入れ子のinclude_role | 制御側 | monnie |
| そのroleの中の `delegate_to: localhost` | 制御側 | 制御側 |
| 委譲の無い手順(inventoryのlocalhostは `ansible_connection: local`) | 制御側 | 制御側 |

週次の試験が見つけられなかったのは、試験のinventoryがmonnieに接続の種類を明示していて、この引き継ぎが起きないためである。

確認が無ければ、共有lock・apt・サービスの再起動・DBの退避まで、quoryに対して実行される作りだった。

## 要件

1. monnieへの手順(サービスの確認、共有lockの取得・確認・解放、apt製品のrole、Prometheusのrole、その中の入れ子、Prometheusのlockの確認)は、すべてmonnieで動く。quoryで動くべき手順(ホスト名、Semaphoreの照会、mute、Slackの通知)は、quoryのまま。単独の `monnie_package_update.yml` と `prometheus_update_check.yml` の動きは変えない。
2. 更新に入る前に、委譲先の実際のホスト名がmonnieであることを、実際に使う委譲の経路(単独の手順と、roleへの `apply`)の両方で確かめる。違えば、lockも取らず何も変えずに止まり、要約で分かる。
3. 試験は、monnieに接続の種類を明示しない形で、制御側とmonnie役を見分ける。直す前のコードで落ちることを示す。
4. 通知の「系列外の版」は、いまの版より新しいものだけを、新しい順に数件と、残りの件数で示す。

## 1回目の差分レビューと、設計の変更

`connection: local` を外し、委譲はそのまま残す形で実装し、レビューにかけた。接続先は正しいが、重い指摘が1件あった。

- 製品のroleの委譲は `ignore_unreachable: true` を持つ。更新中にmonnieへの接続が一時的に切れると、週次だけは止まらずに先へ進む。レビューの再現では、apt installの瞬間に切れて戻ると、aptの結果が分からないままlockが解放された。再起動の瞬間に切れて戻ると、「当てた」と報告された。単独の更新では、切れた時点で止まりlockが残る。
- 前からある作りだが、接続先を直すと実際に起きうる。

そこで、更新のplayの対象をmonnieにする。製品のroleは委譲を使わず、単独の更新と同じ条件で動く。対象がmonnieだけのplayでは、到達できなくなった時点でansibleの実行全体が終わり、後ろのまとめのplayが動かない(実装中に再現)。そのため、localhostを待機役として同じplayに入れ、処理はmonnieだけで行う。接続が切れたらその場で止まり、lockは残り、まとめのplayがそれを報告する。要件に次を足す。

5. 製品の処理中に接続が切れたら、あとで戻っても、その製品の残りの手順・lockの解放・後続の製品へ進まない。要約は1回出て、その製品は「止まった・調査が必要」、後続は「見送り」となり、lockが残っている可能性を書く。「当てた」「新版なし」とは書かない。
6. 系列外の版は、一覧を集めていないときに「なし」と書かない。

要件2の「両方の経路」は、委譲を使わなくなったため、製品の処理と同じ1つの接続での確認になった。

## 実装(Codex)

- 週次playbook: 制御側の確認 → `hosts: monnie:localhost` の製品の処理(monnieだけで実行) → まとめ、の3つのplay。`connection: local`、`delegate_to: monnie`、`ignore_unreachable` は使わない。制御側で動く手順だけを `delegate_to: localhost` にした。
- 見送りの理由を、制御側の前提・ホスト名・サービス・接続切れで分けた。Prometheusの処理で止まったときは、専用lockの場所も書く。
- 通知の「系列外の版」は、現在より新しい版を新しい順に5件までと残りの件数。更新対象の選び方は変えていない。
- `--check` でも、前提の確認が落ちたら失敗で終わる(前は成功で終わった)。Slackは送らない。

## 試験(ansyだけで完結。実ホストには触れていない)

| 試験 | 結果 |
|---|---|
| `run-tests.py`(単独の更新) | 81/81 |
| `test_weekly.py` | 39/39 |
| `test_weekly_real_roles.py`(製品のroleは本物) | 17/17 |
| `test_version_notifications.py` | dpkgとの比較561組、通知10ケース |
| Grafanaログ、Semaphoreの照会、カタログの試験、syntax-check 3本 | 合格 |
| ansible-lint | 既存の16件のみ、新規0 |

- 不具合を戻した形: `connection: local` を足すと、ホスト名の確認で止まる。その確認も外すと、制御側で実行されることを試験が検出する。commit前の元のplaybookでも、同じ検出を1回目の実装のときに確かめた。
- 切断: ホスト名の確認、共有lockの取得、apt install、再起動、Prometheusの途中、共有lockの解放の6か所で、一時と継続の12通り。どれも後続へ進まず、要約が1回出る。

## 2回目の差分レビュー(設計の変更後の全体)

Critical・Majorなし、Approve。Minor 2件(単独の通知で更新前の版が空欄になる経路、要約がPrometheus専用lockに触れない)と、途中で止まったときの理由の文面は直し、試験に足した。この直しは再レビューしていない。

## 途中で止まったときの状態と、流し直し

| 止まった所 | monnieに残りうるもの |
|---|---|
| 前提の確認 | 何も変えていない |
| 共有lockの取得 | 共有lock |
| aptの製品の更新中 | 共有lock、途中の段階の記録。aptが動き続けていることがある。サービスが止まったままのことがある |
| Prometheusの更新中 | 共有lock、専用lock、作業用のフォルダ、バックアップ。入れ替えの途中なら自動では戻らない |
| 共有lockの解放 | 共有lock。更新は済んでいることがある |

- quoryには、期限付きのmuteが残る。
- 共有lockが残っていれば、次の実行は何も変えずに見送る。人が状態を確かめてからlockを消す。
- lockはmonnieの再起動で消える。aptの製品は途中の段階の記録が更新を拒む。Prometheusにはその記録が無く、入れ替えの途中で切れて再起動した場合は、次の実行が不整合に気づかないことがある(前からあるroleの限界)。
- `--limit` で絞って流さない。

## 確かめていないこと

- monnieとquoryの実機での動き。
- Prometheusの適用の後半(退避・ダウンロード・入れ替え・再起動・自動復帰)を、この構成で通すこと。固定の絶対パスを使うため試験では通せず、レビューで読んだだけである。

## ほかのplaybookの調べ(読むだけ)

`connection: local` のplayの中からlocalhost以外へ委譲しているのは、この週次playbookだけだった。`cert_renew.yml` と `cert_renew_quory.yml` のCAの委譲先はlocalhost、`deployment_drift_check.yml` の委譲もlocalhost。localhost以外へ委譲するroleは、`connection: local` を持たないplayから呼ばれている。実行しての確認はしていない。
