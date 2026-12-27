# Operatorへ渡すwrapperの要件: トークンを作るジョブ(2026-12-27)

ADR-022。wrapperはquoryのoperator-runtimeの側にあり、ansyでは作らない。この記録は、quoryのOperatorへ渡す要件である。名前は案で、変えてよい。

## 1. 起動できるもの

- wrapper `bin/semaphore-operator-token` は、テンプレート `UN-SAFE: Semaphore operator token` だけを起動する。
- テンプレートは名前で探し、IDは固定しない。同じ名前のテンプレートが1つでないときは起動しない。

## 2. 受け付ける値

- `action`: `ensure` または `revoke`。ほかの値は受け付けない。
- `token_kind`: `semaphore-upgrade`、`operator-token`、または空。
  - 空を受け付けるのは `ensure` のときだけである。空なら表の全行を扱う。
  - `revoke` には種類の指定が要る。
- 種類の一覧は、roleの表(`roles/semaphore_operator_token/defaults/main.yml`)とcatalogの `token_kind` の値と同じにする。種類が足されたら、wrapperの一覧もあわせて足す。表に無い値は受け付けない。
- survey以外の引数(`--limit`、環境変数、extra vars)は渡さない。

## 3. 起動しない条件

- 同じテンプレートのジョブが動いている
- トークンファイルが無い、または読めない。`~/.semaphore/semaphore-operator-token-token` は、最初の1回をYoshinobuがSemaphoreで押すまでは無い
- 確認画面で承認されなかった

## 4. 確認画面に出すもの

- 種類と、することの組み合わせ。それぞれで何が起きるかを出す。
  - `ensure`: トークンが効いていれば何も変えない。効かなければ作り直し、古いトークンを消す。
  - `revoke`: 専用ユーザーを消す。そのユーザーのトークンは、すぐに効かなくなる。
- 失効させる種類を使っているwrapperは、作り直すまで起動できなくなる。
  - `semaphore-upgrade` なら、ADR-021のwrapper
  - `operator-token` なら、このwrapper自身。戻すには、YoshinobuがSemaphoreでテンプレートを1回押す
- `semaphore-upgrade` が使えなくなったとき(失効、ファイルの消失)は、このwrapperで `ensure` を起動すれば戻る。

## 5. 起動したあと

- 起動したjobのIDを、監査用のjsonlに書く。トークンの値は書かない。
- jobは止めない(ADR-022)。結果は `homelab-semaphore-query` で確かめる。
- jobの出力にはトークンの値が出ない。出たら、その種類を `revoke` してから `ensure` を流す。

## 6. トークン

- このwrapperは `operator-token` のトークン(`~/.semaphore/semaphore-operator-token-token`)だけを使う。ほかのwrapperのトークンは使わない。
- Operatorはこのファイルを読めない(`~/.semaphore/**` はReadのdeny)。
