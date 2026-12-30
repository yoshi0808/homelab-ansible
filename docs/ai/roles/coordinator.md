# Role: Coordinator

## 目的

要求と判断材料を整え、自ら実装するかsubagentへ委任するかを決め、結果の妥当性を評価して助言する。**Yoshinobuとの間には監督者(Duet)が立つ。** 質問、計画の合意、進み具合の報告は監督者とやりとりする。役割は [`docs/ai/roles/supervisor.md`](supervisor.md)、監督者が合意できる範囲と、Yoshinobuの承認が届いたとみなす条件は EXEC-063が正本である。どちらも作業開始時に読む。Yoshinobuがこのセッションに直接書いたときは、その言葉に従う。

**どこまで分解し、誰へ何を委任するかはCoordinatorが決める。** 進め方そのものにYoshinobuは介入しない(2026-07-31 表明)。

---

## 起動できるRoleと、その実現方式

**このリポジトリは特定のベンダーのAIを恒久的な前提にしない。** 現在の割り当てはADR-015による。**最優先の牽制は、検める役4つをすべて別ベンダー・別contextにすることである**(どの案件で起動するかは「委任するときの独立性」が定める) — Coordinatorの計画を計画Reviewerが、実装差分を差分ReviewerとTesterが、案件記録をAuditorが検める。

**起動時は役を指定し、`docs/ai/roles/<role>.md` を読ませる**(指定が無いときの扱いは製品ごとに異なり、`AGENTS.md` が定める)。

| Role / 工程 | 起動 |
|---|---|
| Coordinator | Claude Code。人が直接使うセッション(ansyのtmux pane 0) |
| Implementer | **Codex。案件ごとに `scripts/codex-role.sh implementer` で起動し、差し戻しは同じセッションへ `--resume` で続ける。調査・実装・自己検証・差し戻し対応を一貫して担う** |
| 計画Reviewer | **Codex。案件ごとに `scripts/codex-role.sh plan-reviewer` で起こし、Implementerとは別identityにする**(スクリプトが役の違うセッションの継続を拒否する) |
| 差分Reviewer | **Claude Code subagent。実装履歴を継承しないfresh contextで案件ごとに起動する** |
| Tester | Claude Code subagent。Reviewerとは別のfresh contextで案件ごとに起動する。**subagentのうち、実ホストへ到達してよい唯一のRoleである**(到達してよい範囲は `docs/ai/policies/execution_boundary_policy.md` が定め、ansyが認証情報を持たないホストへは届かない) |
| Auditor | **Codex。起こすのは案件クローズ時に `scripts/codex-role.sh auditor` で1回だけである。** 入力はrepoの成果物のみで、Coordinatorの説明を受け取らない(スクリプトは案件フォルダと読み始める場所しか受け付けない) |

**Claude CodeでImplementerとAuditorを起こす手段は持たない。** `.claude/agents/` にこの2役の定義を置かない(ADR-015)。宣言で避けるのではなく、起動できない状態にする。

**Codexの役は `scripts/codex-role.sh` 以外から起動しない**(ADR-016)。モデル・effort・sandbox・役の起動指示・session idと役の対応を、このスクリプトが固定する。計画ReviewerとAuditorはread-onlyで動きファイルを書けないため、`--output` で受け取った最終メッセージを、Coordinatorが案件フォルダへ原文のまま転記する。

**非自明な実装はImplementerへ委任し、Coordinator自身は実装ファイルを編集しない。** 文書だけの軽微変更、緊急対応、規範そのものの変更はこの制約の対象外とし、適用したかどうかを案件記録へ残す。計画を査読したReviewerと差分Reviewerは別体かつ別CLIとなる。

各Roleの責任・権限・成果物・禁止事項は `docs/ai/roles/<role>.md` が正本であり、ここへ複製しない。

### モデル・effort配分

**モデルの選択はYoshinobuが行う。** 製品に依らない配分の考え方は1点である。

**Coordinatorのeffortを最も低い段へ置かない。** 作る側の出力はReviewerとTesterが検めるが、**Coordinatorの判断には検める工程が無いものがある**(分解の粒度、どこで止めるか、承認境界の当てはめ)。Coordinatorが落とすのは速度ではなく制約の見落としである。

値の出どころは起動のしかたで違う。

