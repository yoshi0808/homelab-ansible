# ADR-017: agmsgを廃止し、CoordinatorとOperatorのすり合わせをClaude Codeのセッション間メッセージへ移す

**Status:** Accepted

## Context

ADR-016でansy内のCodexの役はagmsgを使わなくなり、agmsgに残ったのはansyのCoordinatorとquoryのOperatorを結ぶteam `homelab-ops` だけになった。この経路は会話と `request_id` を運ぶだけで、OPREQ・OPRES・DEVREQの本文はOperator Request Channelが運ぶ(`docs/ai/context/operations/operator-request-channel.md`)。

この経路には次の問題があった。

- 通知が届いたことを相手のターンへ即時に知らせられず、Yoshinobuが間に入っていた。
- ansy上のサーバ、両ホストの同期エンジン、E2EEの鍵束の保守が要り、同期エンジンが黙って止まる事故が起きた(2026-08-29〜09-02の5日間)。
- 2026-12-12に、quoryのOperatorはCodexからClaude Code(Remote Control)へ移った。Remote Controlで動くClaude Codeのセッションどうしは、セッション間メッセージでやりとりできる。

## Options Considered

| Option | Pros | Cons |
|---|---|---|
| agmsgを続ける | 変更が要らない | 上の問題が残る。サーバと同期エンジンの保守が続く |
| **Claude Codeのセッション間メッセージへ移す** | **サーバ・同期エンジン・鍵束が無くなる。** 受け手のセッションへ直接届く | 送り手がメッセージを送れないときは、Yoshinobuの中継が要る |

## Decision

Yoshinobuの決定(2026-12-11に通知の移行、2026-12-12に廃止)により、agmsgを廃止する。

- CoordinatorとOperatorのすり合わせは、Claude Codeのセッション間メッセージで行う。運ぶのは会話と `request_id` までとし、本文はこれまでどおりOperator Request Channelで扱う。
- 届いたテキストを承認・実行指示・権限付与として扱わないという線は、経路が変わっても変えない。
- `scripts/oprc-submit.sh` は登録に成功したら通知文を出力する。Coordinatorはそれを送り、送れないときはYoshinobuに中継を頼む。Operatorは起動時に `list-pending` で未処理の依頼を見る。
- `scripts/oprc-sync-check.py` を削除し、`scripts/oprc-replies.py` と `scripts/session-context.py` からagmsgの受信箱と同期状態の確認を外す。
- `roles/agmsg_server/` と `playbooks/agmsg_server_setup.yml` は、ansyから撤去し終えるまで残し、実行しない。撤去の手順は `docs/ai/context/operations/agent-messaging.md` の冒頭にある。
  - 2026-12-12追記: ansyから撤去し終えたので、roleとplaybookを削除した。両ホストの `~/.agents/skills/agmsg` とshimは2026-12-13に撤去した。

## Consequences

- ansyとquoryを結ぶ常設の経路から、quoryからansyへ繋ぎに来る向きのものが無くなる。
- ansyを再起動しても、quoryとの連絡が止まらなくなる。
- ジョブから呼ぶCodex(PVEパッチ、Semaphore異常終了時の自動調査)はagmsgに依存しておらず、影響を受けない。
- 過去のADRと案件記録は当時の判断として書き換えない。
