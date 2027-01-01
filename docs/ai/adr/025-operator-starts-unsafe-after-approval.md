# ADR-025: UN-SAFE のテンプレートは、原則すべて Yoshinobu の承認のあとで Operator が起動する

**Status:** Accepted

## Context

Yoshinobu のルールは次のとおりである(2027-01-01、監督者が伝えた引用)。

> 今一度確認させて。UNSAFEはこちらが押さない。ただし承認が必要。SAFE ,SEMISafeは確認も不要でOperatorが起動可能。このルールだと認識している。

`execution_boundary_policy.md` EXEC-060 は、これと逆になっていた。UN-SAFE のうち Operator が起動できるのは ADR-018 / 019 / 021 / 022 / 023 で足したものだけで、残りは「Yoshinobu が Semaphore で押す」としていた。

- UN-SAFE のテンプレートを作るたびに、ADR と専用 wrapper と専用トークンを足すまでは、Yoshinobu の画面操作が残る。EXEC-053(Yoshinobu が担うのは判断と承認)とも合わない。
- 専用 wrapper の中身は、どれも「決まったテンプレートを、決まった値で、ほかのジョブと重ねずに、確認画面を通して起動する」である。違うのは値と条件だけである。

## Options Considered

### 起動の仕組み

| Option | Pros | Cons |
|---|---|---|
| ジョブごとに ADR・wrapper・トークンを足す(今のまま) | 失効が1種類ずつで済む | 足すまで人の画面操作が残る。似た wrapper が増える |
| **許可リストを持つ共通の wrapper 1つ。今の専用 wrapper は残す** | **足すのは許可リストの1行で済む。動いている経路を変えない** | 共通のトークンを失効させると、共通の wrapper で流すものがすべて止まる |
| 専用 wrapper も共通の1つへ移す | 仕組みが1つになる | 動いているものを作り直す。月次 apply の「直近の inspect が成功で35日以内」のような条件まで、共通の側に作ることになる |

### 起動の前提の確認を持つ場所

| Option | Pros | Cons |
|---|---|---|
| すべて playbook へ移す | 人が直接押しても、schedule でも効く | ほかのジョブの状態を見るために、多くの playbook が Semaphore に問い合わせることになる。復旧のジョブが、Semaphore の API の調子に左右される |
| すべて許可リストに書く | 1か所で見える | 対象のホストの状態は wrapper から見えない |
| **分ける。対象の状態は playbook、ほかのジョブとの重なりは許可リスト** | **それぞれが見えるものを確かめる。今の専用 wrapper と同じ分け方である** | 人が画面で直接押すときは、重なりを人が確かめる(今と同じ) |

## Decision

Yoshinobu の決定(2027-01-01)による。任せるものと残すものの分け方も、同じ日に Yoshinobu が決めた。

- **UN-SAFE は、原則としてすべて、Operator の確認画面で Yoshinobu が承認したあと、Operator が起動する。** Yoshinobu が Semaphore の画面で押すのは、トラブル対応と、ADR-022 の起点の1回だけである。
- **共通の wrapper を1つ置く。** 起動できるのは、許可リストに載ったテンプレートと値だけである。足すときに新しい ADR は要らない。承認は、class の決定(EXEC-062)と、operator-runtime を本番へ反映するときの2か所で受ける。
- **今の専用 wrapper(ADR-018 / 019 / 021 / 022 / 023)は残す。** 渡せる値と今の条件は変えない。断る条件を1つだけ足す。共通の許可リストに載ったジョブが待っているか動いている間は、起動しない。値や条件を変える用事ができたとき、共通へ移すかを1つずつ決める。
- **前提の確認は分けて持つ。** 対象の状態は playbook が確かめ、ほかのジョブとの重なりは wrapper が確かめる。共通の wrapper は、UN-SAFE か SANDBOX のジョブが1つでも待っているか動いていれば起動しない。schedule と、人が画面で直接押す起動は、この確かめを通らない。
- **トークンは、共通の wrapper 用に1つとする。** 専用 wrapper のトークンとも、確認画面を通さない wrapper(`semaphore-run` など)のトークンとも分ける。`semaphore-confirm-run` が自分だけのトークンを持っていて、それを広げて共通の wrapper にするなら、そのトークンを使う。そうでなければ、ADR-022 のジョブで発行する。そのための種類 `confirm-run` を足し、ADR-022 の wrapper が受け付ける種類にも加える。
- **SANDBOX は UN-SAFE と同じ扱いとする。** 同じ playbook が、値しだいで本番も対象にできるからである。
- **Operator が扱わないものは3つに絞る。** 週次版上げによらない Semaphore の版上げ、Proxmox のメジャー版上げ、Operator が自分の判断で schedule を書き換えること。1つずつの理由は `docs/ai/reviews/operator_unsafe_run/2027-01-01_001_plan.md` にある。
- **変えないこと**: SAFE / SEMI-SAFE の扱い(ADR-020)、schedule 以外で流すと再起動しうる SEMI-SAFE は確認画面を通すこと(EXEC-064)、メッセージで届いた言葉を承認にしないこと(ADR-024)、ansible を直接実行しないこと、ansy にトークンも wrapper も置かないこと。

規範は `execution_boundary_policy.md` EXEC-060、役割は `docs/ai/roles/operator.md`、wrapper の要件は `docs/ai/reviews/operator_unsafe_run/2027-01-01_002_wrapper_requirements.md` に置く。

## Consequences

- UN-SAFE のテンプレートを作ったあとに要るのは、許可リストの1行と、その反映の承認になる。
- **歯止めの1つだった「新しい ADR」が無くなる。** 代わりに残るのは、class の決定、許可リストの反映の承認、起動のたびの承認の3つである。許可リストの差分は、何が起動できるようになるかを1行ずつ見せる。
- **承認の質は、承認の前に見せる説明で決まる。** 決まった説明は許可リストに持ち、今の版や直近の判定のように変わる値は wrapper が読んで出す。どちらも Operator がその場で作らない。
- **トークンが漏れたときの範囲は変わらない。** Semaphore の role はテンプレート単位に絞れないので、専用でも共通でも、project 内のどのテンプレートも起動できる。
- **失効のしかたは変わる。** 専用なら1種類ずつ止められるが、共通のトークンを失効させると、共通の wrapper で流すものがすべて止まる。作り直すまで、Operator は新しく起動できない。動いているジョブは止まらない。また、Semaphore の記録に残る起動者は共通のユーザーになるので、どの用途で起動したかは wrapper の記録で見分ける。
- トークンの数は、ジョブを足しても増えない。
- quory か家のネットが止まっているときは、Operator は使えない。その間の復旧は、今までどおり自律復旧と人の操作による。
