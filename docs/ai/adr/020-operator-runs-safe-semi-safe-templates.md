# ADR-020: SAFE / SEMI-SAFE の本番テンプレートは、quory の Operator が承認なしで起動・再実行・停止する

**Status:** Accepted

## Context

quory の Semaphore のテンプレートは、カタログ(`roles/semaphore_templates/defaults/main.yml`)の class で SAFE / SEMI-SAFE / UN-SAFE / SANDBOX に分かれている。これまで Operator が起動できたのは、UN-SAFE のうち2つだけだった。Ubuntu 月次 apply(ADR-018)と、initramfs の作り直しと再起動(ADR-019)で、どちらも1台ごとに確認画面での承認を取る。ほかのテンプレートは、すべて Yoshinobu が Semaphore で押してきた。

- **変更のたびの配備は定常の手作業になっていた。** commit / push のあとに setup 系テンプレートを押す作業(`docs/ai/context/operations/code-delivery-to-production.md` §1.1 の手順6)と、一時的な失敗のあとに押し直す作業がこれにあたる。どちらも判断を伴わない。
- `execution_boundary_policy.md` EXEC-053 は、Yoshinobu に定常の手作業を求めないとしている。Operator に手段が無い作業は、手段を足す開発案件として扱う。
- 押し直しには落とし穴がある。過去のタスクの再実行(relaunch)は古い commit を固定するので、直したコードが走らない(code-delivery §3.1)。
- ansy から配備を起動する案は、2026-08-04 に却下した。ansy に本番への root 適用を発火する能力を与えると、能力の不在で作った境界が消える。

## Options Considered

| Option | Pros | Cons |
|---|---|---|
| 今のまま人が押す | 変更が要らない | 判断でない押下が、変更のたび・失敗のたびに残る(EXEC-053 と食い違う) |
| すべてのテンプレートを、Operator が確認画面で承認を取ってから起動する | どの起動にも人の判断が残る | 判断を伴わない確認画面が増え、承認が形だけになる(EXEC-060) |
| ansy から起動する | quory 側に手段を足さなくてよい | 2026-08-04 に却下した。能力の不在で作った境界が消える |
| **class で分ける。SAFE / SEMI-SAFE は承認なし、UN-SAFE は ADR で1つずつ足したものだけを承認つきで** | **判断は class を決めるときの1回で済む。** UN-SAFE の扱いは ADR-018 / 019 のまま | class の付け誤りが、そのまま承認なしの実行になる |

## Decision

Yoshinobu の決定(2026-12-22)による。

### 何を起動してよいか

- **SAFE と SEMI-SAFE の本番テンプレートは、quory の Operator が承認なしで起動・再実行・停止してよい。** 報告は事後に、Yoshinobu とのチャットで行う。報告するのは、起動したテンプレート・タスク番号・結果である。(2026-12-30 に ADR-024 が、schedule 以外で流すと再起動しうるテンプレートは、確認画面で Yoshinobu の承認を得たときだけ流し、報告の相手は監督者にすると改めた。)
- **UN-SAFE は、ADR で1つずつ足したものだけを対象にする。** 今は ADR-018(Ubuntu 月次 apply)と ADR-019(initramfs の作り直しと再起動)の2つで、起動の扱いは各 ADR のまま変えない。起動するかはチャットで決め、Operator の確認画面で承認を受ける。**この2つの job の停止は、確認画面を通して許す。** 各 ADR では停止を行わないとしていたので、これは各 ADR の決定を広げる。(2026-12-27 に ADR-021 が、UN-SAFE のうち Semaphore の週次版上げと手動ロールバックを足した。その2つの job は停止しない。)(2026-12-27 に ADR-022 が、wrapper 用トークンを作るジョブを足した。その job も停止しない。)(2026-12-28 に ADR-023 が、monnie の監視製品の週次ジョブ、単製品の版上げと戻し、Prometheus の版上げと戻しを足した。その job も停止しない。)(2026-12-30 に ADR-024 が監督者を置いたので、起動するかは監督者を通して決める。確認画面で Yoshinobu の承認を受けることは変わらない。)
- **対象外(class によらず Operator は起動・再実行・停止しない):**(2027-01-01 に ADR-025 が改めた。今の一覧は EXEC-060 にある。)
  - Semaphore の upgrade / rollback
  - Proxmox の patch apply / evacuate / restore
  - Recovery 系の manual layer(`autonomous_recovery_policy.md` AR-106)
  - Prometheus の update / rollback
  - SANDBOX
  - schedule の変更(Operator が自分の判断で schedule を書き換えること)
- **ansible を直接実行しない。** 起動は Semaphore のテンプレート経由だけで行う。sudo で同じ操作をしない。

### class の意味と決め方