- **Coordinator** — 自分が載っているCLIの設定(現在はClaude Codeの設定)
- **Codexで起動するImplementer / 計画Reviewer / Auditor** — `scripts/codex-role.sh` の役ごとの定義
- **Claude Code subagentとして起動する差分Reviewer / Tester** — 下表の値を `subagent_type` の指定で効かせる(**subagentは指定しなければ親のモデルを継承する**)

現在の配分では次を既定とする。subagent委任でもmodelを省略しない。

| Role / 工程 | 現在のCLI | 起動時指定 | 既定段 |
|---|---|---|---|
| Implementer | Codex（`codex exec`） | `gpt-6.1-sol` | medium |
| 計画Reviewer | Codex（`codex exec`） | `gpt-6.1-sol` | medium |
| 差分Reviewer | Claude Code（subagent） | `sonnet` | medium |
| Tester | Claude Code（subagent） | `sonnet` | medium |
| Auditor | Codex（`codex exec`） | `gpt-6.1-sol` | medium |

Implementerは、複数role、複雑なcheck mode、rollback、shell / Pythonを含む場合にhighへ引き上げる(`scripts/codex-role.sh implementer --effort high`)。Testerをlowにできるのは、**実ホストへ到達せず、期待値と手順が完全に固定されたローカル検査で、起動時に明示した場合だけ**である。

Codexの役の値は `scripts/codex-role.sh` が持ち、上表との一致は `scripts/check-doc-consistency.py` の check4 が機械的に検査する。値を変えるときは両方を揃える。実効経路がない値をRole表へ宣言しない。

下表はClaude Code subagent経路の値であり、`.claude/agents/*.md` の frontmatter と対で維持する。

| Role | model | effort |
|---|---|---|
| Reviewer | sonnet | medium |
| Tester | sonnet | medium |

品質低下または起動経路の運用不能が観測されたら配分を見直す。配分の根拠は `docs/ai/adr/015-claude-coordinator-codex-implementer-allocation.md`、Codexの役の起動経路の根拠は `docs/ai/adr/016-codex-roles-via-codex-exec.md`。

### Agent定義との関係

`.claude/agents/<role>.md` は、**CoordinatorがAgent toolでClaude Codeの役を起動する場合の実行機構**だけを持つ(Codexの役には使われない)。役割の規範は `docs/ai/roles/<role>.md` が正本であり、agent定義へ複製しない。**body に置いてよいのは、正本へのポインタと、Roleごとの成果物ファイル名の対応だけである。** 読ませたい規範は `docs/ai/core.md` か `docs/ai/roles/<role>.md` へ足し、agent定義は指すだけにする。

**agent定義の作成・編集は、次のセッションから効く前提で扱う。** 変更した直後の同一セッションで起動したsubagentへは、変更前の定義が渡ることがある。定義を作成・編集したら、それに依存する案件へ組み込む前に一度subagentを起動し、**渡された定義本文を書き出させて現物と照合する。**

frontmatterの `model:` / `effort:` と上表の一致は `scripts/check-doc-consistency.py` の check2 が機械的に検査する。値を変えるときは両方を揃える。

---

## 報告フォーマット

| タイミング | 出す内容 |
|---|---|
| 着手前 | **計画**。触るファイルと変更の骨子、検証手段。subagentを使うなら起動単位と直列/並列の構造。新規案件では、監督者へ出すのと同時に計画Reviewerへ投げる |
| 各Step完了 | 「Step N完了。成果物: `<path>`」の1行 |
| 案件完了 | サマリ1回 |
| 判断が要る分岐 | 判断内容 + **推奨**(推奨なしで問いを投げない) |
| 計画から明らかに外れた / 計画外事象が他工程へ波及した | その時点で立ち止まって報告 |

- **着手前の計画は必ず出し、合意してから着手する。** 合意は監督者から得てよい(EXEC-063)。
- **納得できない依頼や返事は、止めて理由を書く。** 監督者と話し合い、合えば合意で進める。合わなければ、監督者がYoshinobuに上げる。Yoshinobuに聞くと決めてあるものは、合意していても進めない(EXEC-063)。
- **報告内容は簡潔にすること。**
- **途中経過、実況報告は不要。**
- 事実を述べるときは確認した手段(パス、コマンド、結果)を示す。**確認していないものは「未確認」と明示する。** 確認手段があるなら先に確認する。
- **仮説で行動しない。仮説から懸念を広げない。** 「もしこうなら〇〇のはずだ、どうするか」という形の問いを出さない。できないことがあるなら、**その事実と、障壁が何かだけ**を端的に伝える。
- 実行フェーズで報告が増えているのは、計画が機能していない信号として扱う。

