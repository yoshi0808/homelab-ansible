# 実行記録: 2段目のansyでの確認(試験用のものを作って片付ける)

実行: 2026-12-27 / Coordinator(EXEC-030、ansyは「それ以外」のホスト)。対象はansyだけで、版上げはしていない。ansyは2.20.23のまま。コードはcommit前の作業ツリー。

使ったもの: 作業ツリーの `roles/semaphore_upgrade_weekly/files/semaphore-upgrade-weekly.py` を、root:0600の設定ファイル(`/run/semaphore-upgrade-weekly-test.json`)で `sudo -n python3 -I` から直接呼んだ。設定の値は `stage.yml` が組み立てるものと同じ(api_url、`/etc/homelab-recovery/semaphore-templates-api-token`、project `homelab-ansible`、inventory `homelab`、environment `default`、repository `homelab-ansible`、token_file `/run/semaphore-upgrade-weekly-token`)。DBは `python3` の `sqlite3` で `mode=ro` で読んだ。

## 1. 1回目: 通知の確認で止まった

`provision` が `weekly operation failed; prerequisite or response could not be verified` で止まった(rc=1)。何も作られていなかった(DBで確認)。

原因: ansyの `GET /api/project/3` の応答のキーは `created` / `id` / `name` / `type` だけで、`alert` が無い(DBの `project.alert` は0)。上流の `db/Project.go`(v2.20.23)は `Alert bool \`json:"alert,omitempty"\`` で、falseのときキーを省く。確認の処理はキーがある前提で読んでいた。Implementerが、キーが無いときはfalseと扱い、キーがあるときはfalse / 0だけを通す形に直した(実装記録010)。

## 2. 直したあと

| # | 操作 | 結果 |
|---|---|---|
| 1 | `provision` | rc=0、`{"project_id": 3, "template_id": 95}`。トークンファイルはroot:0600 |
| 2 | DBで確かめた | ユーザー `semaphore-upgrade-smoke`(admin=0)。repository `semaphore-upgrade-smoke-https`(`https://github.com/yoshi0808/homelab-ansible.git`、鍵は `type=none` のid 11)。テンプレート95 `SAFE: Semaphore upgrade smoke`(`playbooks/semaphore_upgrade_smoke.yml`、surveyに `smoke_nonce`)。トークン `weekly-coordinator-ansy`(user 6、期限 14:00 JST) |
| 3 | `cleanup` | `{"status": "cleaned"}`。トークンファイルは無くなった |
| 4 | `provision` をもう一度(使い回し) | rc=0、同じtemplate_id 95。ユーザー・repository・テンプレートは増えていない |
| 5 | `cleanup` | トークンは失効し(DBの `user__token` から消えた)、ファイルも無い |
| 6 | もう一度 `provision` し、そのトークン(`task_runner`)でテンプレート95を起動した | task 30が `success`、出力にnonceあり。`cleanup` でトークンを片付けた |
| 7 | 管理用トークンのAPIで、テンプレート95、repository 5、ユーザー6を削除。設定ファイルを削除 | 3つとも204 |

## 3. 終わったときの状態

- 2.20.23。ユーザーは `semaphore-query` と `yoshi`、repositoryは `homelab-ansible` だけ、テンプレート58、トークンは試験前からの2本、走行中のtask 0、projectの `alert` 0
- `/run/` に `semaphore-upgrade-weekly` で始まるファイルは無い
- schedule 24(active 0)、environmentは `default` の1つ、task 9件(最大id 28)。task 30は、テンプレート95を消したときに一緒に消えた(片付けのあとに読み取り専用で読んだ)
- Slackへは送っていない(版上げをしておらず、ジョブの通知も `slack_alert: false` と `alert` 0で止まっている)

## 4. 確かめていないこと

- quoryの段(quoryの専用ユーザー、確認ジョブ、登録鍵でのansyへの接続)。今回の範囲はansyだけ
- 版上げを伴う一連の流れ(探す→ansy→quory)。実機の版上げは今回しない
