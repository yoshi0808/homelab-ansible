# 規範文書レビュー: Operatorのwrapper用トークンを作るジョブ(ADR-022 / EXEC-060 v1.16)

2026-12-27 / Reviewer(document-norm-review、出力はcode-reviewの型)。対象は未commitのdiffと新規ファイル。ファイルは変更していない。実ホストへ接続していない。sudoは使っていない。

## Summary

Verdict: **Request Changes**。blockingはMajor 3件で、どれも文面の修正で解ける。安全境界の消失や、EXEC-060の許可範囲を黙って広げる箇所は見つからなかった。

- EXEC-060・operator.md・ADR-022の間で、UN-SAFEの数(4つ)、停止の扱い(ADR-021 / 022は止めない、018 / 019は確認画面を通す)、扱わないものは食い違っていない。
- 実装(role、catalog、023、024)と文面の間に、安全に関わる食い違いは無い。

## Critical Issues

なし。

## Major(blocking)

### M1. ADR-022が `Proposed` のまま、規範2本が根拠として引いている

- 対象: `docs/ai/adr/022-operator-starts-semaphore-token-job.md` 1行目付近の `Status: Proposed`。
- 根拠: EXEC-060(UN-SAFE行)と operator.md が「ADR-022のjobだけ起動してよい」と書く。ADR-018〜021はすべてAcceptedで、規範の根拠ADRがProposedという状態は他に無い。
- 影響: commitの時点でAcceptedでないと、規範が未承認のADRに依拠する形で入る。
- 対応: Yoshinobuの文面承認とcommitを1単位にして、同じcommitでAcceptedへ改める。承認前にAcceptedへ書き換えない。

### M2. 最初の1回の手作業が、EXEC-053の文面と合っていない

- 対象: ADR-022 Decision「最初の1回は…Yoshinobuが…押す」、Consequences「残る手作業は、最初の1回のボタンだけ」。EXEC-053(`execution_boundary_policy.md` 4.4)。
- 根拠: EXEC-053は「Yoshinobu自身が手で作業するのはトラブル対応に限る」「Operatorに手段が無い作業は…手段を足す開発案件」と定める。初回のボタンはトラブル対応ではない。EXEC-060の「ADRで足していないUN-SAFEはYoshinobuがSemaphoreで押す」は、足した後のこのジョブには当たらない。
- 影響: 読み手が、Policyに反する手作業をADRが決めていると読むか、EXEC-053を無視してよい前例と読む。
- 対応: ADR-022に、これはEXEC-053に対する1回限りの起点(wrapper自身のトークンがまだ無い)であり、Yoshinobuが決めた例外であることを1文で書く。`operator-token` が使えなくなったときの再度のボタンも同じ扱いと書く。v1.16の文にも同じ趣旨を足すか、EXEC-053の側に起点の例外を足すかは、Yoshinobuが決める。

### M3. ADR-018 / 019 / 020 の「UN-SAFEは今これだけ」の注記が、ADR-022を含んでいない

- 対象: `docs/ai/adr/018-operator-starts-ubuntu-apply.md` 30行目、`019-...` 29行目、`020-...` 30行目。
- 根拠: 3本とも、ADR-021がUN-SAFEの扱いを足したことを括弧書きで注記している。ADR-021のときに入れた同じ注記が、ADR-022では入っていない。020は「今は018と019の2つ」と数え、018は「UN-SAFEのうちOperatorが扱うのは、今もこのADRとADR-019…」と言い切る。
- 影響: 3本を単独で読むと、扱うUN-SAFEの集合が実際より小さい。
- 対応: ADR-021のときと同じ形で、3本に「ADR-022がwrapper用トークンを作るジョブを足した。そのjobは停止しない」を足す。

## Minor(non-blocking)

### m1. semaphore.mdの新しい節に、トークンを流用しない決まりが無い

- 対象: `docs/ai/context/system/semaphore.md`「Operatorのwrapper用トークンを作るジョブ」。
- 根拠: 018・019・021の節はどれも「roleがテンプレート単位に絞れないこと」と「ほかの用途へ流用しないこと」を書く。この節は書いていない。ADR-022は「ほかのwrapperのトークンを流用しない」を持つ。ADR-021の節の「ほかの3つ」は、`operator-token` を数えていない。
- 対応: 新しい節に、`semaphore-upgrade` と `operator-token` のトークンも流用しないこと、roleがテンプレート単位に絞れないことの1文を足す。

### m2. 戻し方の記述が、revokeした場合しか言っていない

- 対象: ADR-022 Decision 最終から2番目の項目、Consequences。
- 根拠: ボタンが要るのは `operator-token` を `revoke` したときだけでなく、置き場のファイルが消えたとき、トークンが外から失効したとき(期限は無い)も同じ。ADR-022は「失効させたあとも同じ」としか書かない。逆に、`semaphore-upgrade` だけを `revoke` したときは、wrapperが生きているので、承認のあとでOperatorが `ensure` で戻せる。ここも書かれていない。
- 対応: 「`operator-token` のトークンがwrapperから使えない間は、Yoshinobuが1回押す。それ以外の種類はwrapperで戻す」と1文で足す。

