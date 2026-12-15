# Incident: incident-capture collector が exit 2 で2回失敗した(status.mdでは解決済みとされていた失敗モード)

日付: 2026-09-01
状態: 解決済み
対象: `homelab-incident-capture.service`(quory、`roles/incident_capture`、`incident-capture-collector.py`)
種別: 動作不具合
原因分類: #運用考慮ミス

## 症状

2026-09-01、`quory` の `homelab-incident-capture.service` が2回失敗した。

| 時刻(JST) | 終了コード | 所要 |
|---|---|---|
| 05:55:11 | `status=2/INVALIDARGUMENT` | 約8秒(05:55:03 起動) |
| 06:10:12 | 同上 | — |

- `EXIT_COLLECTION_ERRORS = 2`(`incident-capture-collector.py:109`)。**クラッシュではなく「収集ステップの一部が失敗した」という設計された信号**である。内部エラーは `EXIT_INTERNAL_ERROR = 3` で別扱い
- **継続していない。** 5分間隔のtimerだが失敗は2回のみで、間隔も連続tickではない(15分空き)。同日17:30の実行は `status=0/SUCCESS`
- **新しいバンドルは作られていない。** `bundle-list` の最新は `semaphore-802`(2026-08-22)
- 直前の05:50に Semaphore task 915(`SAFE: Time sync check`)が起動している。関連は**未確認**

## この記録を起こした理由

**`docs/ai/status.md` は、同じ失敗モード(`status=2` で5分ごとに失敗し続ける)を「配備を境に緑になった」と記録している**(一次調査の先読み経路の案件、2026-08-19の配備)。同じ終了コードが再発したのか、別要因で同じコードが出たのかは判明していない。

## 発見の経緯(この経緯自体が知見)

**定期的に見る仕組みが無いため、偶然見つかった。**

Yoshinobu提起(同日)「monnieのLokiにwarning/errorが溜まっているが誰も見ていない」を受けて `loki-errors` 語彙を追加し(`docs/ai/reviews/loki_investigate_vocabulary/`)、**配備後の受入検証で初回に実行した24時間分の結果に含まれていた。**

- syslog系統の検知は `docs/ai/policies/log_observability_policy.md` §4 が「未実装。蓄積内容の事後参照に留まる」と明示しており、**設計どおり誰も気づかない状態だった**
- syslog週次ダイジェスト(`docs/ai/reviews/syslog_weekly_digest/`)が保留中であり、**本件はその必要性の実例である**

## 原因

**判明した**(quory側Operatorへの調査依頼 `req-20260901T174604+0900-66c1523d12020082` の回答、2026-09-01)。

**Semaphoreジョブの失敗とは無関係だった。** 当日Semaphoreジョブは1件も失敗していない(Yoshinobu指摘)。この指摘が切り分けの決め手になった。

`_runs/` に両周期のrun reportが残っており、次が読み取られた。

| 周期 | run report | global `collection_errors` | 個別(bundle)の `collection_errors` |
|---|---|---|---|
| 05:55:10 | `run-1788209710.json` | **空** | spool record(`Time sync check (per-host NTP self-report)`)に相関するSemaphore jobが無く、**host `quory` 向けの named investigate operation が利用できない** |
| 06:10:11 | `run-1788210611.json` | **空** | spool record(`Send recovery probe notification`)に相関するSemaphore jobが無く、**host `localhost` 向けの named investigate operation が利用できない** |

**collectorはbundle個別の `collection_errors` でも exit 2 にする。** global が空であることから、Semaphoreへの問い合わせ(`semaphore_query_ok`)は成功していたと判断される — ただし**これは実装からの推定で、直接の記録値ではない**(下記「未確認」)。

したがって失敗の連鎖はこうである。

1. spool にレコードが入る(Semaphoreジョブの失敗を伴わない経路)
2. collector が相関するSemaphore jobを探すが、見つからない
3. 対象host(`quory` / `localhost`)向けの named investigate operation を試みるが、**利用できない**
4. これが個別 `collection_errors` に記録され、exit 2 になる

**断続的だった理由もこれで説明が付く** — 常時発生するのではなく、**相関するジョブを持たないspool recordが到着したときだけ**起きる。当日はその条件が2回成立した。

