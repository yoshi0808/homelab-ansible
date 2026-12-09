# Test result: sandbox の rollback と dead-man switch(AC1 の残り)

- 日時: 2026-12-09 14:39 JST 前後に採取(ansy から、sandbox へ読み取りのみ)
- 対象: sandbox のみ。適用・rollback・再起動・設定変更はしていない(Coordinator 実施分の結果を検めた)。
- 比較の基準: 適用前の状態は、最初の退避 `original.json` と、適用前に取った verify の report(run_id 72b975bd...、phase=適用前)。

## 結果

| 項目 | 判定 | 根拠(実測) |
|---|---|---|
| IPv6 アドレスが適用前へ戻った | PASS | 現在は lo の `::1` と eth0 の link-local 1つのみ。適用前 report の addresses と同じ構成(同じ link-local アドレスを含む)。docker0 / br-* に IPv6 アドレスなし(適用前も同じ)。 |
| `disable_ipv6` が適用前と一致 | PASS | 現在 all / default / lo / eth0 / docker0 / br-* がすべて 0。適用前 report と original.json の値(全 0)と一致。 |
| netplan が元へ戻った | PASS | `/etc/netplan` は 50-cloud-init.yaml だけ(99-ubuntu-ipv6-disable.yaml なし)。original.json の保存内容(base64 を復号)と現行ファイルが完全一致(sha256 同一、326 bytes)。mode 0600 / uid 0 / gid 0 も original.json の記録と一致。 |
| cloud-init / sysctl の管理対象ファイルが消えた | PASS | `/etc/cloud/cloud.cfg.d/` に 99-ubuntu-ipv6-disable.cfg なし、`/etc/sysctl.d/99-ubuntu-ipv6-disable.conf` なし。original.json 上でも両者は「元は存在しない」(None)。 |
| original.json が残っている | PASS | `backups/original.json` あり。sha256 は 14:19 の最初の適用後に採取した値(58174b69...)と同一で、未変更。ほかに `pre-rollback-e36aacb6...json` がある。 |
| pending が残っていない | PASS | `pending.json` なし。dead-man 発火後の記録は `recovered-bf4d9a39...` と `recovery-bf4d9a39...json`(status=succeeded、attempts=1、limit=5)。 |
| dead-man の timer / service が残っていない | PASS | `systemctl list-timers --all` に ipv6 関連なし、`ubuntu-ipv6*` unit は 0 件、`/run/ubuntu-ipv6-disable` なし。failed unit は 0。 |
| rollback の report | PASS | run_id e36aacb6...、mode=rollback、status=rolled_back、error 空。`restore_comparison` は ok=true、added / disappeared / mismatches は空、netplan_matches=true、required_missing は空。 |
| journal の発火記録が説明と一致 | PASS | 下記の時系列。 |

## journal の時系列(sandbox、unit は `ubuntu-ipv6-*`)

- 14:21:58 rollback 実行の token e36aacb6... の dead-man timer と apply service が起動し、14:21:59 に `{"completed": true}`、14:22:02 に timer が正常に取り消された(rollback は予約の取消まで完了)。
- 14:22:33 再適用の token bf4d9a39... の dead-man timer と apply service が起動し、14:22:34 に `{"completed": true}`。
- 14:22:48(Coordinator の flush 時刻)から 14:32:33 までの間、bf4d9a39... の取り消し記録なし(取り消されなかった)。
- 14:32:34 `ubuntu-ipv6-deadman-bf4d9a39....service` が起動し、`state.py recover` が `{"recovered": true}` を出して正常終了。timer も同時に停止。
- 時間の整合: 予約(14:22:33)から発火(14:32:34)は約 601 秒で、既定 600 秒と一致。flush(14:22:48)から発火までは約 586 秒。Coordinator の「切断から 588 秒で再び届く」とも整合(届いたのは発火の数秒後)。

## 気づいた点

- Coordinator の説明にある「1.rollback、2.再適用、3.flush」の journal 上の対応は、rollback token(e36aacb6...)と再適用 token(bf4d9a39...)で別の token になっており、説明と矛盾しない。journal は 14:20 以降の `ubuntu-ipv6-*` unit のみを見た。強制終了した ansible-playbook のログ自体は見ていない。
- 復旧は attempts=1(初回で成功)で、リトライ経路(15 秒 → 1 分 …)は今回通っていない。再試行ロジックは未確認(別の確認が必要なら別件)。
- 再適用(bf4d9a39...)に対応する report は ansy の `reports/ubuntu_ipv6_disable/sandbox/` に無い(一覧は 14:22:03 の rollback report が最新)。playbook を強制終了したためと推測するが、保存順序は実装側で確認していない。
- 現在の sandbox は適用前の状態に戻っており、再び適用された状態ではない(再適用の中途失敗を含め、Coordinator が戻し切った)。

## 未実施・対象外

- 復旧の複数回リトライ、上限到達、pause / retry、別 boot での retry 要求。今回の依頼範囲外。
- 切断試験を IPv4 設定の誤りで再現する別経路(今回は eth0 のアドレス flush)。