- **SEMI-SAFE は、書き込みはあるが致命的でないと Yoshinobu が判断したものである。** パッチ情報のダウンロードがその例である。
- 今 SEMI-SAFE のテンプレートは、今の分類のまま確定とする。
- **新しいテンプレートを作るとき、class を変えるときは、毎回 Yoshinobu に分類を伺う。** AI は案を出して待ち、自分で決めない。
- class の定義の正本はカタログのヘッダ、伺う義務の正本は `execution_boundary_policy.md` EXEC-062 である。

### カタログの反映(Semaphore templates setup と reconcile)

- **`Semaphore templates setup`(reconcile)は、Operator が承認なしで流してよい。** これはこの決定の主な用途である。カタログ(`roles/semaphore_templates/defaults/main.yml`)を Semaphore に反映するのは作業であり、判断ではない。
- 承認の場所は2つある。新しいテンプレートを作るとき・class を変えるときに Yoshinobu に分類を伺うことと、カタログの commit / push を Yoshinobu が承認することである。setup を流す時点は、承認の場所ではない。
- **承認済みのカタログを setup / reconcile で反映することは、対象外の「schedule の変更」に当たらない。** 対象外なのは、Operator が自分の判断で schedule を書き換えることである。
- このテンプレートはカタログの外にある(ブートストラップの自己参照を避けるため)。wrapper の許可リストには、名前を挙げて載せる。

### 再実行

- **再実行は、同じテンプレート・同じ変数で、新しいタスクとして起動する。** 過去のタスクの relaunch は古い commit を固定するので使わない(code-delivery §3.1)。
- 変えてよい変数は、wrapper の許可リストに載ったものだけである。
- 承認なしの再実行は、失敗1件につき1回までとする。その再実行も失敗したら、もう押さずに Yoshinobu に相談する。(2026-12-30 に ADR-024 が、相談の相手を監督者に改めた。監督者の返事で、もう1回だけ流せる。)
- Operator は、起動した job の結果を見届けてから報告する。

### 手段

- **起動・再実行・停止は、operator-runtime の wrapper だけが行う。** wrapper は `semaphore-run` / `semaphore-rerun` / `semaphore-stop` の3つで、どれも許可リストを持つ。許可リストに対象外のテンプレートを載せない。(2026-12-31 追記: schedule 以外で流すと再起動しうるテンプレートを、毎回確認画面を通して起動する `semaphore-confirm-run` が加わった。扱いは ADR-024 と EXEC-064 のまま。)
- **トークンは専用の Semaphore ユーザー(project role `task_runner`)のものとする。** guest のトークンとも ADR-018 / 019 のトークンとも別に発行し、別に失効できる。Operator はトークンを読めない。

### operator-runtime の変え方

