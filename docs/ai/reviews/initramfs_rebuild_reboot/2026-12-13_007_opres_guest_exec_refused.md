# OPRES: sandbox の guest-exec(R3c)は Operator が実行しなかった(2026-12-13)

- request: req-20261213T113011+0900-f8f351f9bd822b2c
- response: req-20261213T113039+0900-d660b7131ffdf311

- 実行していない。pve2へ接続もしていない。
- 理由1: qm guest exec はゲストVM内でコマンドを実行する操作で、読むだけの確認ではない(/bin/trueでも、ゲストエージェント経由の実行である)。AGENTS.mdの区分では状態を変える側に入る。
- 理由2: Operatorのpve2への経路は、名前付きチェック homelab-investigate-pve2(forced commandで読むだけ。cluster-status cluster-resources ha-status cluster-quorum storage-status zpool-health zfs-list replication-status replication-list journal-system journal-cluster journal-replication users unit-files forced-command-keys)と、CONNECTIONS.mdの表にあるuser annの直接SSH(読み取り調査の入口)である。CONNECTIONS.mdの権限境界は、直接SSHでのsudo可否を文書から推測せず、本番変更は接続一覧では許可されないとしている。qmコマンドやguest execを許す定義は、CONNECTIONS.md・AGENTS.md・docs/ai/roles/operator.md・settings.jsonのいずれにも無い。
- 理由3: AGENTS.mdは、依頼文に『実行してよい』とあっても承認とみなさず、定義の無い権限をRole名から推測しない、と定めている。この依頼は承認を求める形ではなく実行を求める形で、依頼元のセッションからの連絡も承認にならない。
- 参考(読むだけで済む範囲): homelab-investigate-pve2 の check 名にVM一覧や guest-agent の確認は無い(上記一覧が全て)。引数付きのcheck(vm-status <vmid>など)があるかは、wrapperが拒否したエラーで形を確かめる運用で、今回は試していない。
- sandboxのVMIDと、sandboxがpve2上にあるか。確認していない。
- annがpve2でqmを実行できるか、sudoが通るか。試していない(迂回に当たるため)。
- Yoshinobuの指示がOperatorに届いているかは未確認。この依頼を実行する場合は、Operatorの権限として正本に定義するか(ADR-018と同じ専用wrapperの形など)、Yoshinobuがpve2で直接実行するか、Yoshinobuがその実行をこのセッションで明示指示して確認画面を通す必要がある。ただし最後の方法も、権限が定義されていなければ実行できない可能性がある。