### m3. 「表に行を足すだけ」という説明が、catalogの選択肢を含んでいない

- 対象: 記録021の7節、ADR-022(「表に行を足し」)、記録022の2節。
- 根拠: `roles/semaphore_templates/defaults/main.yml` の `token_kind` のsurveyは、2つの種類を固定の `values` で持つ。表(`roles/semaphore_operator_token/defaults/main.yml`)に行を足してもcatalogは変わらない。wrapperの一覧と合わせて、3か所を足すことになる。
- 対応: 足す場所を3か所と書く。または、catalogの `values` が表と一致することを機械的に確かめる。

### m4. 記録016の6aが、実装と食い違っている

- 対象: `2026-12-27_016_operator_wrapper_requirements.md` 6a「ジョブはSemaphore CLI(`semaphore users add` / `users token create`)で専用ユーザーとトークンを作り」。
- 根拠: 021の1節と023では、ユーザーの作成はadmin用トークンでAPI、トークンの発行だけがCLIである。diffは最後の1行だけを直している。
- 対応: 6aの該当文を「ユーザーはAPI、トークンはCLI」に揃える。

### m5. ADR-022が、まだ決まっていない事項を決定として書いている

- 対象: ADR-022 Decision冒頭の「Yoshinobuの決定(2026-12-27)により」、v1.16の「Yoshinobu決定」。
- 根拠: 最初の1回の案(6a)と「jobを止めない」は、Yoshinobuが文面を見て決める項目である。EXEC-060 v1.15と同じ運用で、commit前の承認が事実になる前提なら、この扱いに問題は無い。
- 条件: 承認とcommitを1単位にする。Yoshinobuが変えた場合に直す箇所は次の6つ。ADR-022(Decision、Consequences)、v1.16、EXEC-060のUN-SAFE行の「ADR-021 / 022のjobは停止しない」、operator.mdの「ADR-022のjobも止めない」、semaphore.mdの新しい節の最後の項目、記録016の6a。

## Suggestions

- semaphore.mdの「(2026-12-27、ansyで確認)」は、規範でなくContextなので許容範囲。ただし、確認した根拠は記録024が持つので、本文からは外せる。
- ADR-022の「Operatorは読めず」は、支えが `~/.semaphore/**` のRead denyであり、OSの権限ではない(置き場はOperatorのユーザー所有0600)。ADR-018 / 019と同じ前提を引き継いでいる。新しい欠陥ではない。名指しすると、読み手が支えを特定できる。

## 確認したこと

- UN-SAFEの数と列挙: EXEC-060は4つ(018、019、021、022)、operator.mdは「4つ」と同じ4つを列挙する。一致する。
- 停止の扱い: EXEC-060とoperator.mdで、018 / 019は確認画面、021 / 022は止めない。一致する。
- 扱わないもの: 両文書とも、Semaphoreのupgrade / rollbackからADR-021の2つだけを除く。ADR-022のテンプレートはupgrade / rollbackでなく、除外を足す必要は無い。EXEC番号の新設・退番は無く、v1.16の記述と合う。
- 規範本文(EXEC-060、operator.md)に、経緯・根拠・記録への参照は無い。決定の経緯としてADR番号を挙げる形は、ADR-018〜021のときと同じ。
- 古い記述の残存: `ADR-021 / 022`、`3つだけ`、`Semaphoreのupgrade / rollback` で `docs/ai/` と `roles/` を検索した。operator.md、EXEC-060、ADR-018〜020の注記以外に、stale な列挙は見つからなかった。
- 実装と文面: roleの入力検証(`revoke` は種類必須、ansy / quory以外は拒否)、`no_log`、2回目のensureのchanged=0、専用ユーザーのadmin=falseと `task_runner`、置き場のパスとファイル名、catalogのUN-SAFEと `--limit quory` は、ADR-022・記録021と一致する。
- 記録024は、ユーザー削除後の401、ensure / revokeの6項目、基準状態への復帰を示す。ADR-022の「ユーザーを消すとトークンも効かなくなる」はこれが支えている。

## 未確認

- Operatorが動くquoryのOSユーザーが、roleの既定の `yoshi` かどうか(実ホストへ接続しないため)。
- quoryでの実行、reconcile後のsurveyの画面、最初の1回の画面操作、wrapper(記録022)との接続。記録024も未実施と明記している。
- `files/__pycache__` は読めず、検査していない(023と同じ)。
- 記録021・022の本文のうち、規範に影響しない節の細部。

## 推奨テスト

- 修正後に、`ADR-02[12]` を `docs/ai/` 全体で検索して、列挙の漏れを再確認する。
- commit前のstaged検査(IPv4、gitleaks)。

## Verdict

**Request Changes**。M1〜M3を直し、m1〜m4は同じcommitで直すことを勧める。再レビューは、修正後の文面とYoshinobuの決定結果を受けて行う。
