# ADR-022: Operator の wrapper 用トークンは quory のジョブが作り、そのジョブは Yoshinobu の承認のあとで Operator が起動する

**Status:** Accepted

## Context

ADR-018 / 019 / 020 / 021 の wrapper は、それぞれ専用の Semaphore ユーザー(project role `task_runner`)のトークンでジョブを起動する。ADR-018 / 019 / 020 では、ユーザーの作成とトークンの発行を Yoshinobu が CLI で行った。判断ではない作業が人に残る(EXEC-053)。

- 週次版上げの `provision` は、試験用のユーザーとトークンを quory のジョブの中で作って消している。同じ作り方で、長く使うトークンも作れる。
- 作るトークンは、project 内のどのテンプレートも起動できる(Semaphore の role はテンプレート単位に絞れない)。資格情報の数と在りかを決めるのは人である。

## Options Considered

| Option | Pros | Cons |
|---|---|---|
| 人が CLI で作る(今のまま) | 変更が要らない | トークンを作るたび、作り直すたびに手作業が残る |
| ジョブが作り、Yoshinobu が Semaphore の画面で毎回押す | Operator が資格情報を作る経路が無い | 判断のあとに、画面の操作が毎回残る |
| **ジョブが作り、Yoshinobu の承認のあとで Operator が専用 wrapper で起動する(ADR-018 / 019 / 021 と同じ形)** | **作る・作り直す・失効させるのどれも、確認画面での承認だけで済む** | 最初の1回は、wrapper 自身のトークンがまだ無い |

## Decision

Yoshinobu の決定(2026-12-27)により、Operator の wrapper 用トークンは quory のテンプレート `UN-SAFE: Semaphore operator token` が作る。このテンプレートは、Yoshinobu の承認のあとで Operator が起動する。

- **分類は UN-SAFE である**(Yoshinobu 決定)。Operator は承認なしには起動しない。
- **起動は quory 上の専用 wrapper(operator-runtime)だけが行う。** 受け付ける値は次だけである。
  - `token_kind`: role の表にある種類(今は `semaphore-upgrade` と `operator-token`)、または空(`ensure` のときだけ。表の全行)。(2026-12-28 に ADR-023 が `monitoring-update` を足し、種類は3つになった。)(2027-01-01 に ADR-025 により `confirm-run` を足し、種類は4つになった。)
  - `action`: `ensure` または `revoke`。`revoke` は `token_kind` の指定が要る
  - 同じテンプレートのジョブが動いている間は起動しない
- **確認画面には、作る・作り直す・失効させる種類と、その結果を出す。** `operator-token` を `revoke` すると、この wrapper はそれ以降起動できなくなることも出す。
- **job は止めない。** 短いジョブで、途中で落ちても流し直せば元の形に戻る。
- **wrapper は `operator-token` のトークンで起動する。** ほかの wrapper のトークンを流用しない。
- **最初の1回は、Yoshinobu が quory の Semaphore でこのテンプレートを押す**(`token_kind` は空、`action=ensure`)。この1回で `operator-token` と `semaphore-upgrade` のトークンができる。2回目からは Operator が wrapper で起動する。
  - このボタンは、EXEC-053(Yoshinobu の手作業はトラブル対応に限る)の例外である。wrapper が自分を起動するトークンを持つまでの起点なので、ほかの手段では置き換えられない。
  - `operator-token` が使えなくなったとき(`revoke` した、置き場のファイルが消えた、トークンが外から失効した)も、同じボタンが要る。同じ例外として扱う。
  - `semaphore-upgrade` が使えなくなったときは、Operator が wrapper で `ensure` を起動して戻す。ボタンは要らない。
- **ジョブが作ったトークンは、Operator のユーザーの `~/.semaphore/` に0600で置く。** Operator は読めず、読むのは wrapper だけである。トークンの値はジョブのログに出さない。
- **ADR-018 / 019 / 020 のトークンは、この ADR では移さない。** 移すときは、その commit / push の承認で決める。
- **種類を足すときは、3か所をそろえる。** role の表(`roles/semaphore_operator_token/defaults/main.yml`)、catalog の `token_kind` の値(`roles/semaphore_templates/defaults/main.yml`)、quory の wrapper の一覧である。

規範は `docs/ai/policies/execution_boundary_policy.md` EXEC-060、役割は `docs/ai/roles/operator.md`、手順は quory 側の runtime の `AGENTS.md` と `CONNECTIONS.md` に置く。

## Consequences

- wrapper 用トークンの作成・作り直し・失効は、Yoshinobu が確認画面で承認するだけでよくなる。残る手作業は、最初の1回のボタンと、`operator-token` が使えなくなったときの同じボタンだけである。
- `operator-token` のトークンが漏れると、project 内の任意のテンプレートを起動できる。これはほかの wrapper のトークンと同じである。漏れた疑いがあれば、そのユーザーを `revoke` する。
- wrapper の範囲を広げる変更(表に無い種類、admin のトークン、sudo の付与)は、新しい ADR で決める。(2027-01-01 に ADR-025 が、ほかの UN-SAFE は共通の wrapper の許可リストに足すとした。この wrapper には、種類 `confirm-run` を1つ足す。)
