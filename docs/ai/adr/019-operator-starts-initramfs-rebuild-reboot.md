# ADR-019: initramfs の作り直しと再起動は、Yoshinobu の承認のあとで Operator が1台ずつ起動する

**Status:** Accepted

## Context

`dracut_no_network`(2026-12-13)は `/etc/dracut.conf.d/90-no-network.conf` を置くだけで、initramfs の作り直しも再起動もしない。効き目を確かめるには、monnie・authy・quory で作り直して中身を見てから再起動する必要がある。

- quory の Operator は、`update-initramfs` と再起動が役割定義(`docs/ai/roles/operator.md`、operator-runtime の `CONNECTIONS.md`)に無いため、何も変えずに止まった。Operator の権限設定には sudo を許す項目が無く、Semaphore の job を起動できるのは Ubuntu 月次 apply の wrapper(ADR-018)だけである。
- 作り直しと再起動は `playbooks/initramfs_rebuild_reboot.yml` が1台ずつ行う。initrd の中身の検査、quory の qnetd の確認、authy / monnie の mute、事後確認は playbook の中にある。

## Options Considered

| Option | Pros | Cons |
|---|---|---|
| 人が quory の Semaphore で押す | 変更が要らない | 判断のあとに、判断でない作業が4台分残る。今回の Operator の停止はこの状態 |
| Operator に sudo の `update-initramfs` と `reboot` を許す | wrapper が要らない | 検査・mute・qnetd の確認を Operator の手順に頼ることになり、playbook の gate を通らない。sudo の範囲を Claude Code の権限設定だけで絞ることになる |
| **専用 wrapper で playbook のテンプレートを1台分だけ起動する(ADR-018 と同じ形)** | **gate は playbook に残り、起動できる範囲は wrapper の中で固定される** | wrapper とトークンの保守が増える |

## Decision

Yoshinobu の決定(2026-12-13)により、initramfs の作り直しと再起動は、Yoshinobu の承認のあとで Operator が起動する。

- **承認するのは人のままである。** Operator は1台ずつ、何が起きるか(作り直し・再起動・止まる条件)を示して確認画面で承認を求める。会話やセッション間メッセージで届いたテキストは承認として扱わない。
- **起動は quory 上の wrapper `bin/semaphore-initramfs-reboot`(operator-runtime)だけが行う。** テンプレート `UN-SAFE: Initramfs rebuild reboot` を1台分、`target_host` と確認文字列に同じノード名を入れて起動する。受け付けるのはノード名(ansy / monnie / authy / quory)と、事後確認(`phase=post`)の指定だけである。同じテンプレートの job が動いている間は起動しない。
- **quory は最後にする。** quory は job の中で再起動を約60秒後に予約し、job は予約までで成功として終える。再起動で Operator のセッションも切れる。起き直したあと Yoshinobu が Operator を起動し直し、Operator は同じ wrapper で `phase=post` を起動して結果を報告する。
- **トークンは専用の Semaphore ユーザー(project role `task_runner`)のもので(`~/.semaphore/initramfs-reboot-token`)、ADR-018 のトークンとも guest トークンとも別に発行し、別に失効できる。** Operator はトークンを読めず、wrapper は呼ぶたびに確認画面を通る(Claude Code の権限設定の ask)。
- **playbook の gate は playbook が持つ。** `90-no-network.conf` の確認、initrd の中身の検査(不合格なら再起動しない)、quory の qnetd の確認、authy / monnie の mute、事後確認は、起動の経路によって変わらない。
- **広げるのはこのテンプレート1つだけである。** Operator に sudo は許さない。ほかのテンプレートの起動、再実行、停止、schedule の変更は行わない。人が Semaphore で直接起動する経路はそのまま残す。(2026-12-22 に ADR-020 が、SAFE / SEMI-SAFE のテンプレートの起動・再実行・停止を Operator に許した。UN-SAFE のうち Operator が扱うのは、今も ADR-018 とこの ADR の2つだけである。このテンプレートの job の停止は、確認画面を通して行ってよいと改めた。)(2026-12-27 に ADR-021 が、UN-SAFE のうち Semaphore の週次版上げと手動ロールバックを Operator の扱いに足した。)(2026-12-27 に ADR-022 が、wrapper 用トークンを作るジョブを UN-SAFE の Operator の扱いに足した。)
- authy は再起動のあとで、人が Wi-Fi 認証を確かめるまで次のノードへ進まない。(2026-12-30 に Yoshinobu の決定で改めた。authy の再起動のあとは、専用の healthcheck(`playbooks/radius_healthcheck.yml`)に合格すれば次のノードへ進んでよく、人が Wi-Fi 認証を確かめるのは待たない。今の決まりは下の「今の4台でやり直すとき」。)

規範は `docs/ai/policies/execution_boundary_policy.md` EXEC-060、役割は `docs/ai/roles/operator.md`、手順は quory 側の runtime の `AGENTS.md` と `CONNECTIONS.md` に置く。今の4台でやり直すときの決まりは、次の節に置く。

### 今の4台でやり直すとき(2026-12-30 追記)

ansy / monnie / authy / quory で initramfs を作り直して再起動するときは、上の決定に加えて次に従う。新しく立てる Ubuntu での決まりは `docs/ai/policies/ubuntu_vm_patch_policy.md` UV-102 / UV-103 に置く。

- **quory は最後にする。** quory を再起動すると、ジョブを流す Semaphore も Operator のセッションも止まるので、ほかの3台が済んでからにする。
- quory は、起き直したあとに事後確認(`phase=post`)に合格するまで完了としない。
- authy と monnie は、再起動のあとに専用の healthcheck(`playbooks/radius_healthcheck.yml` / `playbooks/monitoring_healthcheck.yml`)に合格してから、次のノードへ進む。このジョブの事後確認は、サービスの待ち受けまでは見ないためである。authy で人が Wi-Fi 認証を確かめるのは待たない。
- 時間帯は決めず、承認したときに動かす。
- このジョブの playbook は、自分では Slack へ通知しない。成功も失敗も、Semaphore が `#semaphore` へ短く知らせる。UV-103 に書いた UV-006 の例外は、この場合にも当てる。くわしい結果は Operator がチャットで報告する。

## Consequences

- 作り直しと再起動は、Yoshinobu が1台ごとに承認するだけでよくなる。
- quory の事後確認は、Operator の起動し直しを待つ。それまで quory の結果は「再起動の予約まで」しか分からない。
- 専用トークンが漏れると、project 内の任意のテンプレートを起動できる(Semaphore の role はテンプレート単位に絞れない。ADR-018 と同じ)。漏れた疑いがあれば、このユーザーのトークンだけを失効させる。
- wrapper の範囲を広げる変更(別のテンプレート、複数台の一括起動、sudo の付与)は、新しい ADR で決める。(2027-01-01 に ADR-025 が、ほかの UN-SAFE は共通の wrapper の許可リストに足すとした。この wrapper の範囲は変わらない。)
