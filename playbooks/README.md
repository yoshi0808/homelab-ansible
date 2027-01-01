# Playbook catalog

このディレクトリは、人間・AI・Semaphore・systemd timer から実行する Ansible
playbook の入口を置く。処理本体は原則として `roles/` に実装する。

新しい処理を作る前にこのカタログを確認し、既存 playbook / role で目的を満たせないか
確認する。新しい playbook を追加した場合は、同じ変更でこのカタログにも登録する。

## 対象列の見方

**対象**は play の `hosts:` を転記する。複数playなら順に並べる。次のときだけ補う。

- group名だけでは実体が分からない → 実体を添える
- 到達性や引数で実行先が決まる → 選び方を添える
- play の外へ接続・委譲する先がある → 添える

この列は `scripts/check-doc-consistency.py` の check1 が機械検査する(playの `hosts:` を実ホストまで展開して突き合わせる)。playに新しい `hosts:` の書き方を持ち込むと検査が止まるので、同じ変更で検査側も拡張する。

## Policy列の見方

**Policy**は、そのplaybookを動かしてよい条件や止める条件を定めた文書を指す。今ある事実だけを書く。

- リンク → そのPolicyの範囲に入る
- `一部だけ:` → 動かす人や承認など、一部だけを定めたPolicyがある
- `なし` → 個別のPolicyは無い。作ると決まった予定を表すものではない

`docs/ai/policies/ansible_test_safety_policy.md` と `docs/ai/policies/execution_boundary_policy.md` は
全playbookに共通なので、この列では省く。後者は、playbookを名指しした規定があるときだけ書く。

空欄と、`docs/ai/policies/` の下に無い文書へのリンクは check1 が止める。`なし` は通る。

## 安全区分の見方

各表の `tester-gate` は playbook ヘッダの `# tester-gate:` を転記したものであり、
この README はヘッダや承認ルールを上書きしない。実行前には必ず対象ファイルのヘッダ、
承認済み test plan、`docs/ai/policies/ansible_test_safety_policy.md` の最新ルールを確認する。

| `tester-gate` | カタログ上の意味 |
| --- | --- |
| `safe-readonly` | 状態収集・検査が中心。通常実行できるが、通知やローカル成果物などはヘッダを確認する。 |
| `role-guarded` | 副作用が role のガードで抑止される。ガード条件を確認する。 |
| `risk-accepted` | 通常実行が前提の変更系を含む。承認済みの理由と対象範囲をヘッダで確認する。 |
| `check-mode-native` | 検証時は必ず `--check` を付ける。`--check` なしは APPLY として人間判断を必要とする。 |
| `dry-run-aware` | 検証時は必ず `--check` を付け、playbook 固有の dry-run 分岐を使う。 |

`check-mode-native` / `dry-run-aware` の検証実行には、実行者を問わず
`scripts/safe-ansible-check.sh playbooks/<name>.yml --check` を使う
(`--check` が無いと即終了するため、付け忘れを機械的に防げる)。
分類の意味と実行義務の正本は `docs/ai/policies/ansible_test_safety_policy.md`。

## 監視・ログ基盤

