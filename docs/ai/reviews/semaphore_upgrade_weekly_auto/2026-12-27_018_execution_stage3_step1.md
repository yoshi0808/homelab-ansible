# 実行記録: 3段目の1歩目のansyでの確認

実行: 2026-12-27 / Coordinator。対象はansyだけ。版は2.20.23のまま。コードはcommit前の作業ツリー(実装記録017)。手順と設定値は012と同じ(`semaphore-upgrade-weekly.py` を root:0600の設定ファイルで `sudo -n python3 -I` から直接呼ぶ)。

`quory_prepare_only` そのものは、quoryのSemaphore(登録鍵でansyへつなぐ確認ジョブ)が前提のため、ansyでは通しで流していない(計画015の2節)。ここで確かめたのは、017で `notification_check` を変えたあとも、ansyで `provision` と `cleanup` が通ること。

| # | 操作 | 結果 |
|---|---|---|
| 1 | `provision` | rc=0、`{"project_id": 3, "template_id": 96}` |
| 2 | `cleanup` | `{"status": "cleaned"}` |
| 3 | `provision`(使い回し) | rc=0、同じtemplate_id 96 |
| 4 | `cleanup` | `{"status": "cleaned"}`。DBの `user__token` は試験前の2本だけ |
| 5 | 管理用トークンのAPIで、テンプレート96、repository 6、ユーザー7を削除。設定ファイルを削除 | 3つとも204 |

終わったときの状態(読み取り専用でDBを読んだ): ユーザーは `semaphore-query` と `yoshi`、repositoryは `homelab-ansible` だけ、テンプレート58、トークン2本、schedule 24(active 0)、projectの `alert` 0。`/run/` に `semaphore-upgrade-weekly` で始まるファイルは無い。`semaphore version` は2.20.23。012の終わりの状態と同じ。
