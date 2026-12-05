# Incident: Tester の確認出力に Semaphore の Slack webhook URL が出た

日付: 2026-12-05
状態: 解決済み
対象: ansy の Semaphore(`/etc/semaphore/config.json`)/ Tester の確認手順(`docs/ai/reviews/semaphore_upgrade_2_20/`)
種別: セキュリティ事故
原因分類: #運用考慮ミス

## 症状

Semaphore 2.20 版上げの ansy 検証(R3d: 本番への通知の抑止の確認)で、Tester(Claude Code subagent)が ansy の `config.json` を確認した。伏せ字の対象に `slack_url` が含まれておらず、Slack の incoming webhook URL の実値が Tester のツール出力(対話の transcript)に出た。成果物ファイルと repo には書かれていない。

Yoshinobu が照合したところ、ansy と quory の `slack_url` は同じ値で、本番の通知に使っている webhook だった。紐づく channel は `#semaphore`(Semaphore 自身の alert 用。playbook の通知先 `#alerts` / `#patches` / `#info` とは別)。

## 原因

R3d が確かめたかったのは通知が送られうるかどうか(`slack_alert` / `email_alert` の真偽と alert 設定)であり、`slack_url` の実値は要らなかった。Tester は `config.json` を、秘密を含みそうなキーを名前で伏せる形で出力したが、`slack_url` はその対象に入っていなかった(Tester の報告)。**要る項目だけを取り出すのではなく、全体を出してから要らないものを伏せる形だったため、伏せる側の列挙漏れがそのまま露出になった。** 依頼文(Coordinator)も R3d の確認対象を「通知経路の設定」とだけ書き、取り出す項目を絞っていなかった。

同じ型の前例: `2026-08-06_slack-token-leak-via-environ-dump.md`(目的の言えない全体出力)。

## 修正内容

- 2026-12-05、Yoshinobu が `#semaphore` 向けの webhook を新たに作り、quory と ansy の `/etc/semaphore/config.json` の `slack_url` を置き換えた。quory は Yoshinobu が、ansy は Coordinator が Semaphore を再起動した(quory 08:41 JST、定期ジョブの無い時間帯)。
- 新しい URL で `#semaphore` へ届くことを確かめたうえで、Yoshinobu が旧 webhook を Slack で削除した(失効)。
- 旧 URL は、版上げ role の退避(`/var/backups/semaphore-upgrade`)と NAS へ日次で退避している `config.json` に残るが、失効済みのため消さない。
- 旧 URL を持つ他のファイルの洗い出し(`grep -rlF`)は、旧 URL を照合に使う前に削除したため行えていない。`#semaphore` 専用の webhook で、playbook の通知(`slack_webhook_*`、別 channel)とは別物であり、失効によって残りの写しも無害になっている。

## 確認方法

- ansy: `config.json` の `slack_url` から読んだ URL へテスト文を送り HTTP 200、`#semaphore` に着信(Yoshinobu 確認)。URL の値は表示していない。
- quory / ansy とも `semaphore.service` は active(quory は dispatch の `status`、ansy は `systemctl is-active` と `/api/ping` 200)。

