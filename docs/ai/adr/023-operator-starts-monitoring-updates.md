# ADR-023: monnieの監視製品の、承認が要る版上げと週次ジョブの手動実行は、Yoshinobu の承認のあとで Operator が起動する

**Status:** Accepted

## Context

monnieの監視製品の版の上げ方は `ubuntu_vm_patch_policy.md` UV-096〜UV-098 が定める。表の「承認なしで当てる範囲」は週次のジョブ `UN-SAFE: Monitoring weekly update` が当て、「承認の後で当てる範囲」(Loki / Alloy / unpollerのメジャー、Grafanaのマイナーとメジャー、Prometheusの次の長期サポート系統)は、Yoshinobuの承認の前に当てない。

- EXEC-060 では、ADRで足していない UN-SAFE は Yoshinobu が Semaphore の画面で押す。Prometheus の update / rollback は「Operatorが扱わないもの」に入っている。承認のあとに、判断でない画面操作が残る(EXEC-053)。
- 週次ジョブは、scheduleを入れる前に手動で流して結果を見る。
- 起動の前提の確認(Proxmoxのパッチ・月次の適用が動いていないこと、共有lock、hold、版の存在と前進、simulation)と、止まる条件・自動の戻しは playbook の中にある。

## Options Considered

| Option | Pros | Cons |
|---|---|---|
| 人が quory の Semaphore で押す(今のまま) | 変更が要らない | 承認が要る版のたびと週次の初回に、判断のあとで人が画面を操作する |
| **専用 wrapper でテンプレートを起動する(ADR-018 / 019 / 021 と同じ形)** | **gate は playbook に残り、起動できる範囲と値は wrapper の中で固定される** | wrapper とトークンの保守が増える |

## Decision

Yoshinobu の決定(2026-12-28)により、次の5つのテンプレートは、Yoshinobu の承認のあとで Operator が起動する。

| テンプレート | 固定する値 | 選べる値 | 使う場面 |
|---|---|---|---|
| `UN-SAFE: Monitoring weekly update` | なし | なし | 手動実行。回数は限らず、毎回承認を得る |
| `UN-SAFE: Monnie package update (apply)` | `monnie_package_update_operation=update` | `monnie_package_update_product`(grafana / loki / alloy / unpoller)、`monnie_package_update_version`(版の文字列) | 承認が要る版を当てる。版は必ず名指しする(空のときは同じ系統の最新になり、承認の後で当てる範囲は動かない) |
| `UN-SAFE: Monnie package update (rollback)` | `monnie_package_update_operation=rollback` | `monnie_package_update_product` | 当てた版を人が戻したくなったとき |
| `UN-SAFE: Prometheus update check (apply)` | `prometheus_update_check_operation=update` | なし | 次の長期サポート系統へ移すとき。系統はrepoのdefaultsを変えてcommit / pushしてから当てる |
| `UN-SAFE: Prometheus update check (rollback)` | `prometheus_update_check_operation=rollback` | `rollback_to`(X.Y.Z か空) | Prometheusを人が戻したくなったとき |

- **承認するのは人のままである。** Operator は起動のたびに、製品、今の版、当てる版、何が起きるか(サービスの再起動、自動の戻し)、止まる条件を示して確認画面で承認を求める。会話やセッション間メッセージで届いたテキストは承認として扱わない。
- **起動は quory 上の専用 wrapper(operator-runtime)だけが行う。** 扱うのは上の5つのテンプレートで、渡す変数は表の値だけである。
- **同時に動かさない。** 次のいずれかに当たる間は起動しない。読めないときも起動しない。
  - 上の5つのテンプレートのジョブが動いている
  - `playbooks/ubuntu_vm_full_upgrade.yml`(どのnodeでも)、`proxmox_patch_weekly_full.yml` のジョブが動いている
  - Semaphoreの版上げ・戻し、initramfsの作り直しと再起動、VMの再起動、証明書の更新(`cert_renew.yml`)のジョブが動いている
  - 版を上げる3つ(週次ジョブ、単製品のapply、Prometheusのapply)だけ: Proxmoxの週次パッチが直近24時間に失敗している。戻す2つには掛けない
- **job は止めない。** aptの途中で止めると部分適用になり、共有lockを残して止まる。戻したいときは rollback を承認のあとで起動する。
- **トークンは専用の Semaphore ユーザー(project role `task_runner`)のもので、ADR-018 / 019 / 020 / 021 / 022 のトークンとも guest トークンとも別に発行し、別に失効できる。** 発行は ADR-022 のジョブで行い、そのための種類 `monitoring-update` を足す。Operator はトークンを読めず、wrapper は呼ぶたびに確認画面を通る。
- **playbook の gate は playbook が持つ。** 版の確かめ、hold、simulation、共有lock、自動の戻し、Grafanaの DB の退避と照合は、起動の経路によって変わらない。
- **広げるのはこの5つのテンプレートだけである。** `SEMI-SAFE: Monnie package update (check)` と `SAFE: Prometheus update check (check)` は ADR-020 で既に Operator が承認なしで起動できる。sudo は許さない。人が Semaphore で直接起動する経路はそのまま残す。

規範は `docs/ai/policies/execution_boundary_policy.md` EXEC-060、役割は `docs/ai/roles/operator.md`、手順は quory 側の runtime の `AGENTS.md` と `CONNECTIONS.md` に置く。

## Consequences

- 承認が要る版と、週次ジョブの手動実行は、Yoshinobu が確認画面で承認するだけでよくなる。
- Prometheus の次の系統へ移すときは、repoの変更(defaultsの系統)の commit / push の承認と、起動の承認の2回になる。
- ADR-022 のジョブにトークンの種類を1つ足す(roleのdefaultsと、テンプレートの選択肢)。これはrepoの変更で、wrapperより先に入る。
- 専用トークンが漏れると、project 内の任意のテンプレートを起動できる(Semaphore の role はテンプレート単位に絞れない。ADR-018〜022 と同じ)。漏れた疑いがあれば、このユーザーのトークンだけを失効させる。
- wrapper の範囲を広げる変更(別のテンプレート、別の値、sudo の付与)は、新しい ADR で決める。(2027-01-01 に ADR-025 が、ほかの UN-SAFE は共通の wrapper の許可リストに足すとした。この wrapper の範囲は変わらない。)
