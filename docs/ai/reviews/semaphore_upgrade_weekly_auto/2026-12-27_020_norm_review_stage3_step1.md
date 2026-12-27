# 規範レビュー: ADR-021 とその反映(3段目1歩目)

Reviewer / 2026-12-27。対象はstaged diffのうち、ADR-021、EXEC-060とv1.15、operator.md、semaphore.md、016。ファイルは変更していない。実ホストには触れていない。

## Code Review: ADR-021 一式

### Summary
決定の主要点(承認後にOperatorが2テンプレートを起動、UN-SAFEのまま、最初の1回だけ承認、ロールバックの確認画面に消えるものを出す、版上げPolicy本文は入れない)は、4文書で一致している。ただしADR-021に、決定にも015計画にも無い「土曜13:00」が決まったように書かれている。Contextの「初回の数回」とDecisionの「最初の1回」も食い違う。ADR-020の本文に「今は2つ」が残っている。016の要件は実装と合っている。

### Critical Issues
| # | File | Line | Issue | Severity |
|---|---|---|---|---|
| 1 | docs/ai/adr/021-operator-starts-semaphore-upgrade.md | 10 | 「最終的には土曜 13:00 の schedule で自動に動かす」は、Yoshinobuの決定にも015計画にも無い。grepでも、docs/ai/reviews/semaphore_upgrade_weekly_auto/ と status.md に曜日・時刻の決定は見つからない(13:00は013の試験のトークン発行時刻だけ)。未決定の時刻が決定として規範に入っている。カタログのscheduleは未登録で、実装ヘッダも "No schedule is installed" と書く。曜日と時刻を消して「schedule(4歩目で入れる)」にする | Major |
| 2 | docs/ai/adr/021-operator-starts-semaphore-upgrade.md | 10, 17 と 30 | Contextの「schedule が入るまでの初回の数回」「結果を見ながら」と、Decisionの「承認は最初の1回だけ」が食い違う。決定は「最初の1回だけ」である。「数回」はこの決定を弱めるか、別の決定に読める。なお、scheduleが入るまでの手動起動は毎回確認画面を通る(第1の箇条)。「最初の1回」が何の1回かを書くこと。例: 「quoryへ進む版上げ(proceed_to_quory=true)のうち、Yoshinobuが承認するのは最初の1回で、それ以降はカタログのscheduleが承認なしで起動する」。承認の扱いがこの文書の中心なので、読み手が確定できる必要がある | Major |
| 3 | docs/ai/adr/021-operator-starts-semaphore-upgrade.md | 31, 34(と EXEC-060 135行、operator.md 56・57行、EXEC-060 v1.15) | 「jobは止めない」は、Yoshinobu未確認のCoordinator追加である。ADRは **Status: Proposed** のまま(3行目)だが、EXEC-060とoperator.mdは同じ内容を、Yoshinobu決定としてv1.15に書いた(「Yoshinobu決定、ADR-021」)。v1.15の履歴は、決定とCoordinator追加を区別できない。確認が取れるまでv1.15の括弧書きは「週次版上げと手動ロールバックを足した」までにとどめ、「jobは停止しない」は確認後に入れる。または、確認を取って決定にする。「任意の版を指定するupgradeは扱わない」は、既存の「扱わないもの」の延長なので問題ない | Major |

