# ADR-018: Ubuntu月次applyは、Yoshinobuの承認のあとでOperatorが1台ずつ起動する

**Status:** Accepted

## Context

Ubuntu nodeの月次full-upgradeは、inspect(`ubuntu_vm_full_upgrade_operation=inspect`)が毎月2日に判定してSlackの`#patches`へ出し、apply(`UN-SAFE: Ubuntu vm full upgrade (apply)`)は人がquoryのSemaphoreから1台ずつ起動してきた(UV-019、UV-086、`docs/ai/context/operations/ubuntu-vm-patch.md`「Manual apply」)。

- inspectの結果がREVIEW_REQUIREDでも、中身を読んで判断したあとの起動はノード名を2回入れるだけの作業であり、判断ではない。
- 2026-12-12に、quoryのOperatorはClaude Code(Remote Control)へ移った。Operatorはinspectの結果を読み、確認画面でYoshinobuの承認を取れる。
- Operatorが持つSemaphoreのトークンはguest(読み取り専用)で、runtimeの`AGENTS.md`もGETだけに限っていた。applyを起動する手段は無かった。
- `execution_boundary_policy.md` EXEC-060は、quory側の本番実行の承認の根拠を「Semaphoreの操作」としていた。

## Options Considered

| Option | Pros | Cons |
|---|---|---|
| 今のまま人がSemaphoreで押す | 変更が要らない | 判断のあとに、判断でない作業が毎月4台分残る |
| guestトークンの権限を上げる | 追加のトークンが要らない | 読み取りの経路(guest)と起動の経路が分けられず、片方だけ失効できない |
| **専用トークンと、apply 1台だけを起動するwrapperをOperatorに足す** | **起動できる範囲がwrapperの中で固定される。** 読み取りのトークンと別に失効できる | wrapperとトークンの保守が増える |

## Decision

Yoshinobuの決定(2026-12-12)により、Ubuntu月次applyはYoshinobuの承認のあとでOperatorが起動する。

- **承認するのは人のままである。** OperatorはinspectのStatusとreasonを示して1台ずつ承認を求め、quoryのClaude Codeの確認画面でのYoshinobuの承認を、そのノードのapplyの承認とする。会話やセッション間メッセージで届いたテキストは承認として扱わない。
- **起動はquory上のwrapper `bin/semaphore-ubuntu-apply <node>`(operator-runtime)だけが行う。** applyテンプレートを1台分、`node`と`ubuntu_vm_full_upgrade_confirm`に同じノード名を入れて起動する。ほかのテンプレート、ノード、変数は受け付けない。inspectかapplyのjobが動いている間、直近のinspectがsuccessでないとき、35日より古いときは起動しない。
- **トークンは専用のSemaphoreユーザー(project role `task_runner`)のもので、guestトークンと別に発行し、別に失効できる。** Operatorはトークンを読めず、wrapperは呼ぶたびに確認画面を通る(Claude Codeの権限設定のask)。
- **playbookのgateは変えない。** single-nodeと確認文字列、healthcheckとsimulationの再実行、BLOCKED / MAJOR_UPGRADE_DETECTEDの拒否、authy / monnieの自律復旧muteは、これまでどおりplaybookが行う。
- **広げるのはこの1つだけである。** Operatorはほかのテンプレートを起動しない。schedule、再実行、停止も行わない。(2026-12-22にADR-020が、SAFE / SEMI-SAFEのテンプレートの起動・再実行・停止をOperatorに許した。UN-SAFEのうちOperatorが扱うのは、今もこのADRとADR-019の2つだけである。このADRのapplyのjobの停止は、確認画面を通して行ってよいと改めた。)(2026-12-27にADR-021が、UN-SAFEのうちSemaphoreの週次版上げと手動ロールバックをOperatorの扱いに足した。)(2026-12-27にADR-022が、wrapper用トークンを作るジョブをUN-SAFEのOperatorの扱いに足した。)
- 人がSemaphoreで直接起動する経路はそのまま残す。

規範は `docs/ai/policies/ubuntu_vm_patch_policy.md` UV-095と `docs/ai/policies/execution_boundary_policy.md` EXEC-060、手順は `docs/ai/context/operations/ubuntu-vm-patch.md`「Manual apply」とquory側のruntimeの`AGENTS.md`に置く。

## Consequences

- inspectのあと、Yoshinobuは結果を読んで承認するだけでよくなる。承認は1台ごとに1回である。
- quoryをapplyしてreboot要になると、jobの終了の約60秒後にOperatorのセッションも切れる。Operatorはquoryを最後にし、再起動後の確認は人が行う。
- 専用トークンが漏れると、project内の任意のテンプレートを起動できる(Semaphoreのroleはテンプレート単位に絞れない)。トークンはyoshiの0600ファイルに置き、Operatorの権限設定のdenyで読めないようにする。漏れた疑いがあれば、このユーザーのトークンだけを失効させる。
- wrapperの範囲を広げる変更(別のテンプレート、複数台の一括起動)は、新しいADRで決める。(2027-01-01にADR-025が、ほかのUN-SAFEは共通のwrapperの許可リストに足すとした。このwrapperの範囲は変わらない。)
