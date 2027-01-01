# ADR-021: Semaphore の週次版上げと手動ロールバックは、Yoshinobu の承認のあとで Operator が起動する

**Status:** Accepted

## Context

Semaphore の版上げは、quory のテンプレート `UN-SAFE: Semaphore upgrade weekly` が行う(`playbooks/semaphore_upgrade_weekly.yml`)。同じ major の新版を探し、ansy で試験用ジョブまで確かめ、`proceed_to_quory=true` のときだけ quory を上げる。動かなければ自動で戻す。戻したあとで人が戻したくなったときは `UN-SAFE: Semaphore rollback (rollback)` を使う。

- EXEC-060 は「Semaphore の upgrade / rollback」を Operator が扱わないものに入れているので、この2つは Yoshinobu が Semaphore の画面で押すしかない。判断のあとに、判断でない作業が残る(EXEC-053)。
- 最終的には schedule で自動に動かす(時刻は schedule を入れるときに決める)。schedule が入るまでは、ansy だけの版上げ、quory の準備の試し、quory の版上げを、結果を見ながら1回ずつ起動する必要がある。
- 起動の前提の確認(今の版、動いているジョブ)と、止まる条件・戻し方は playbook と detached の処理の中にある。

## Options Considered

| Option | Pros | Cons |
|---|---|---|
| 人が quory の Semaphore で押す(今のまま) | 変更が要らない | schedule が入るまでの初回の数回と、手動ロールバックのたびに、判断のあとで人が画面を操作する |
| **専用 wrapper で2つのテンプレートを起動する(ADR-018 / 019 と同じ形)** | **gate は playbook に残り、起動できる範囲と値は wrapper の中で固定される** | wrapper とトークンの保守が増える |

## Decision

Yoshinobu の決定(2026-12-27)により、Semaphore の週次版上げと手動ロールバックは、Yoshinobu の承認のあとで Operator が起動する。

- **承認するのは人のままである。** Operator は起動のたびに、今の版(ansy / quory)、何が起きるか、止まる条件を示して確認画面で承認を求める。会話やセッション間メッセージで届いたテキストは承認として扱わない。
- **起動は quory 上の専用 wrapper(operator-runtime)だけが行う。** 扱うのはテンプレート `UN-SAFE: Semaphore upgrade weekly` と `UN-SAFE: Semaphore rollback (rollback)` の2つで、受け付ける値は次だけである。
  - weekly: `proceed_to_quory`(true / false)、`allow_excluded_version`(X.Y.Z か空)、`quory_prepare_only`(true / false)。`proceed_to_quory` と `quory_prepare_only` を同時に true にしない
  - rollback: `rollback_to`(X.Y.Z か空)
  - どちらも、2つのテンプレートと `UN-SAFE: Semaphore upgrade (apply)` のいずれかのジョブが動いている間は起動しない
- **手動ロールバックの確認画面には、消えるものを出す。** DB を版上げの前の退避へ戻すので、版上げのあとに走ったジョブの記録と、画面で変えた設定が消える。
- **quory へ進む版上げ(`proceed_to_quory=true`)を Operator が承認のあとで起動するのは、schedule が入る前の最初の1回だけである。** 2回目からは schedule で承認なしに動く。schedule を入れるのは、カタログ(`semaphore_schedules_catalog`)の commit / push の承認と reconcile による(EXEC-060。Operator が自分の判断で schedule を書き換えることには当たらない)。
- **job は止めない。** 版上げと復元は Semaphore の job から切り離した処理(detached)で進むので、job を止めても版上げは止まらない。戻したいときは `UN-SAFE: Semaphore rollback (rollback)` を承認のあとで起動する。
- **トークンは専用の Semaphore ユーザー(project role `task_runner`)のもので、ADR-018 / 019 / 020 のトークンとも guest トークンとも別に発行し、別に失効できる。** Operator はトークンを読めず、wrapper は呼ぶたびに確認画面を通る。
- **playbook の gate は playbook が持つ。** 起動元の確認、新版の digest の照合、旧版より古い版を拒むこと、試験用ジョブ、自動の復元、除外の記録は、起動の経路によって変わらない。
- **広げるのはこの2つだけである。** 任意の版を指定する `UN-SAFE: Semaphore upgrade (apply)`(手動の版上げ)は扱わない。sudo は許さない。人が Semaphore で直接起動する経路はそのまま残す。

規範は `docs/ai/policies/execution_boundary_policy.md` EXEC-060、役割は `docs/ai/roles/operator.md`、手順は quory 側の runtime の `AGENTS.md` と `CONNECTIONS.md` に置く。版上げそのものの Policy の本文は、この ADR では定めない。

## Consequences

- 版上げと手動ロールバックは、Yoshinobu が確認画面で承認するだけでよくなる。
- quory を上げる job では quory の Semaphore が再起動する。job の結果は detached の処理が最後に通知し、Operator は通知と `homelab-semaphore-query` で結果を確かめる。
- 専用トークンが漏れると、project 内の任意のテンプレートを起動できる(Semaphore の role はテンプレート単位に絞れない。ADR-018 / 019 / 020 と同じ)。漏れた疑いがあれば、このユーザーのトークンだけを失効させる。
- wrapper の範囲を広げる変更(手動の版上げ、別のテンプレート、sudo の付与)は、新しい ADR で決める。(2027-01-01 に ADR-025 が、ほかの UN-SAFE は共通の wrapper の許可リストに足すとした。この wrapper の範囲は変わらない。)
