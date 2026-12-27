# Operatorへ渡す要件: Semaphoreの週次版上げと手動ロールバックのwrapper(ADR-021)

作成: 2026-12-27 / Coordinator。operator-runtimeはquoryのOperatorが自分で変える(`docs/ai/roles/operator.md`)。ansyからは変えない。この文書は、Operatorがwrapperを作るときの要件である。作り方はADR-018 / 019のwrapper(`bin/semaphore-ubuntu-apply`、`bin/semaphore-initramfs-reboot`)に倣ってよい。

## 1. 起動できるもの

| wrapper(名前は案) | テンプレート | playbook |
|---|---|---|
| `bin/semaphore-upgrade-weekly` | `UN-SAFE: Semaphore upgrade weekly` | `playbooks/semaphore_upgrade_weekly.yml` |
| `bin/semaphore-upgrade-rollback` | `UN-SAFE: Semaphore rollback (rollback)` | `playbooks/semaphore_upgrade.yml` |

- テンプレートは名前で1件に解決し、playbookが上の表と一致することを確かめる。idを固定値で持たない
- `POST /project/<id>/tasks` に送るのは `template_id` と `environment` だけ。応答の `template_id` が違えば止めて非0で終わる

## 2. 受け付ける値

**weekly**(`environment` に入れる値)

| 値 | 形 | 既定 |
|---|---|---|
| `proceed_to_quory` | `true` / `false` | `false` |
| `allow_excluded_version` | `X.Y.Z`(数字とドットだけ)か空 | 空 |
| `quory_prepare_only` | `true` / `false` | `false` |

- `proceed_to_quory` と `quory_prepare_only` の両方が `true` なら起動しない
- ほかの値は受け付けない

**rollback**

| 値 | 形 | 既定 |
|---|---|---|
| `rollback_to` | `X.Y.Z` か空(空なら直近の退避) | 空 |

- `rollback` は常に `true` を送る。利用者からは受け付けない

## 3. 起動しない条件

- 値が2節の形に合わない
- `UN-SAFE: Semaphore upgrade weekly`、`UN-SAFE: Semaphore rollback (rollback)`、`UN-SAFE: Semaphore upgrade (apply)` のいずれかのジョブが、待ち・実行中にある
  - 入口は回ごとの入力ファイル(`/run/semaphore-upgrade-weekly.json`)を1つしか持たず、同時に走った回の入力を上書きして消す。この確認を省かない
- テンプレートが名前で1件に決まらない、またはplaybookが違う
- quory以外のホストで呼ばれた(hostnameで確かめる)
- トークンファイルが無い、読めない

## 4. 確認画面に出すもの

wrapperは呼ぶたびに確認画面を通す(Claude Codeの権限設定のask)。Operatorは確認画面の前に、チャットで次を示す。

**weekly**
- 渡す値
- 何が起きるか:
  - `quory_prepare_only=true`: 版は変えない。quoryで試験用ユーザーとトークンを作り、確認ジョブを1回流して片付ける
  - 既定(`proceed_to_quory=false`): 新版があればansyだけを上げ、試験用ジョブで確かめる。quoryは変えない
  - `proceed_to_quory=true`: ansyで合格した版でquoryも上げる。quoryのSemaphoreが再起動し、そのあいだジョブは動かない。動かなければ自動で戻す
  - `allow_excluded_version` があれば、その版の除外をこの回だけ外す
- 止まる条件: 新版が無い、digestが合わない、旧版より古い、ansyで合格していない(quoryへ進むとき)、起動元を確かめられない
- 今の版: quoryの版と、直近のweeklyジョブの結果(`homelab-semaphore-query` で読めるもの)。読めなければ「未確認」と書く

**rollback**
- 戻す先(`rollback_to`、空なら直近の退避)
- **消えるもの: 版上げのあとに走ったジョブの記録と、画面で変えた設定**(DBを版上げの前の退避へ戻すため)
- quoryのSemaphoreが再起動し、そのあいだジョブは動かない
- 戻した版は除外として記録され、次の週次版上げでは選ばれない(`allow_excluded_version` で名指ししたときだけ当てる)

## 5. 起動したあと

- 結果(time、値、result、task_id、detail)を `audit/` のjsonlへ1行追記する
- ジョブは止めない(ADR-021)。版上げと復元はジョブから切り離した処理で進むため、止めても版上げは止まらない
- `proceed_to_quory=true` と rollback では、最終の結果は切り離した処理がSlackへ通知する。Operatorは通知と `homelab-semaphore-query` で結果を確かめてチャットで報告する

## 6. トークン

- 専用のSemaphoreユーザー(project role `task_runner`)のトークン。ADR-018 / 019 / 020のトークンとも、guestトークンとも別にする。Operatorは読めない(`~/.semaphore/**` はReadのdeny)
- 置き場の案: `~/.semaphore/semaphore-upgrade-token`(yoshi、0600)
- 週次版上げが毎回作って消す試験用のトークン(`semaphore-upgrade-smoke`)とは別物で、wrapperからは使わない

### 6a. トークンはquoryのジョブが作る(Yoshinobu決定、2026-12-27)

専用ユーザーの作成とトークンの発行は、人ではなくquoryのAnsibleのジョブが行う。ジョブは、専用ユーザーをadminのAPIで作り、トークンをSemaphore CLI(`users token create`)で作って、`~/.semaphore/semaphore-upgrade-token` に0600で置く。週次版上げの `provision` が試験用トークンで同じことをしており、作り方は実機(ansy)で確かめてある。

- 要るもの: 新しいテンプレート1つ(classはYoshinobuが決める。EXEC-062)
- 変わる安全の範囲: 長く使うトークンをジョブが作り、Operatorのホームへ置くことになる。失効と作り直しもジョブでできるようになる
- ジョブの中身は記録021、ジョブを起動するwrapperの要件は記録022にある(ADR-022)。ジョブが最初にトークンを置くまで、wrapperはトークンが無いことを理由に止まる(3節)
