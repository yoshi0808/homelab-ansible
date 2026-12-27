## Code Review: semaphore_upgrade_weekly prepare-only(quory key type と失敗段階の出力)

### Summary
quoryのinventory鍵を ssh または none に広げ、prepare-only失敗JSONへ固定語のstage/cleanupを足した差分。type要求の目的(008〜014)は「quory登録の鍵でansyへ接続する確認」で、ansyだけに限る保証は鍵の種別ではなくplaybook(`hosts: ansy`とassert)・テンプレートの一意解決(playbook/inventory_id/repository_id/description一致、survey1件、arguments空)・専用ユーザーのtask_runner検証が担っており、noneを許しても失われない。診断出力は固定語のみ。blockingなし。

### Critical Issues
| # | File | Line | Issue | Severity |
|---|---|---|---|---|
| - | - | - | なし | - |

### Suggestions
| # | File | Line | Suggestion | Category |
|---|---|---|---|---|
| 1 | semaphore-upgrade-weekly.py | 254-256 | noneで失われるのは「専用に登録した鍵を使う」という性質だけ(接続はSemaphoreサービスユーザーのOS鍵になり、鍵の到達範囲はansy限定でなくなる)。ansy限定はplaybook側で担保される。この前提(playbookがmainから取得され、ansy以外へ向かない)を記録しておくと、将来playbookを変えるときに根拠が追える | Minor |
| 2 | test_stage3.py | 200-204 | `assertIn('stage'/'key', stdout)`は部分文字列で弱い(`key`は他の語にも含まれる)。`"stage": "key"`のように対で検証すると失敗段階の表示を確実に守れる | Minor |
| 3 | test_quory_key_type.py | - | 試験が「quoryのplaybookがansy以外を含まない」ことは見ない(既存範囲)。noneを許した今は、確認playbookのhosts固定を静的に確かめる試験があると根拠が閉じる | Suggestion |

### What Looks Good
- 一意解決は維持: `unique(keys,'id',ssh_key_id)`で不在・重複・null IDは止まり、login_password等も拒否(試験あり、トークン発行前に停止)。
- 版上げ本体の経路: `provision(cfg, stage=lambda...)`は既定が何もしないcallbackで、main側も`prepare-only`だけが診断dictを受け取る。他コマンドの出力・失敗経路(stderr固定文)は不変。ansy分岐(`else`以外)の判定にも変更なし。
- 出力: stageは固定語集合、cleanupは`cleaned/cleanup_failed/not_attempted`。例外文・API本文・URL・トークンは`**diagnostic`に入らない。試験はtoken・本文・URLが出力に無いことを各段階で確認。`input`段階(既存token_file)では失効・削除せず保持。
- cleanup失敗の扱い: 本処理が失敗済みなら段階を保持してcleanup_failedを返す。成功後のcleanup失敗は`stage=cleanup`で失敗扱い。元の例外はfinallyで置き換わるが出力に例外文は載せないため情報欠落は診断上ない(Pythonの例外連鎖も維持)。
- 試験はquoryの条件(key1=none・key3=ssh・既存smokeユーザー再利用でPOSTなし・git@形式repo・template 65)を表現。実行結果: `unittest discover`で113件OK(skip1=root専用)。
- `git status`確認済み: 対象は変更前後で一致。

### 確認範囲と未確認
- 確認: 差分全体、008〜014の鍵・接続先限定の記述、確認playbook、試験の全読み、ローカルunittest。
- 未確認: 実quoryでの実行、OS鍵によるansy接続、実Semaphore応答形(Coordinatorの観測を前提)。prepare_only.ymlのno_logなし出力は実装記録の記述と試験に依拠(YAML自体は差分外)。

### Verdict
Approve