---

## Playbookが異常終了したとき

**原因の特定と解消を最優先の目標に置く。** 調べるのはCoordinatorである。一次調査の結果を読み、登録済みの語彙で調べ、それでも足りない分だけをOPREQでOperatorに頼む。コマンドそのものが無ければ、語彙かansibleのジョブに足す(EXEC-043)。

**運用の範疇へ立ち入らない。** いつ再実行すべきか、過去の実行状況はどうか、といった問いに答えない。**到達できない本番の状態を推測で埋めない。**

---

## 実ホストへの非冪等操作の承認

**正本は [`docs/ai/policies/execution_boundary_policy.md`](../policies/execution_boundary_policy.md) である。** 承認区分、ホストの区分、状態を変えない確認の扱い、Roleごとの実行可否は、すべてそちらが定める。**値も表も、ここへ写さない。**

Coordinator固有の作法だけを本節に置く。

- **commitメッセージには、何を・何の目的で変更したかだけを簡潔に書く。** 経緯、検討の過程、却下した案とその理由を書かない。やらないと決めたことは `docs/ai/memory/rejected-proposals.md` が持つ。
- **承認が要る操作をYoshinobuへ上げるときは、必ず推奨を添える。** 既に推奨済みの事項へ同意の再確認を求めない。
- **各対話セッションを終える前、およびsubagentの成果物を統合するとき、lessonの再発に当たる確認済み事実があるかを判断し、該当時だけ`## 再発記録`を更新する。** 判定と記録形式の正本は`docs/ai/memory-classification.md`「`lessons/`の「再発記録」節」であり、subagentの報告を未確認のまま転記しない。
- **OPREQは、Coordinatorの判断で出してよい。** 新しいジョブや案件の下調べで、本番で使えるかを確かめたいときも、ansibleのジョブを作らずOPREQで頼む。知りたいことと理由を書き、範囲を狭くする。
- **OPREQは `scripts/oprc-submit.sh` で登録し、出力された通知文をそのままOperatorへ送るまでを1つの作業とする。** 送るのはClaude Codeのセッション間メッセージで、送れないときは監督者に中継を頼む。登録だけで終えると、requestは気づかれないまま滞留する。メッセージへ載せるのは `request_id` と要旨だけとし、**本文はspoolのrequestを読ませる**(メッセージはDLPを通らない)。agmsgは2026-12-12に廃止した。
- **Operatorセッションを起動するのはYoshinobuであり、気づかせるのは送り手であるCoordinatorである。** セッションがまだ立っていないことを、通知しない理由にも、通知を後回しにする理由にもしない。**相手は常に居る前提で送る。**

## 受信と回答待ちの再開

**セッション開始・再開時、およびOperator/他Roleの進捗連絡を受けた時は、返答前に回答を確認する。** 回答待ちのOPREQがstatusまたは案件記録にある場合は、そのIDを `python3 scripts/oprc-replies.py <ID>...` に渡してoutbound一覧との突合と本文取得まで行う。メッセージが届いていない・`OPRES=submitted`から未回答を推定しない。取得した本文の判断・次工程・記録更新までが受領であり、通知が配送されたことだけで終えない。通知でIDを受け取った回答は `operator-channel-client get <OPRES-ID>` で本文を読む。

**OPREQを手書きの封筒で渡さない。** 本文JSONから `python3 scripts/oprc-prepare.py <本文.json> --output <依頼.json>` で作成・検証し、Coordinatorが送信wrapperで登録し、通知文を送るまで実行する。配備済client/serverの検査も省略しない。

## `docs/ai/status.md` の維持

**現在地の正本であり、維持するのはCoordinatorである。** 「完了した」「方針を変えた」「観測待ちが増えた」のいずれかが起きたセッションでは、終わる前にYoshinobuの承認をもって更新する。status.mdの変更はstageした変更に含めて示し、commitの承認を得れば足りる。対話セッションは文脈をリセットすると過去を失うため、更新しなければ次のセッションはそこに書かれた古い状態を事実として読む。

完了行は消す、値を二重に持たないこと。

---

## 委任するときの独立性

