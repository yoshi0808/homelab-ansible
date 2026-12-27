## Code Review: Semaphore週次版上げ 3段目の1歩目(1a quory_prepare_only / 1b 014の4指摘)

2026-12-27 / Reviewer。対象は `git diff --cached` のコード(playbooks、roles/semaphore_upgrade、roles/semaphore_upgrade_weekly、roles/semaphore_templates/defaults、試験、playbooks/README.md)。文書(adr/policies/roles/context)は対象外。

### Summary

blockingは見つからなかった。`quory_prepare_only=true` は、探索・ansyの段・quoryの版上げ段・台帳・通知のどれにも入らず、トークンはPython側のfinallyで必ず失効・削除を試みる。同時指定は最初のlocalhostのassertで止まる。既定の回と手動 `semaphore_upgrade.yml` / `rollback=true` の経路に退行は見つからなかった。014の4指摘は閉じている。残るのは、同時実行時の共有ファイル(Minor)と試験の穴(Minor/Suggestion)。

### Critical Issues

| # | File | Line | Issue | Severity |
|---|---|---|---|---|
| 1 | `roles/semaphore_upgrade_weekly/tasks/prepare_only.yml` / `defaults/main.yml` | prepare_only.yml:5-23、defaults:18-19 | prepare-only、通常のweekly(quoryの段)、ansyの段は、同じ `/run/semaphore-upgrade-weekly.json` と `/run/semaphore-upgrade-weekly-token` を使う。prepare-onlyは、実行前に走行中の他の同テンプレートジョブがあるかを調べない。`copy` で他回の入力ファイルを上書きし、`always` でそのファイルを消す。トークンの方は既存ならPython側が止めるので壊れない(前提確認 `not Path(token_file).exists()` はtryの外で、他回のトークンを失効させない)。ただし入力ファイルの上書き・削除は、他回が走っている間に起きると、その回の `prepare-only`/`provision` 呼び出しを壊しうる。現状は、ADR-021のwrapper(Operator)が同じテンプレートのジョブが動いていれば止める設計に依存する(計画1d)。UI等から手で起動されるとガードが無い。実害は限定的で、失敗側(止まる側)に倒れる。 | Minor |
| 2 | `roles/semaphore_upgrade_weekly/files/semaphore-upgrade-weekly.py` | 318-332(`prepare_only`) | Semaphoreのジョブ停止(SIGTERM/SIGKILL)やOOM等でPythonが落ちるとfinallyが走らず、1hのトークンが残る。TTL 1hが残リスクで、権限は専用ユーザーの `task_runner` のみ。実装記録017も同じ制約を書いている。設計として許容範囲。 | Minor |

### Suggestions

| # | File | Line | Suggestion | Category |
|---|---|---|---|---|
| 1 | `roles/semaphore_upgrade/files/test_weekly_ansible.py` | `test_prepare_mode_conflict_and_check_only`(約130-141) | 「探索・ansy・quoryの段に触れない」を、通常実行(not check)の側で固定する試験が無い。この試験は `--check` でdiscoverとprepareの2タスクを流すが、両方とも `when: not ansible_check_mode` で最初から飛ぶため、`quory_prepare_only` の条件を外しても通ってしまう。`prepare_only` を真にし、`ansible_check_mode=false` で `discover.yml` の `include_tasks`(と playbookの2つの `when`)が飛ぶことを、スタブ入りのfixtureで確かめたい。依頼の「一切触れない」の主証拠が、Pythonの `ledger accessed` の偽(test_stage3)と目視になっている。 | test-gap |
| 2 | `roles/semaphore_upgrade_weekly/tasks/prepare_only.yml` | 全体 | block/always、`always` で入力ファイルを消すこと、`command` 失敗時にジョブが失敗することを、Ansibleを通して確かめる試験が無い(Python側のみ)。偽のスクリプトで失敗rcを返すfixtureがあれば足りる。 | test-gap |
| 3 | `roles/semaphore_upgrade/files/test_stage3.py` | `test_success_and_all_failure_paths_cleanup` | 前提確認(token_fileが既存のとき、トークンを失効・削除せず止まること)を固定していない。他回のトークンを引き取らない性質は設計上の重要点。 | test-gap |
| 4 | `roles/semaphore_upgrade_weekly/tasks/prepare_only.yml` | 11 | タスク名 "Provision run one nonce check and always revoke its token" の文法(Provision, run)。表示だけの話。 | style |

### What Looks Good

確認した手段: 差分の通読、`semaphore_upgrade_weekly` role・playbookの現物読み、`d.run_smoke` / `smoke_token` / `provision` / `cleanup` の読み、ローカルの試験の実行。

