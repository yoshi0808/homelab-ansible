# Operator用の起動コマンドの要件(ADR-023)

2026-12-28 (JST)、Coordinator。quory の operator-runtime 側に置く wrapper の要件。**作るのはOperatorで、ansyでは operator-runtime を触らない。** ADR-023 とトークンの種類を足すrepoの変更がcommit / pushされてから作る。

## 決定(Yoshinobu、relay経由)

relayの3つの問いのうち3つ目「起動する人: 手動の1回目と確認が要る版は、よしのぶの承認のあとOperatorが起動する」への答え: 「3つともそれで、pushもOK」。

続けて、Coordinatorの2つの案への答え(2026-12-28):

- 「戻すジョブも、週次ジョブの手動起動も、承認のあとOperatorが起動していい」

週次ジョブの手動起動は、回数を限らず、毎回承認を得る。

## 起動してよいものと値

| テンプレート(quory上の名前) | 固定する値 | 選べる値 |
|---|---|---|
| `UN-SAFE: Monitoring weekly update` | なし | なし |
| `UN-SAFE: Monnie package update (apply)` | `monnie_package_update_operation=update` | `monnie_package_update_product` ∈ {grafana, loki, alloy, unpoller}、`monnie_package_update_version` は `^[0-9][0-9A-Za-z.+:~-]*$`(空は断る) |
| `UN-SAFE: Monnie package update (rollback)` | `monnie_package_update_operation=rollback` | `monnie_package_update_product` ∈ {grafana, loki, alloy, unpoller} |
| `UN-SAFE: Prometheus update check (apply)` | `prometheus_update_check_operation=update` | なし |
| `UN-SAFE: Prometheus update check (rollback)` | `prometheus_update_check_operation=rollback` | `rollback_to` は空か `^[0-9]+\.[0-9]+\.[0-9]+$` |

- 渡す変数は表の変数名だけ。ほかの変数(`prometheus_update_check_target_version` など版を名指しする変数、environment、limit、別のinventory)は渡さない。
- 名前で引いたテンプレートのIDとplaybookのパスが一致することを、起動の前に確かめる。
- 単製品のapplyで版を空にしないのは、承認の後で当てる範囲の版は名指ししないと当たらないため(空は同じ系統の最新で、週次ジョブと同じ)。版の存在・前進・系統の確かめはplaybookが行う。

## 起動を断る条件

`homelab-semaphore-query` で確かめ、次のどれかに当たるか、読めないときは断る。

- 上の5つのテンプレートのジョブが動いている
- `playbooks/ubuntu_vm_full_upgrade.yml`(どのnodeでも)、`proxmox_patch_weekly_full.yml` のジョブが動いている
- 版を上げる3つ(週次ジョブ、単製品のapply、Prometheusのapply)だけ: Proxmoxの週次パッチが直近24時間に失敗している。戻す2つには掛けない
- Semaphoreの版上げ・戻し(`semaphore_upgrade.yml`、`semaphore_upgrade_weekly.yml`)、initramfsの作り直しと再起動(`initramfs_rebuild_reboot.yml`)、VMの再起動(`recovery_vm_reboot.yml`)、証明書の更新(`cert_renew.yml`)のジョブが動いている
- 値が上の表に合わない
- 確認画面で承認されなかった

## 確認画面に出すもの

- テンプレート名と、渡す値。
- 単製品のapply: 製品、今の版(`SEMI-SAFE: Monnie package update (check)` の直近の結果)、当てる版、承認の後で当てる範囲かどうか、サービスが再起動すること、動作の確認に失敗したら自動で戻すこと。
- 単製品のrollback: 戻す先の版。Grafanaでは、当てた後にDBへ書かれた変更は戻したDBに入らないこと(当てた後のDBは別の場所に退避して残る)。
- 週次ジョブ: 5製品を順に当てること、見送る条件。
- Prometheus apply: repoのdefaultsの系統(commit済みであること)、今の版、当てる版。
- Prometheus rollback: 戻す先の版。

## トークン

ADR-022 のジョブで発行する。そのため、`roles/semaphore_operator_token/defaults/main.yml` の種類の表とテンプレートの選択肢に、種類 `monitoring-update` を1つ足す(ansyで実装し、commit / pushの承認を経る)。置き場はOperatorのユーザーの `~/.semaphore/`。

## 止めない

wrapperは job の停止を持たない。

## 起動のあと

job の結果は Slack の通知と `homelab-semaphore-query` で確かめ、チャットで報告する。