### Suggestions
| # | File | Line | Suggestion | Category |
|---|---|---|---|---|
| 4 | docs/ai/adr/020-operator-runs-safe-semi-safe-templates.md | 7, 21, 30 | 「UN-SAFEのうちOperatorが扱うのは2つだけ」「今は ADR-018 と ADR-019 の2つ」が、ADR-021で現在形のまま古くなった。ADR-019が018に対してしたのと同じ形で、ADR-020にも注記を足す(ADR-021で3つ目を足した、と1文)。ADR-018の30行、ADR-019の29行の括弧書き(「今も…の2つだけ」)も同じ。EXEC-060とoperator.mdは「3つ」へ直っているので、残るのはADR本文だけ | Minor |
| 5 | docs/ai/context/system/semaphore.md | 54 | 「quoryのOperatorがSemaphoreのjobを起動できるのは、Ubuntu月次applyを1台分だけ起動するwrapperからだけである」は、ADR-019 / 020のときから既に古く、今回さらに3つ増えた。今回の差分で触った節の隣なので、直す。例: 「この節のwrapperは、Ubuntu月次applyを1台分だけ起動する」 | Minor |
| 6 | docs/ai/policies/execution_boundary_policy.md | 135, 137 | EXEC-060の本文は、ADR-021のscheduleが承認なしでquoryを上げることを書いていない。「scheduleの変更」を扱わないものに挙げているので、矛盾はしない。ただしEXEC-060だけを読む人には、UN-SAFEが無人で動く経路が見えない。1文(承認はカタログのcommit / pushが担う)を足すか、ADR-021への参照で済ませるかをCoordinatorが決める。足さない場合、Findings 2が直れば足りる | Suggestion |
| 7 | docs/ai/adr/021-operator-starts-semaphore-upgrade.md | 36 | 「版上げそのものの Policy の本文は、仕組みを実機で確かめてから別に定める」は、決定の「今回入れない」より一段多く、時期の条件を足している。「入れない」までにとどめる | Suggestion |

### What Looks Good
- 決定との一致: 承認後にOperatorが起動(ADR 22行、EXEC-060、operator.md)、UN-SAFEのまま(016、catalogが `class: UN-SAFE`)、最初の1回だけの承認(ADR 30行)、手動ロールバックの確認画面に版上げ後のジョブの記録と画面での変更が消えることを出す(ADR 29行、016 60行)、版上げPolicy本文を入れない(ADR 36行)。
- ADR-019と同じ構成(Context / Options / Decision / Consequences)。トークンの別発行、wrapperが範囲を固定すること、playbookのgateが経路で変わらないこと、Consequencesの漏洩の扱いは、018 / 019 / 020と矛盾しない。
- EXEC-060、operator.md、ADR-021の3か所で、「3つだけ」「ADR-018 / 019は1台ずつ」「ADR-018 / 019のjobの停止は確認画面」「ADR-021のjobは止めない」が揃っている。EXEC番号の新設・退番なしの記載も正しい。
- code-delivery-to-production.md、autonomous_recovery_policy.md(AR-106)、operator-request-channel.mdは、「ADRで足したもの」という言い方で、数に依存していない。取り残しは無い(「2つだけ」等のgrepで確認した。ヒットはADR-018 / 019 / 020のみで、Finding 4)。
- semaphore.md新節は、トークンを他の3つ・guestと別に発行・失効すること、smokeトークンとの別物を明記し、既存の節と整合する。値や認証情報の実値は無い。
- 016と実装の一致: テンプレート名(`Semaphore upgrade weekly` / `Semaphore rollback`)、survey変数3つ(`quory_prepare_only` / `proceed_to_quory` / `allow_excluded_version`、defaults 387〜389行)とrollbackの `rollback` / `rollback_to`(378〜379行)、`--limit quory`、`proceed_to_quory` と `quory_prepare_only` の同時trueを入口で拒否(playbook assert)、`allow_excluded_version` の形(roles main.yml 12行の正規表現)、rollbackで戻した版が除外に入ること(detached 129行付近)、既定でansyだけ上げてquoryは変えないこと(playbookヘッダ)。
- 経緯・根拠の参照は少ない。ADR番号の参照はoperator.mdの既存の形(「決定の経緯はADR-…」)と同じで、lessonsやreviews記録への参照を規範本文に足していない。

### 確認していない点
- Semaphoreが、surveyに無い値を `environment` で受けるか(`allow_override_args` 等)は、実機のテンプレート設定なので未確認。016の「`environment` だけ送る」の成立はTesterの確認が要る。
- 016 5節の「`proceed_to_quory=true` とrollbackでは最終結果が切り離した処理からSlackへ通知される」のうち、`proceed_to_quory=false` でansyを上げる経路の通知は、roles側を全部は追っていない(016は「ansyだけ」の通知に触れていない)。
- operator-runtime(quory側)の現物は見ていない。

### Verdict
**Request Changes**(Finding 1〜3が解消するまでApproveを出さない)。Finding 1は削除で、2は文言の統一、3はCoordinatorがYoshinobuへ確認するか、v1.15の書き方を弱めるかのどちらかで足りる。規範本体の安全境界の消失や緩みは、確認した範囲では無い。