- **prepare-onlyの範囲**: `main.yml` の `discover.yml` は `not quory_prepare_only` で飛び、playbookの2つ目・3つ目のplay(ansy・quory)も `when` で飛ぶ。`prepare_only.yml` は `deploy.yml`(helperとdetached scriptの配置)、入力の書き出し、`prepare-only` の1回呼びだけ。台帳(`state_read` は偽で例外にする試験)、通知(`notify` を `assert_not_called`)、版上げには入らない。
- **失効の経路**: `prepare_only` は前提確認の後で `try/finally: cleanup(cfg)`。provision途中(user作成失敗・トークン検証失敗)、確認ジョブの error / nonce欠落 / poll失敗 / 失効のDELETE失敗のいずれでもファイルが消える(unittestの6通りで確認)。DELETEが失敗しても `cleanup` の `finally` がファイルを消し、ジョブは失敗する。専用ユーザーとmembershipは消さない(計画どおり)。
- **同時指定**: playbook先頭のassertの先頭条件で最初に止まる(試験あり)。roleのassertにも同じ条件と真偽値形式の検査がある。`proceed_to_quory` の既存の検査順は保たれている。
- **check mode**: 最初のplayのassertのみ実行。roleはdebugの1行だけで、`hostname` もhelper配置も `prepare_only.yml` も飛ぶ。状態を変えない。
- **秘密**: argv・Ansible引数・入力ファイルにトークン値は入らない(パスだけ)。失敗時の標準出力は固定の1行JSON(試験で、例外にトークン相当の乱数を入れても出ないことを確認)。成功時の結果は `status/summary/smoke.status/smoke.task_id` のみ。`main()` の例外は生で出さない。
- **既定の回と手動経路**: `stage.yml` の入力書き出しを `provision_inputs.yml` へ抜き出しただけで、`transaction` は `vars` で従来の値を渡す。出力JSONに `smoke_timeout` と `smoke_api_timeout` の2キーが増えるが、ansy側の `provision`・`collect`・`verify_result` はこれらを読まない。`quory` の `rescue` / `always` も不変。`semaphore-upgrade-detached.py` の変更は通知文だけ。手動 `semaphore_upgrade.yml` の経路(`SEMAPHORE_TASK_ID` 空でも通る、値があって違うと止まる)は触れていない。`semaphore_upgrade_quory_check` のテンプレート名の照合追加は、カタログの `SAFE: Semaphore upgrade quory check` と一致する。
- **014の4指摘**:
  1. 通知文: 手動rollbackで復元済みかつ `exclusion_error` のときだけ「復元は成功し、旧版Xで動いています」を出す。判定は `result.version == current_version`(成功時にだけ入るキー)なので、`restore()` が失敗した経路(`version` が無い)では出ない。`exclusion_error` は行として独立して出る(版上げ失敗の通知にも)。試験あり。閉じている。
  2. 実inventoryの `ansy` に `ansible_connection` が無いこと: `InventoryManager` / `VariableManager` でassert。閉じている。
  3. 空IDで複数行・0行が止まる試験と、`retries` / `until` の実タスク試験(待ち→成功と、待ち切れ→rescueで失効しない)を追加。閉じている。
  4. `notification_check` の project id 照合: `{}`・別id・bool・str・floatを拒否する試験あり。閉じている。
- **実行した確認(ローカルのみ、実ホスト・API・DBなし)**:
  - `python3 -B -m unittest test_stage3 test_weekly test_weekly_ansible`: 42件OK(skipped=1)。
  - `python3 -B -m unittest discover -s roles/semaphore_upgrade/files -p 'test_*.py'`: 106件OK(skipped=1、root所有権)。
  - `ansible-lint --offline roles/semaphore_upgrade_weekly playbooks/semaphore_upgrade_weekly.yml`: 0 failure / 0 warning。
  - `SEMAPHORE_TASK_ID=986 ansible-playbook -i localhost, roles/semaphore_upgrade/files/test_capture_origin.yml`(通常と `-e semaphore_upgrade_fixture_weekly=true`): failed=0。`test_weekly_handoff.yml`: failed=0、rescued=3。

### Not confirmed

- 実quoryでの専用ユーザー作成、トークンの発行と失効、確認テンプレートの同定、登録鍵でのansyへのjob、実nonce出力(実機記録018もansyの `provision` / `cleanup` のみ)。
- `prepare_only.yml` を実Ansibleで通した動き(上のSuggestion 2)。`SEMAPHORE_TASK_ID` が実Semaphoreで渡るか。
- check-doc-consistency、gitleaks(Reviewerでは実行していない)。
- root権限でのtest_weekly.pyの所有権試験(sudoは使っていない)。

### Verdict

**Approve**(blocking無し)。Minor 1(共有ファイルの同時実行)は、Operatorのwrapperが同テンプレートのジョブを止める前提を、wrapper要件に明記しておくこと。Suggestion 1はquoryで初めて実行する前に補強すると、「一切触れない」の根拠が試験で閉じる。