**2026-08-19の配備で解消したとされる事象とは別物である。** あちらは先読みディレクトリのtraverse不足で5分ごとに継続的に失敗していた。今回は断続的で、原因も別。**終了コードが同じ `2` であるために同一に見えていた。**

## この事象から見えた設計上の論点(未決)

- **`_runs/` の run report は `semaphore_query_ok` を保存していない。** 終了コードを決める3つの要素のうち1つが記録に残らないため、事後に直接確認できない
- **`quory` / `localhost` 向けの named investigate operation が無い。** collectorがこれらのhostを調査しようとする経路が存在するのに、対応する手段が用意されていない
- **exit 2 が「収集の一部が失敗した」と「捕捉すべき異常があった」を区別しない。** 今回のように「捕捉対象は無いが収集に失敗した」場合も同じコードになる

## 修正内容

**「動作」は直していない。直したのは「読めなさ」である**(2026-09-02、commit `58ea1e3`、案件記録 `docs/ai/reviews/incident_capture_journal_legibility/`)。

当初は「設計された情報が失敗として出る」ことを直す方向で検討したが、**精査の過程で見立てが2回変わった**。

1. 初見: 既知Incident(2026-08-19に解消)の再発だと疑った → **別物だった**
2. 次: 「設計された情報を exit 0 にすればよい」と考えた → **誤り。** その裏には `pve1` 到達不能という**本物の観測**があり、緑にすると通知が出た事実まで消える
3. 確定: **`pve1` に到達できた日には一度も発生していない**(8/25〜8/28、8/31を実測)。系は壊れていない

**最終的な判断基準はYoshinobuが示した「Lokiで見たときに誤認するかどうか」である。** これで問題の所在が確定した — **説明は到達不能な場所にしか無く、読める場所には「失敗した」としか出ていなかった。**

対処は、`collection_errors` を伴って終了する周期に、その要約を journal へ出すこと。`<4>` prefix を付けて **warning** として出すため、Grafanaの既定フィルタ(`['warning','error']`)で失敗行と同じ画面に並ぶ。**終了コード・記録先・通知条件・ADR-003の設計はいずれも変更していない。**

## 確認方法

- **配備物とrepoのhash一致**を確認済み(2026-09-02、`deployed-hash incident-capture-collector`)
- **正常周期でjournalを汚さないこと**を実機で確認済み(配備後30分・6周期で余計な出力ゼロ)
- **異常周期で `level="warning"` として Loki に入ること**を確認済み(2026-09-05)。同日08:00・08:05の周期で、要約行と `[1]` `[2]` の内訳行がいずれも warning として着信していた(`loki-window ubuntu-nodes 2026-09-05T07:58 10m warning`)。`Failed with result 'exit-code'` と同じ画面に並ぶという意図どおりの形である

## 再発について

**この事象自体は再発する。** 相関するSemaphore jobを持たないspool recordが到着するたびに同じ条件が成立する(`pve1` の計画停止など)。**それは正常動作であり、抑止しない。** 再発したときに**誤認しない**ことが今回の対処である。

## 参照

- 調査依頼: OPREQ `req-20260901T174604+0900-66c1523d12020082` / 回答 OPRES `req-20260901T175504+0900-4842eb3295282a21`
- 発見の経路: `docs/ai/reviews/loki_investigate_vocabulary/`(`loki-errors` の受入検証で偶然検出した)

## 未確認

- 05:50のSemaphore task 915(`SAFE: Time sync check`)との因果関係は未確認。時刻が近いだけで、確かめていない
- `semaphore_query_ok` の値は実装からの推定であり、直接確認できていない(run reportが保存しないため)
- **spool record がSemaphore jobへ相関しなかった理由**は、今回の依頼範囲では調べていない

## 再発(2026-10-03、捕捉)

**状態: 原因判明・修正済み(未配備)。** 上の2026-09-01分の結論は変えない。通知元は7件すべてスナップショット手順の登録外(localhost / quory / ansy)だった(OPRES `req-20261003T163124+0900-941d459370e9135f`)。登録外ホストを収集エラーにしない修正を `docs/ai/reviews/incident_capture_unregistered_host/` で行った。

