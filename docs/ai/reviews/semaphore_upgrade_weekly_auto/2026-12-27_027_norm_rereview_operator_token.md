# 規範文書の再レビュー: Operatorのwrapper用トークンを作るジョブ(ADR-022 / EXEC-060 v1.16)

2026-12-27 / Reviewer(document-norm-review、出力はcode-reviewの型)。記録026の再確認。対象は未commitのdiffと新規ファイル。この記録の作成以外、ファイルは変更していない。実ホストへ接続していない。sudoは使っていない。

## Summary

Verdict: **Approve**(条件付き。M1はCoordinatorの申告どおり「承認時にAcceptedへ直す」扱いで、commitと同じ単位で直すこと)。記録026のM2・M3とm1〜m4は文面で解消している。新しいblocking findingは無い。

## Critical Issues

なし。

## Major(blocking)

なし。ただし次の1点が、commit時の条件として残る。

- **M1(条件)**: ADR-022は `Status: Proposed` のまま。ADR-021は `Accepted`。Yoshinobuの文面承認を受けたら、同じcommitでAcceptedに直す。承認前に書き換えていないのは正しい。これが直らないままcommitされた場合は、blockingに戻る。

## 前回findingsの確認

| 項目 | 結果 | 根拠 |
|---|---|---|
| M2 | 解消 | ADR-022 Decisionの最初の1回の項に、EXEC-053の例外であること、wrapperが自分を起動するトークンを持つまでの起点であること、`operator-token` が使えなくなったとき(revoke、置き場のファイル消失、外からの失効)も同じ例外であることを書いた。`semaphore-upgrade` はwrapperの `ensure` で戻りボタン不要、とも書いた(m2も解消)。v1.16にも「EXEC-053の例外で、Yoshinobuが決めた」とある。EXEC-053本文は変えていない。 |
| M3 | 解消 | ADR-018・019・020に、ADR-021と同じ形でADR-022の注記が入った。020は「その job も停止しない」と書く。 |
| m1 | 解消 | semaphore.mdの新しい節に、roleがテンプレート単位に絞れないことと、ほかの用途へ流用しないことが入った。 |
| m2 | 解消 | 上のM2の項とConsequencesが、revoke以外の使えなくなる場合と、`semaphore-upgrade` のwrapperでの復旧を書く。 |
| m3 | 解消 | ADR-022が3か所(roleの表、catalogの `token_kind`、wrapperの一覧)と書く。記録021の7節も同じ。 |
| m4 | 解消 | 記録016の6aが「ユーザーはadminのAPI、トークンはCLI」に揃った。同記録の別の節も、ジョブの中身を記録021・022へ向ける形に直った。 |
| m5 | 確認のみ | 「Yoshinobu決定」の表現は残る。承認とcommitを1単位にする前提で許容。承認内容が変わったときに直す箇所は、ADR-022(Decision、Consequences)、v1.16、EXEC-060のUN-SAFE行の「ADR-021 / 022のjobは停止しない」、operator.mdの「ADR-022のjobも止めない」、semaphore.mdの新しい節、記録016の6aの6つ。 |

## Minor(non-blocking)

### m6. EXEC-053の例外が、Policy本文でなくv1.16(改訂履歴)にだけある

- 対象: `docs/ai/policies/execution_boundary_policy.md` のv1.16行。EXEC-053本文は変わっていない。
- 根拠: 履歴は日常的に読まれる場所ではない。ただしEXEC-060のUN-SAFE行から「ADR-022」を介してADR-022のDecisionに届き、そこに例外が書かれているので、読み手が例外にたどり着ける経路は成立している。Coordinatorが「v1.16に書く形」をYoshinobuに示す方針で、ここはYoshinobuの判断事項。
- 対応: Yoshinobuが本文に足す形を選んだ場合のみ直す。それまでは現状で足りる。

## Suggestions

- 記録026のSuggestions(semaphore.mdの「(2026-12-27、ansyで確認)」を本文から外せる、`~/.semaphore/**` のRead denyが支えであることの名指し)は、取り込まれていない。欠陥ではない。

## 確認したこと

- `git diff`(9ファイル)と新規ファイル(ADR-022、記録021・022)の該当節を読んだ。
- 列挙の整合: EXEC-060は4つ(018・019・021・022)で、operator.mdも「4つ」と同じ4つを挙げる。停止の扱い(018 / 019は確認画面、021 / 022は止めない)も両方で一致する。
- 古い記述の検索: `3つだけ`、`今は.*2つ`、`ADR-021 / 022`、`ADR-02[01]のjob` を `docs/ai/` と `roles/` で検索した。残るのは020の「今は018と019の2つ」だけで、同じ行の末尾の括弧書きがADR-021・022を足しており、文脈上矛盾しない。
- catalog(`roles/semaphore_templates/defaults/main.yml`)の追加: class UN-SAFE、`--limit quory`、`token_kind` の値が2つで、ADR-022と一致する。playbooks/README.mdの行も `check-mode-native` で、記述と合う。
- 規範本文(EXEC-060、operator.md)に、経緯・根拠・記録への参照が新たに入っていない。

## 未確認

- Operatorが動くquoryのOSユーザー、quoryでの実行、reconcile後の画面、最初の1回の操作、wrapperとの接続(実ホストへ接続しないため。記録024も未実施と明記)。
- Yoshinobuの承認結果そのもの。
- `files/__pycache__`(読めず検査していない)。

## 推奨テスト

- Accepted化のあとで `ADR-022` を `docs/ai/` 全体で検索し、Statusの食い違いが無いことを見る。
- commit前のstaged検査(IPv4、gitleaks)。

## Verdict

**Approve**。条件はM1(承認と同じcommitでADR-022をAcceptedへ)。m6はYoshinobuが選んだ形に従う。
