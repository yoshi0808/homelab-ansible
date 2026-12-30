# 追補: initramfsの再起動ジョブのSlack通知の文を直す

作成: 2026-12-30 / Coordinator

## 何が違っていたか

UV-103とADR-019に「このジョブは、失敗してもSlackへ通知しない」と書いた。playbookに通知の処理が無いことだけを見て書いたもので、Semaphore自身の通知を確かめていなかった。001の決定6の「Slackへ通知せず」も、playbookからの通知を指すものとして読む。

## 事実(2026-12-30に確認)

| 事実 | 確認した手段 |
|---|---|
| Semaphoreの通知は、プロジェクトの設定で有効になっている | CoordinatorがSemaphore APIで読み取り |
| 再起動ジョブ2493と2494(どちらも成功)の出力に、SemaphoreがSlackへ送れたという行がある | 同上 |
| 別のジョブ2435の失敗が、Semaphoreから `#semaphore` へ届いている | 依頼元のセッション(Duet)がSlackで確認。Coordinatorは見ていない |
| `playbooks/initramfs_rebuild_reboot.yml` と `roles/initramfs_rebuild_reboot` に、Slackへ通知する処理が無い | 検索 |

このジョブ自体が失敗したときの通知は、まだ見ていない。

## 決定

Yoshinobuは「Semaphore UI上はその仕様として通知する」「Playbookの中では通知しない」という理解を確かめたうえで、文を直してpushすることを承認した。通知の設定、playbook、roleは変えない。