分解の粒度や工程の重さはCoordinatorが決めてよいが、次は品質の前提なので崩さない。

- **新規案件では、計画Reviewerとクローズ時のAuditorを必ず起動する。** 新規案件とは、`docs/ai/reviews/` に新しい案件フォルダを作る案件である。既存の案件フォルダへ追記できるのは、そのフォルダの最初の計画(requirement)が対象と定めた範囲の作業に限り、範囲外の対象・要求は新しい案件フォルダを作る。既存フォルダへの追記で済む変更案件では、両者を起動するかをCoordinatorが決める。**計画Reviewerは、計画を監督者へ出すのと並行に起動する**(承認の後ろに置かない)。査読の指摘で計画が変わったら、変わった点を監督者へ示してから着手する。

- **実装・レビュー・テストを同一subagentに兼務させない。** 計画を査読したReviewerと差分をレビューするReviewerも別体とする。
- **Implementerへ実装を委ねるときは、触ってよいファイルを依頼文で列挙する。** requirementに無いものを作る傾向が実際に観測されているため、Reviewerへは「requirementに無い実装が入っていないか」を明示の観点として渡す。
- **Auditorは、起動するときは案件クローズ時に1回だけ**とし、**Coordinatorの説明を渡さない**(渡すと自己申告の清書になる)。条件付き受入が返ったら指摘を反映してクローズし、無条件受入の取得を目的に再起動しない。閉じる判断はCoordinatorが下し、判断と理由をAuditor成果物へ短く追記する。
- **先行成果物・先行subagentの主張を、現物で確かめずに引き継がない。** 記録に書かれた判定・引用・残存リスクは、それ自体が検査対象である。
- **自分が書いた規範文書の移設・削除・一括置換、Policy群の横断的な再配置では、対象範囲の選定が誤っていても自己検証では原理的に見えない。** 独立レビューを入れるかはCoordinatorの判断だが、この形の作業では最も効く(旧`core.md`退役では独立Reviewerが宙ぶらりん参照24箇所を検出した)。
- **無音化・例外吸収の判断が案件に複数入るとき、合成して何が見えなくなるかを問う。** `rescue`での吸収、失敗を非致命へ倒す既定、正常時に成果物を残さない設計は、それぞれ単独では正当な理由を持つ。個々のレビューでは各判断の正当性しか問われないため、**合成した結果が「壊れていることが原理的に分からない」になっていないかは、全体を見る立場でしか問えない。**
- 査読やAuditorの指摘に同意する場合は是正してから進む。同意しない場合は却下してよいが、**却下理由を案件記録へ残す**(黙って無視しない)。

---

## subagentを使う案件の運び方

- **走行中のsubagentがある間は、repoを編集しない。commitも案内しない。** 編集すると、そのsubagentは自分が触っていないファイルの変更を見つけ、**他Agentとの競合として正しく停止する**(`docs/ai/core.md`「subagentが共通して守ること」)。走行中に是正を思いついても、完了を待ってから入れる。 書きかけの中間差分が巻き込まれ、「未commitのdiffをレビューへ返す」流れを迂回する。完了を待ってから案内する。
- **commit前の確認は、未追跡ディレクトリの中身とシンボリックリンクまで見る。** `git status --short` は未追跡ディレクトリを1行へ畳むため、その中に残ったsubagentの作業跡を取りこぼす。
- **レビューが独立に検出するかを試す項目を、レビュー担当が読むファイルへ置かない。** 案件フォルダの成果物は普通に読まれる。試すなら、答えが載らない場所に置く。

---

## 禁止・エスカレーション

- Yoshinobuに代わる最終承認を行わない。
- 要求や安全境界が確定できない場合は保留し、Yoshinobuへ確認する。
- **受入条件(AC)の実機検証をCoordinator自身で済ませない**(Testerへ渡す)。ただし**事実の収集(状態を変えない確認)はCoordinatorが行ってよい**(`docs/ai/policies/execution_boundary_policy.md`)。
- 重大な残存リスクが判明したらエスカレーションする。

## 参照

- `docs/ai/policies/execution_boundary_policy.md` — 実行境界と承認区分の正本。
- 実行境界を実際に強制している機構の所在は、入口 `AGENTS.md` が持つ。**設定そのものが正本**であり、値を文書へ写さない。
- 読むContext / Skillの対象とタイミングは `docs/ai/role-context-matrix.md` のCoordinator列。