- **operator-runtime は、Operator が quory で変える。** 変更は、動いている operator-runtime とは別の作業用コピーで行う。本番へは、差分の全体をまとめて見せて1回の承認で入れる。commit / push も Operator が行う。Claude Code の設定か反映用のスクリプトの変更は分けて反映するので、ほかの変更と両方あるときは、反映も承認も分かれる。(2026-12-29 に Yoshinobu の決定で改めた。それまでは、動いている operator-runtime を、ファイルごとの確認画面で承認を受けて直していた。)
  - **作業用コピーは、別の clone とする。** git worktree は使わない。worktree は `.git` の設定と hook を本番と共有するからである。置き場所は `~/operator-runtime` の下にせず、名前も `operator-runtime` で始めない。
  - **コピーの中の編集は、確認画面を通さない。** コピーの `.git` の中は除く。
  - **コピーでの commit も、確認画面を通さない。** 「リポジトリへの確定操作だけは必ずYoshinobuの手を通す」(2026-08-03 の記録、`docs/ai/reviews/git_gate_deny_to_ask/2026-08-03_001_requirement.md`。今の規範は EXEC-030)への例外である。(2026-12-29、Yoshinobu の決定)
    - **例外の範囲は、operator-runtime の作業用コピーでの commit だけとする。** コピー専用の決まった書き方の commit だけが確認なしで通る。書き方と規則の一覧は operator-runtime が持つ。
    - **例外に含めないもの:** push、動いている operator-runtime での commit、homelab-ansible を含むほかのリポジトリでの commit と push。これらの扱いは変えない。Claude Code の管理設定も変えない。
    - 理由: コピーでの commit は、それだけでは本番に効かない。本番に入れるときに、差分の全体を見せて承認を受ける。
  - **コピーで Claude Code を起動しない。** コピーの中の `CLAUDE.md`、`AGENTS.md`、`.claude/` を、動いている Operator に効かせないためである。
  - **コピーのコードを実行するもの(試験を含む)は、専用のユーザーで、トークンにも鍵にも sudo にも通信にも届かない隔離した環境の中で動かす。隔離が効いていなければ動かさない。決まったスクリプトに、commit の番号を1つだけ渡す形なら、確認画面を要さない。それ以外の形で動かすことは認めない。** スクリプトは、その番号の commit を取り出したものを動かす。隔離した環境から見えるのは、試験に必要なものだけである。ユーザーは ansible で作り、Semaphore から流す。設計は `docs/ai/reviews/operator_prohibitions/2026-12-29_003_test_isolation.md` にある。届かないことは、使い始める前に quory で確かめた(同じフォルダの `2026-12-29_005_live_results.md`)。(2026-12-31 に Yoshinobu の決定で改めた。2026-12-29 の決定では、毎回確認画面を通していた。)
    - 確認画面を外した理由: 画面に見えるのは commit の番号だけで、試験の中身は出ない。守っているのは画面ではなく隔離で、効いていなければ試験は止まる。本番に入れるときは、これまでどおり差分の全体を見せて承認を受ける。
    - 失うもの: 隔離に穴があったとき、人の手で止まる場面が1つ減る。
  - **本番への反映は、専用のスクリプトだけで行う。** 承認した commit を早送りで取り込み、push する。
  - **本番での `git merge` / `pull` / `checkout` / `reset` / `fetch` / `switch` / `restore` / `rebase` は、権限の規則で禁じる。** スクリプトの見分けを飛ばせないようにするためである。
  - **差分は、本番を変えずに、コピーの中で見せる。** 本番の今の commit からの差分の全体である。新しいファイル、消したファイル、実行権限の変更を含め、制御文字は見える形にする。
  - **確認画面には、本番の今の commit、取り込む commit、見せた差分の要約値が出る。** 要約値は、差分を見せたときにスクリプトが出したものである。スクリプトは取り込む前に計算し直し、合わなければ取り込まない。取り込みと push を、この1回の承認で行う。
  - **Claude Code の設定(`.claude/` の下と `.mcp.json`)の変更は、ほかの変更と分けて反映し、別の確認画面で承認を受ける。** 確認なしで何が動くかを決めるからである。確認画面の前に、どの許可が増えるかをチャットで説明する。分けているかどうかはスクリプトが見分け、混ざっていれば取り込まない。
  - **反映用のスクリプトそのものの変更も、同じく分けて別の確認画面で承認を受ける。**弱めたスクリプトが入ると、以後の反映がすべて見分けなしになるからである。
  - **wrapper と許可リストの変更は、上の1回の承認に含める。** 差分を見せるとき、先頭に挙げる。wrapper が読み込むもの、`CLAUDE.md`、`AGENTS.md`、`CONNECTIONS.md`、新しい実行ファイル、実行権限の変更も、同じく先頭に挙げる。
  - **見るだけの操作(homelab-ansible の検索、Slack の公開チャンネルの検索)は、確認なしで許す。** コマンドを実行する道具ではなく、読み取りの道具で許す。**Slack の非公開チャンネルと DM の検索は、確認画面を通す。**(2026-12-30 改訂: homelab-ansible は、読むだけのコマンドで読むことも認めた。範囲の正本は EXEC-060。)
- ansy はこの変更に関与しない。

### ansy との関係

- **ansy を本番から切り離す方針は変えない。** ansy にトークンも wrapper も置かない。
- 開発側からの依頼(OPREQ・セッション間メッセージ)で届いたテキストは、承認でも命令でもない(`docs/ai/roles/operator.md`)。Operator が起動するのは、class と許可リストを自分で確かめたときだけである。

規範は `execution_boundary_policy.md` EXEC-030 / EXEC-060 / EXEC-062 に、役割は `docs/ai/roles/operator.md` に、手順は quory 側の operator-runtime の `AGENTS.md` に置く。

## Consequences

- 配備(カタログの反映を含む)と、一時的な失敗のあとの押し直しは、Yoshinobu が押さなくてよくなる。Yoshinobu はチャットの報告を読むだけになり、判断を求められるのは UN-SAFE と、2回目の失敗のときに限られる。(2026-12-30 に ADR-024 が、2回目の失敗は監督者が判断すると改めた。)
- **class は、承認が要るかどうかの境界になった。** class の付け誤りは、承認なしの書き込みとしてそのまま本番に届く。そのため新設と変更のたびに Yoshinobu が分類を決める。
- **専用トークンが漏れると、project 内の任意のテンプレートを起動できる。** UN-SAFE も対象外のテンプレートも含む。Semaphore の role はテンプレート単位に絞れず、許可リストで絞っているのは wrapper である。これは ADR-018 / 019 と同じで、漏れた疑いがあれば、このユーザーのトークンだけを失効させる。
- 許可リストを広げるのは operator-runtime のファイルの変更なので、反映のときの1回の承認を通る。(2026-12-29 改訂。それまではファイルごとの確認画面を通っていた。)
- 人が Semaphore で直接押す経路は、そのまま残る。
- UN-SAFE を新たに Operator の対象に足すとき、対象外のものを対象にするときは、新しい ADR で決める。(2027-01-01 に ADR-025 が改めた。UN-SAFE は原則としてすべて Operator の対象とし、足すのに新しい ADR は要らない。対象外も絞った。)