2026-10-03 10:30:04、`homelab-incident-capture.service` が `status=2/INVALIDARGUMENT` で失敗した。collectorのjournal(Lokiで確認): `exiting with 2 collection_errors this cycle (run: 0, bundles: 2)`、2件とも `no named investigate operations available for a spool-correlated host (host name omitted — untrusted, IC-016)`(spool `spool-1790990851-…` = 10:27:31、`spool-1790990984-…` = 10:29:44)。当日の失敗Semaphoreジョブは無い(`semaphore-query recent-failed`)。

時刻はubuntu月次full-upgradeの手動apply(#1334 monnie、#1335 quory)の終了通知と重なる。`incident_capture_failure_snapshot_ops` に登録があるのは authy / monnie / pve1 / pve2 だけで、quory / ansy は無い(`roles/incident_capture/defaults/main.yml`)。2026-09-23の修正(`docs/ai/reviews/incident_capture_exit_semantics/`)は「相関先が無い info / warning を収集エラーに数えない」部分で、**通知元ホストのsnapshotを取る段で登録の無いホストに当たる経路は対象外だった**。

quoryの再起動(10:31)で失敗状態は消えた。対応は `docs/ai/status.md` のNextで扱う。

同日の全件(quoryの `journal-unit homelab-incident-capture.service 12h` と、Semaphore APIの各jobの `node` / 開始・終了時刻の突合。ホスト名はjournalに出ないため、spool IDのepochと時刻で対応づけた):

| 収集 | spool(JST) | 時刻が重なるjob | 理由 |
|---|---|---|---|
| 06:30 `status=2`(3件) | 06:28:22 / 06:29:43 | #1332 Proxmox patch weekly full(06:00〜06:29) | 06:28:22は「相関するSemaphore jobなし」と「named investigate operationsなし」の2件。06:29:43は後者 |
| 07:00 `status=2` | 06:59:08 | なし | named investigate operationsなし |
| 10:30 `status=2` | 10:27:31 / 10:29:44 | #1335 quory apply(10:27〜10:29) | 同上 |
| 10:35 `status=2`(quory再起動後) | 10:32:14 | なし(#1335終了後) | 同上 |
| 16:05 `status=2` | 16:01:24 | #1338 ansy apply(16:01〜16:02) | 同上 |

#1334 monnie(〜10:24)と #1337 authy(〜15:58)のあとの収集(07:00〜10:30の間、16:00)は成功しており、登録のあるホストのapplyでは失敗していない。ubuntu applyだけでなく、Proxmoxパッチ時間帯にも同じ理由で失敗している。


## 再発(2026-12-14確認、worktree-sync由来)— 抑止する

**状態: 原因判明・修正済み(2026-12-15)。** quory の Operator が 2026-12-14 に journal で確認した。`homelab-incident-capture.service` の Failed は 2026-11-01 以降45件で、うち44件が `no correlated Semaphore job found for a spool record` だった。全件、直前5分以内に worktree-sync の失敗がある(例: 12-13 13:32 の失敗 → spool `1797136321` → 13:35 の収集で Failed)。

経路: `worktree-sync.sh` → `playbooks/worktree_sync_notify.yml` → `roles/common_slack/tasks/notify.yml` → `capture.yml` が `slack_status=error` の spool を書く。worktree-sync は Semaphore ジョブではないので相関先が無い。2026-09-23 の修正(`docs/ai/reviews/incident_capture_exit_semantics/`)が許容したのは相関先の無い info / warning だけで、error は `collection_errors` に数えられ exit 2 になる。

対処(Yoshinobu決定「worktree-syncだけ記録しない」): `worktree_sync_notify.yml` が `capture_skip: true` を渡し、`capture.yml` はそのとき spool を書かない(Policy IC-008 の例外、ADR-004 (c) 2026-12-15 補足)。収集器の判定と、他の通知経路の捕捉は変えていない。

**上の2026-09-01の「抑止しない」との関係:** 9月に抑止しないとしたのは、相関先を持ちうる通知(`pve1` の計画停止など、Semaphore ジョブ由来の通知)が**たまたま**相関しなかった場合である。そこで止めると本物の障害記録を捨てうる。worktree-sync はそもそも Semaphore ジョブを持たないため**一度も相関できず**、記録は収集器を必ず失敗させるだけだった。しかも通知そのものが #alerts に出ている。抑止するのはこの経路だけで、9月の結論は変えない。
