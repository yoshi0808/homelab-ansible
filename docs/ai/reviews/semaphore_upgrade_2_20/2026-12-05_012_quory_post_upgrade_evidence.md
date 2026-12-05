# quory 版上げ後の証拠(R6、2026-12-05)

状態: 証拠(Coordinator が取得。状態を変えない確認)。判定は Tester が行う(R6 の表)。

## detached 処理の結果(機械判定)

Slack `#patches` の結果通知(Yoshinobu が会話へ貼付):

- 結果: 成功(版上げ)。変更バージョン 2.19.12 → 2.20.23、エディション community → community
- 時刻: 2026-12-05T13:30:18+09:00
- 退避先: `/var/backups/semaphore-upgrade/20261205T132921+0900-from-2.19.12`

detached 処理は成功の通知の前に、版・binary sha256・journal・DB 件数・consumer identity の `template-list` のキー集合を照合する(requirement 2.2 末行)。版上げ直前の `--check` は `action: would_apply`、`reading_path_check: passed`、`running_jobs: 0`、current `2.19.12`、target `2.20.23-community`、quory の checkout は `778f4bb`(Yoshinobu の端末出力)。

## サービス

`ssh quory-investigate status`: `semaphore.service` active (running) since 2026-12-05 13:29:42 JST。

## guest token の可視性(`_011` の直前集合との照合)

手段: `ssh quory-investigate semaphore-query <query> <n>`(13:31〜 JST)。

| 対象 | 直前(`_011`) | 版上げ後 | 照合 |
|---|---|---|---|
| template | 59件 | 59件。id: 1,2,3,4,5,6,7,8,9,10,11,12,14,15,16,17,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47,48,49,50,51,52,53,54,55,56,57,58,59,60,61 | id 集合が一致 |
| schedule | 26件 | 26件。id: 1,2,3,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27 | id 集合が一致 |
| task | id 2090〜2132(43件) | 43件。2133 は not found(版上げ後に新しい task はまだ無い) | `task-time` の出力が 43件とも文字列一致(`diff` 差分なし) |

その他のクエリ: `recent-failed 200` は rc 0・3行、`running 200` は rc 0・0行。

**2089 以前の task は未確認。**

## token の持ち主の role(版上げ後の UI、Yoshinobu がスクリーンショットを貼付)

- project チーム: yoshi=Owner、codex-readonly / coordinator-readonly / semaphore-query=Guest。`_007` の版上げ前と同じ。
- システムのユーザー: 管理者は yoshi のみ(アラートも yoshi のみ)。codex-readonly / coordinator-readonly / semaphore-query は管理者・アラート・外部とも無し。`_007` と同じ。
- yoshi の API トークン: `quory`(2026-08-04 作成、期限なし、Active)の1本のみ。`_007` と同じ。

## まだ取れていないもの

- 版上げ後の最初の定期ジョブ群の成否(次の Semaphore 定期ジョブは 2026-12-06 00:05 以降)
- 版上げ後に最初に生じた失敗ジョブの bundle 生成(失敗ジョブが出るまで持ち越し)