| Playbook | 対象 | 用途 | `tester-gate` | Policy | 主な role / 実装 |
| --- | --- | --- | --- | --- | --- |
| [`alloy_setup.yml`](alloy_setup.yml) | `monitoring_servers` | Grafana Alloy、rsyslog受信振り分け、Loki転送経路の構築・更新 | `check-mode-native` | [log_observability](../docs/ai/policies/log_observability_policy.md) | `alloy` |
| [`grafana_provisioning.yml`](grafana_provisioning.yml) | `monnie` | Grafanaダッシュボード/アラートのrepo正本化(provisioning as code)。dashboard JSONの複製、dashboard provider定義、alert ruleのprovisioning配備 | `check-mode-native` | [log_observability](../docs/ai/policies/log_observability_policy.md) | `grafana_provisioning` |
| [`monitoring_healthcheck.yml`](monitoring_healthcheck.yml) | `monitoring_servers` | Prometheus、Grafana、Loki等の監視基盤healthcheck | `safe-readonly` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | `monitoring_healthcheck` |
| [`prometheus_update_check.yml`](prometheus_update_check.yml) | `monnie` | `prometheus_update_check_operation` による inspect/update/rollback | `check-mode-native` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | `prometheus_update_check` |
| [`monitoring_weekly_update.yml`](monitoring_weekly_update.yml) | `localhost`, `monnie` | 監視5製品の週次更新・まとめ通知。scheduleは毎週土曜09:00 JST | `check-mode-native` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | `monnie_package_update` / `prometheus_update_check` |
| [`monnie_package_update.yml`](monnie_package_update.yml) | `localhost`, `monnie` | 1製品のapt版点検・手動更新・直前取引への復帰（Policy整合待ち） | `check-mode-native` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | `monnie_package_update` |
| [`semaphore_update_check.yml`](semaphore_update_check.yml) | `ansy` / `quory` | Semaphoreの新版検知(通知のみ。適用は`semaphore_upgrade.yml`) | `role-guarded` | なし | `semaphore_update_check` |
| [`semaphore_upgrade_smoke.yml`](semaphore_upgrade_smoke.yml) | `localhost`（`connection: local`） | Semaphore版上げ後の試験ジョブ。nonceを出力し、`smoke_fail=true`なら失敗する | `safe-readonly` | なし | なし |
| [`semaphore_operator_token.yml`](semaphore_operator_token.yml) | `semaphore_servers`（catalogはquory、試験時はansy。1台を選択） | Operator wrapper用tokenのensure/revoke。check modeは入力検証と表示のみ | `check-mode-native` | [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `semaphore_operator_token` |
| [`semaphore_upgrade_weekly.yml`](semaphore_upgrade_weekly.yml) | `quory:ansy`（quoryから実行。quoryの版上げは`proceed_to_quory=true`のときだけ） | 同majorの新版を探索し、ansyの合格を確認。既定はansyまで。quory_prepare_only=trueはquoryの準備と確認1回のみ。scheduleは毎週土曜13:00 JST(`proceed_to_quory=true`) | `check-mode-native` | [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `semaphore_upgrade_weekly` / `semaphore_upgrade` |
| [`semaphore_upgrade_quory_check.yml`](semaphore_upgrade_quory_check.yml) | `ansy` | quoryの既存鍵でansyへ接続しnonceを表示する確認ジョブ | `safe-readonly` | なし | なし |
| [`semaphore_upgrade.yml`](semaphore_upgrade.yml) | `ansy` / `quory`（`-l`で1台を必須、`serial: 1`） | Semaphoreの版上げ・明示rollback。Semaphore UIのDry Run / CLIの`--check`は実データのread-only診断と予定動作の表示を行う。通常実行の再起動後は切り離したtransient unitが検証・自動rollback・通知する | `check-mode-native` | 一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `semaphore_upgrade` |
| [`rsyslog_forward_to_monnie.yml`](rsyslog_forward_to_monnie.yml) | `ansy:quory:authy`（1回に1台。`-l`か`target_hosts`が必須） | Ubuntu系ノードのjournald/syslogをmonnieへ転送 | `check-mode-native` | [log_observability](../docs/ai/policies/log_observability_policy.md) | `rsyslog_forward_to_monnie` |
| [`syslog_weekly_digest.yml`](syslog_weekly_digest.yml) | `monitoring_servers` | monnieのLoki(直近7日)のerrorパターン集計とjob×host×level表をSlack #syslog へ週次送信、マスク済み全文をcontrollerに保存(検知は実装しない) | `check-mode-native` | [log_observability](../docs/ai/policies/log_observability_policy.md) | `syslog_weekly_digest` |

Semaphoreのロールバックは復旧をdpkgの状態に依存させないため、バイナリを直接
書き戻す。したがってロールバック直後の`dpkg -V semaphore`によるchecksum不一致は
想定済みであり、破損を意味しない。次回のSemaphore版上げがpin済みpackageを
`--reinstall`し、実バイナリのsha256を確認した時点でこの一時的不一致は解消する。

## 証明書・CA

| Playbook | 対象 | 用途 | `tester-gate` | Policy | 主な role / 実装 |
| --- | --- | --- | --- | --- | --- |
| [`ca_trust_deploy.yml`](ca_trust_deploy.yml) | `control_nodes:dev_nodes:monitoring_servers:radius_servers:proxmox` | homelab CA証明書を管理対象ノードへ配布 | `check-mode-native` | [cert_renew](../docs/ai/policies/cert_renew_policy.md) | `homelab_cert_renew` |
| [`cert_renew.yml`](cert_renew.yml) | `localhost`, `quory`, `ansy`, `proxmox`, `monnie` | CA鍵準備、証明書発行、各サービスへの配備、後片付け | `check-mode-native` | [cert_renew](../docs/ai/policies/cert_renew_policy.md) | `homelab_cert_renew` |
| [`cert_renew_quory.yml`](cert_renew_quory.yml) | `localhost`, `quory` | quory向け証明書の発行・配備 | `risk-accepted` | [cert_renew](../docs/ai/policies/cert_renew_policy.md) | `homelab_cert_renew` |
| [`cloudkey_cert_deploy.yml`](cloudkey_cert_deploy.yml) | `localhost`（CloudKeyへ接続） | CloudKey向け証明書の発行・配備 | `risk-accepted` | [cert_renew_cloudkey](../docs/ai/policies/cert_renew_cloudkey_policy.md) | `cloudkey_cert_deploy` |

## Proxmox

| Playbook | 対象 | 用途 | `tester-gate` | Policy | 主な role / 実装 |
| --- | --- | --- | --- | --- | --- |
| [`proxmox_backup_restore_verify.yml`](proxmox_backup_restore_verify.yml) | `proxmox`, 動的restore対象 | 月次バックアップの実restore検証 | `risk-accepted` | [proxmox_backup_restore_verify](../docs/ai/policies/proxmox_backup_restore_verify_policy.md) | `proxmox_backup_restore_verify` |
| [`proxmox_evacuate_node.yml`](proxmox_evacuate_node.yml) | `localhost`, 移動先、`target_node` | 対象ノードからVMを退避 | `check-mode-native` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `proxmox_evacuate_node`, `proxmox_healthcheck` |
| [`proxmox_healthcheck.yml`](proxmox_healthcheck.yml) | `proxmox` | クラスタ・ノード・VMのhealthcheck | `safe-readonly` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `proxmox_healthcheck` |
| [`proxmox_hw_check.yml`](proxmox_hw_check.yml) | `proxmox` | ハードウェア状態の収集・判定 | `safe-readonly` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `proxmox_hw_check` |
| [`proxmox_running_versions.yml`](proxmox_running_versions.yml) | `proxmox`, `control_nodes`, `radius_servers`, `monitoring_servers`, `dev_nodes`, `localhost` | pve1 / pve2 / quory / authy / monnie / ansyの稼働中kernel・package版、再起動待ちの全量、直近apply試行、ノード・クラスタの構成情報を固定Notionページへv3書式で更新 | `check-mode-native` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `proxmox_running_versions` |
| [`proxmox_storage_monthly.yml`](proxmox_storage_monthly.yml) | `localhost`, `storage_monthly_targets`, `localhost` | inventoryのproxmoxを対象に月次ZFS/NVMe点検、履歴比較、Notion正式レポート | `check-mode-native` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `proxmox_storage_monthly` |
| [`proxmox_patch_apply_node.yml`](proxmox_patch_apply_node.yml) | `target_node` | Proxmox単一ノードへのパッチ適用 | `check-mode-native` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `proxmox_patch_apply_node` |
| [`proxmox_patch_dryrun.yml`](proxmox_patch_dryrun.yml) | `proxmox` | パッチ候補の収集・シミュレーション | `safe-readonly` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `proxmox_patch_dryrun`, `proxmox_healthcheck` |
| [`proxmox_patch_weekly_full.yml`](proxmox_patch_weekly_full.yml) | `proxmox`, `localhost` | 退避、パッチ、healthcheck、配置復元を含む週次オーケストレーション | `check-mode-native` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | 関連Proxmox playbookを順次import |
| [`proxmox_restore_vm_placement.yml`](proxmox_restore_vm_placement.yml) | `localhost`, `target_node`（移動元の`item.node`へdelegate_to） | 退避後のVM配置を対象ノードへ戻す | `check-mode-native` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `proxmox_restore_vm_placement` |
| [`proxmox_sshd_kex.yml`](proxmox_sshd_kex.yml) | `localhost`, `target_host` | Proxmox 1台のsshdの鍵交換を、耐量子の方式だけに絞る。node同士のsshも両方向で確かめ、失敗時は自動で復元 | `check-mode-native` | なし | `ubuntu_sshd_kex` |
| [`proxmox_snapshot_check.yml`](proxmox_snapshot_check.yml) | `proxmox` | VM snapshotの状態確認 | `safe-readonly` | [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `proxmox_snapshot_check` |

## 自律復旧

| Playbook | 対象 | 用途 | `tester-gate` | Policy | 主な role / 実装 |
| --- | --- | --- | --- | --- | --- |
| [`recovery_exec_setup.yml`](recovery_exec_setup.yml) | `control_nodes`（quory。既定でauthy / monnie、到達可能なpve1 / pve2へdelegate_to） | recovery-exec、Codex runner、SSH鍵生成経路を配備 | `check-mode-native` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `recovery_exec` |
| [`recovery_ha_failover.yml`](recovery_ha_failover.yml) | `proxmox`, `recovery_exec_target`（到達可能なノードを1台選定。`target` のVMを別のonlineノードへ移動） | 承認された対象のHA failover | `check-mode-native` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `recovery_ha_failover` |
| [`recovery_io_setup.yml`](recovery_io_setup.yml) | `control_nodes`（quory） | Slack I/O bridgeを配備 | `check-mode-native` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `recovery_io` |
| [`recovery_monitoring_check.yml`](recovery_monitoring_check.yml) | `control_nodes` | 自律復旧が有効か（global pause継続・probe停止）の日次確認 | `safe-readonly` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | playbook内tasks, `common_slack` notify tasks |
| [`recovery_probe_notify.yml`](recovery_probe_notify.yml) | `localhost` | recovery probeのSlack通知 | `role-guarded` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `common_slack` notify tasks |
| [`recovery_probe_setup.yml`](recovery_probe_setup.yml) | `control_nodes`（quory） | recovery probeとmute CLIを配備 | `check-mode-native` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `recovery_probe`, `recovery_mute` |
| [`recovery_probe_sandbox_setup.yml`](recovery_probe_sandbox_setup.yml) | `control_nodes` | recovery probeの**検証用第2インスタンス**を配備(unit/設定/state_dirのみ分離、daemon本体は本番と共有。既定でenableしない) | `check-mode-native` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `recovery_probe` |
| [`deployment_drift_check.yml`](deployment_drift_check.yml) | `control_nodes:dev_nodes:monitoring_servers:radius_servers:proxmox`（`deployment_drift_check_hosts`で絞れる） | 配備物がrepoとずれていないかを検査(hash / unit状態 / forced command構造 / reports所有権 / /etc/hosts)。差分時のみ通知、正常時は無通知・rc0 | `safe-readonly` | 一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `deployment_drift_check` |
| [`recovery_push_drill_setup.yml`](recovery_push_drill_setup.yml) | `quory`（authy / monnieへdelegate_to） | recovery push drill用unitを配備 | `check-mode-native` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `recovery_push` drill tasks |
| [`recovery_push_setup.yml`](recovery_push_setup.yml) | `quory`（既定でauthy / monnieへdelegate_to） | recovery push triggerを配備 | `check-mode-native` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `recovery_push` |
| [`recovery_service_restart.yml`](recovery_service_restart.yml) | `proxmox`, `recovery_exec_target`（到達可能なノードを1台選定。`target` のauthy / monnie / sandboxへdelegate_to） | 承認された対象サービスの復旧restart | `check-mode-native` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `recovery_service_restart` |
| [`recovery_vm_reboot.yml`](recovery_vm_reboot.yml) | `proxmox`, `recovery_exec_target`（到達可能なノードを1台選定。`target` のVMを操作） | 承認された対象VMの復旧reboot | `check-mode-native` | [autonomous_recovery](../docs/ai/policies/autonomous_recovery_policy.md) | `recovery_vm_reboot` |

## 障害記録・振り返り

| Playbook | 対象 | 用途 | `tester-gate` | Policy | 主な role / 実装 |
| --- | --- | --- | --- | --- | --- |
| [`incident_capture_setup.yml`](incident_capture_setup.yml) | `quory` | 障害証拠バンドル収集器(collector)を配備。有効化オプション時のみtimerをenable+start | `check-mode-native` | [incident_capture](../docs/ai/policies/incident_capture_policy.md) | `incident_capture` |
| [`incident_inspect_setup.yml`](incident_inspect_setup.yml) | `control_nodes`（quory） | 一次調査専用ユーザー(incident-inspect)とCodex起動口(wrapper)のみを配備。検出・調査本体・成果物書き出しは持たない | `check-mode-native` | [incident_capture](../docs/ai/policies/incident_capture_policy.md) | `incident_inspect` |
| [`dev_investigate_setup.yml`](dev_investigate_setup.yml) | `quory` | 開発環境(Claude Code)向けread専用SSHランディングアカウント(dev-investigate、sudoなし)を配備。read専用チェックとOperator Request Channelを公開するforced command dispatch。語彙の正本は[`recovery-investigate-dispatch-quory.sh`](../roles/dev_investigate/files/recovery-investigate-dispatch-quory.sh)。**本番の設定やサービスを変える語彙は持たない**（quoryに保存するのは、Operator Request Channelで受けた依頼だけ） | `check-mode-native` | 一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `dev_investigate` |
| [`operator_request_channel_server_setup.yml`](operator_request_channel_server_setup.yml) | `quory` | Operator Request Channelの本番側(共通ライブラリ、SSH受け口、Operator local CLI、schema、DLPルールセット、専用spoolとACL、監査ログ)を配備。**dispatcherの追加armは含まない** — 反映には`dev_investigate_setup.yml`の再実行が要る(`docs/ai/context/operations/operator-request-channel.md` §3) | `check-mode-native` | 一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `operator_request_channel` |
| [`operator_test_runner_setup.yml`](operator_test_runner_setup.yml) | `quory` | Operatorの作業用コピーのコード(試験を含む)を動かす試験用のユーザー(operator-test)を配備。ユーザー、コピーと受け渡しのフォルダ、試験の作業フォルダ(tmpfs)、試験を動かすスクリプトと隔離の検証スクリプト、bubblewrap、sudoersの1行、そのユーザーの通信だけを落とすnftablesのtable。cloneと試験を必要なものだけが見える環境で動かし、setupの最後に隔離を検証する(ADR-020) | `check-mode-native` | 一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `operator_test_runner` |
| [`operator_request_channel_client_setup.yml`](operator_request_channel_client_setup.yml) | `ansy` | Operator Request Channelの開発側client、共通ライブラリ、schema、DLPルールセット、configを配備。message storeは持たない | `check-mode-native` | 一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `operator_request_channel` |
| [`incident_investigate_setup.yml`](incident_investigate_setup.yml) | `quory` | 一次調査本体(バンドル走査・LLM呼び出し・成果物書き出し)のsystemd timer/oneshotを配備。有効化オプション時のみtimerをenable+start | `check-mode-native` | [incident_capture](../docs/ai/policies/incident_capture_policy.md) | `incident_investigate` |
| [`incident_investigate_notify.yml`](incident_investigate_notify.yml) | `localhost` | 一次調査1件完了ごとに`#alerts`へプレーンテキストで通知(incident-investigate.pyから起動される) | `check-mode-native` | [incident_capture](../docs/ai/policies/incident_capture_policy.md) | playbook内tasks(`ansible.builtin.uri`直接呼び出し) |
| [`incident_sync_teardown.yml`](incident_sync_teardown.yml) | `dev_nodes`, `quory` | **一度きりの後始末。** 退役した`incident_sync`(quory→ansy証拠バンドルのミラー同期)が残したsystemd unit・専用ユーザー・状態ディレクトリ・quory側鍵material を除去する。timerには載せない | `check-mode-native` | なし | playbook内tasks |

## ホスト保守・定期運用

| Playbook | 対象 | 用途 | `tester-gate` | Policy | 主な role / 実装 |
| --- | --- | --- | --- | --- | --- |
| [`codex_update_check.yml`](codex_update_check.yml) | `localhost`, `ansy:quory` | Codex CLIの更新。ansyで動いた版だけをquoryへ入れ、動かなければ前の版へ戻す | `check-mode-native` | [codex_update](../docs/ai/policies/codex_update_policy.md)、一部だけ: [proxmox_operations](../docs/ai/policies/proxmox_operations_policy.md) | `codex_update_check` |
| [`radius_healthcheck.yml`](radius_healthcheck.yml) | `radius_servers` | FreeRADIUS/RADIUS基盤のhealthcheck | `safe-readonly` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | `radius_healthcheck` |
| [`sandbox_auto_patch.yml`](sandbox_auto_patch.yml) | `sandbox_nodes` | sandbox自身のunattended-upgradesへupdates pocketと必要時04:00自動再起動を追加 | `check-mode-native` | 一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `sandbox_auto_patch` |
| [`serial_getty_mask.yml`](serial_getty_mask.yml) | `ansy:monnie:quory:authy`（`target_hosts`で変更可。主に新しく作ったVMの1台） | 未使用`serial-getty@ttyS0`の停止・mask | `check-mode-native` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | playbook内tasks |
| [`quory_health_monthly.yml`](quory_health_monthly.yml) | `localhost`, `quory_health_monthly_targets`（`quory`）, `localhost` | quoryの容量・メモリ・swap・NVMe健康情報の月次収集、履歴比較、Notion正式レポート | `check-mode-native` | [quory_health_monthly](../docs/ai/policies/quory_health_monthly_policy.md) | `quory_health_monthly` |
| [`sophos_trim.yml`](sophos_trim.yml) | `sophos` | Sophos Firewall SSDのtrim | `dry-run-aware` | 一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `sophos_trim` |
| [`time_sync_check.yml`](time_sync_check.yml) | `quory:pve1:pve2:ansy:monnie:authy:sophos`（localhostからSophos / CloudKeyへ接続） | 各ホストのNTP同期状態を確認 | `safe-readonly` | [time_sync_check](../docs/ai/policies/time_sync_check_policy.md) | `time_sync_check` |
| [`time_sync_ntp_reference.yml`](time_sync_ntp_reference.yml) | `pve1:pve2:ansy:monnie:authy`（`target_hosts`で絞れる） | quoryを追加NTP参照先として設定 | `check-mode-native` | [time_sync_check](../docs/ai/policies/time_sync_check_policy.md) | `time_sync_ntp_reference` |
| [`ubuntu_nightly.yml`](ubuntu_nightly.yml) | `radius_servers`, `monitoring_servers` | reboot-required判定、条件付き再起動、サービス確認 | `check-mode-native` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | playbook内tasks、`monitoring_healthcheck` tasks |
| [`ubuntu_ipv6_disable.yml`](ubuntu_ipv6_disable.yml) | `target_host` | Ubuntu 1台（ansy / monnie / authy / quory / sandbox_nodes）のIPv6禁止、verify、明示的rollback、接続断時の自動復元 | `check-mode-native` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | `ubuntu_ipv6_disable` |
| [`ubuntu_sshd_kex.yml`](ubuntu_sshd_kex.yml) | `localhost`, `target_host` | Ubuntu 1台（ansy / monnie / authy / quory / sandbox_nodes）のsshdの鍵交換を、耐量子の方式とcurve25519に絞る。失敗時と接続断時は自動で復元 | `check-mode-native` | なし | `ubuntu_sshd_kex` |
| [`dracut_no_network.yml`](dracut_no_network.yml) | `localhost`, `target_host` | 1台（ansy / monnie / authy / quory / sandbox_nodes）を接続前に検査し、ネットワーク起動不要を確認してdracut設定1ファイルを配置 | `check-mode-native` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | `dracut_no_network` |
| [`initramfs_rebuild_reboot.yml`](initramfs_rebuild_reboot.yml) | `localhost`, `target_host`（ansy / monnie / authy / quory / sandbox_nodes の1台。authy / monnie のmuteはlocalhostへ委譲） | 実行中kernelのinitramfs再生成・中身検査・再起動・事後比較。quoryは60秒遅延予約後、別jobのphase=postで照合 | `check-mode-native` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md)、一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `initramfs_rebuild_reboot`, `recovery_mute` |
| [`ubuntu_vm_full_upgrade.yml`](ubuntu_vm_full_upgrade.yml) | `dev_nodes:control_nodes:radius_servers:monitoring_servers`（inspectは4台、applyは`node`で選んだ1台） | `ubuntu_vm_full_upgrade_operation` による inspect/apply | `check-mode-native` | [ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | `ubuntu_vm_full_upgrade` |

## 自動化基盤・バックアップ・開発補助

| Playbook | 対象 | 用途 | `tester-gate` | Policy | 主な role / 実装 |
| --- | --- | --- | --- | --- | --- |
| [`semaphore_db_backup.yml`](semaphore_db_backup.yml) | `pve1`/`pve2`（選定）、quory(delegate_to) | quoryのSemaphore project backup API JSON（template/scheduleを検証）と参考用config.jsonを2点1世代でSynology NFSへ退避、原子的確定・世代ローテーション | `risk-accepted` | [semaphore_config](../docs/ai/policies/semaphore_config_policy.md) | `semaphore_db_backup` |
| [`semaphore_templates_setup.yml`](semaphore_templates_setup.yml) | `quory`（既定。検証では`semaphore_target`で`ansy`を選ぶ） | Semaphoreの「押せるボタン」定義(名前・playbook・引数・survey vars)をリポジトリのカタログからSemaphore REST APIへ冪等にreconcile。削除はしない | `check-mode-native` | [semaphore_config](../docs/ai/policies/semaphore_config_policy.md)、一部だけ: [execution_boundary](../docs/ai/policies/execution_boundary_policy.md) | `semaphore_templates` |
| [`systemd_timers.yml`](systemd_timers.yml) | `target_hosts`（既定`control_nodes`） | Ansible定期実行用systemd timerを管理 | `check-mode-native` | 一部だけ: [cert_renew](../docs/ai/policies/cert_renew_policy.md)、[ubuntu_vm_patch](../docs/ai/policies/ubuntu_vm_patch_policy.md) | `systemd_timers` |
| [`unifi_backup_fetch.yml`](unifi_backup_fetch.yml) | `proxmox`, `unifi_backup_fetch_target`（pve1優先、到達不能ならpve2を選定。CloudKeyへ接続） | CloudKeyのUniFiバックアップを取得・保存 | `risk-accepted` | [unifi_backup_fetch](../docs/ai/policies/unifi_backup_fetch_policy.md) | `unifi_backup_fetch` |
| [`test_ca_env.yml`](test_ca_env.yml) | `localhost` | CA関連環境変数のローカル表示テスト | `safe-readonly` | [cert_renew](../docs/ai/policies/cert_renew_policy.md) | playbook内tasks |
| [`worktree_sync_setup.yml`](worktree_sync_setup.yml) | `quory` | quoryの作業ツリーをorigin/mainへ追随させる`git pull --ff-only`をsystemd timerから起動する仕組みを配備(Semaphoreジョブ実行中は見送り) | `check-mode-native` | なし | `worktree_sync` |
| [`worktree_sync_notify.yml`](worktree_sync_notify.yml) | `localhost` | `worktree_sync`の同期結果をSlackへ通知(worktree-sync.shから起動される) | `role-guarded` | 一部だけ: [incident_capture](../docs/ai/policies/incident_capture_policy.md) | `common_slack` notify tasks |

## 探し方

- 対象機器から探す: 上のカテゴリ表の「対象」を確認する。
- 処理名から探す: `rg -n '<keyword>' playbooks roles` を使う。
- 安全区分から探す: `rg -n '^# tester-gate:' playbooks/*.yml` を使う。
- 実装本体から入口を探す: role名を `rg -n '<role_name>' playbooks` で検索する。
- 定期実行を確認する: systemd timer は `roles/systemd_timers/defaults/main.yml`、
  Semaphore の template と schedule は `roles/semaphore_templates/defaults/main.yml`
  が正本である(2026-08-10 以降、schedule も closed-world でカタログ管理下にある)。
  **ただし定期実行の窓はこの2つに閉じていない** — UniFi、Proxmox、
  unattended-upgrades は別の管理元を持つ。cron を決める前に横断の一覧を確認する。

## 更新ルール

1. playbook追加時は、ファイルヘッダへ有効な `# tester-gate:` を記載する。
2. このカタログの該当カテゴリへ1行追加する。
3. 対象、用途、安全区分、主なroleが実装と一致することを確認する。Policy列には今あるPolicyを書き、
   無ければ`なし`と書く。Policyの新設はYoshinobuと協議して決める。
4. `scripts/check-tester-gate.sh` とsyntax checkを実施する。
5. Semaphore から実行する playbook の場合は、`roles/semaphore_templates/defaults/main.yml`
   の template を同じ変更で足す。schedule も要るなら**同じ変更で決める**
   (schedule を先に作らない。適用は template が先の2段階になる)。
   SAFE / SEMI-SAFE / UN-SAFE の分類はYoshinobuに確認して決める。
6. playbookを改名・移動する場合は、systemd timer、Semaphore カタログ、回復処理、
   ポリシー、実行例などの参照元も確認する。

`update-ssh-prompt.yml.bak` のようなバックアップファイルは実行入口ではないため、
このカタログには含めない。
