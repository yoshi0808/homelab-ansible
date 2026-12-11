# Test result: sandbox の途中失敗からの自動復旧と rollback(AC1「途中失敗からの rollback」、R7)

- 採取: 2026-12-11 16:23 JST 前後、ansy から sandbox へ状態を変えない確認のみ(ssh と、ann の sudo による読み取り)。適用・rollback・再起動・verify の実行はしていない。
- 対象: sandbox。Git revision は HEAD の `50b5624`(2 本の report の `git_revision` と一致)。
- 検めた Coordinator 実施分: 適用(わざと失敗、report `e8643cbd...`、rc=2)と、続く `-e rollback=true`(report `41df93b2...`、rc=0)。実行ログは scratchpad の `sandbox_midfail.log` / `sandbox_rollback.log`。
- 比較の基準: `backups/original.json`(2026-12-09 14:19 作成)と、適用前の verify report `72b975bd...`(phase=適用前、2026-12-08)。R3c 証跡は `sandbox-evidence.json`(guest-exec、completed=true、rc=0、2026-12-11 16:14 JST)。
- 推測と実測: 以下の表の根拠は、特記しない限りすべて実測(ファイル・journal・report の読み取り)。

## 1. 適用が確認で失敗し、その回のうちに自動で戻ったか: PASS

| 項目 | 判定 | 根拠(実測) |
|---|---|---|
| 失敗の原因が注入どおり | PASS | ログ上、失敗したのは `Require services, address policy, and actual IPv4 reception`(verify.yml:58)。assertion は `controller_after.http の status が 100 未満のものが 0 件`。report の HTTP は endpoint `9/`、`Connection refused`、status 0。IPv6 アドレス・sysctl・failed unit・ports・services・ipv4_services の各項目は `checks.items` で全て true、不合格は注入した HTTP 1 件だけ。 |
| 変更が実際に入ってから失敗した | PASS | report の after(16:14:38)は、全インターフェースの `disable_ipv6` が 1(lo だけ 0)、lo の `::1` 以外の IPv6 アドレスなし。journal は 16:14:35 に dead-man timer を起動、続けて apply service を起動、16:14:36 に `{"completed": true}`、networkd が eth0 を再設定。state 側にも `completed-e8643cbd...` あり(16:14:36)。 |
| 失敗で rescue が働き、即時復旧を要求した | PASS | ログ上、失敗の後に `Record failed step; leave an armed dead-man switch intact` → `Request immediate independent recovery; timer remains the fallback` → `Record immediate recovery evidence`。PLAY RECAP は `failed=1 rescued=1`、rc=2。journal 16:14:39 に `state.py resume --token e8643cbd...`(ann の sudo)。 |
| 復旧が同じ回のうちに完了した | PASS | journal 16:14:40 に `ubuntu-ipv6-retry-e8643cbd...service` が起動、netplan 再設定、`{"recovered": true}`、service は正常終了。`recovered-e8643cbd...`(16:14:40)と `recovery-e8643cbd...json`(status=succeeded、attempts=1、limit=5)が残っている。armed(16:14:35)から約 5 秒。 |
| dead-man timer が復旧後に止まった | PASS | 同 16:14:40 に `ubuntu-ipv6-deadman-e8643cbd....timer` が Deactivated / Stopped。timer の既定 600 秒には到達していない(timer 経由の復旧ではなく、即時復旧の経路で戻った)。 |
| IPv4 で届き続けた | PASS | report の `automatic_recovery.ssh.rc` = 0(復旧 marker を新しい IPv4 SSH で確認)、journal 16:14:40 / 16:14:42 の `test -f recovered-e8643cbd...` が ann の sudo で実行されている。 |
| report の status | PASS | `mode=apply`、`status=failed`、error に失敗した task 名と理由。`manual_followup` は空、`emergency_recovery` は null。`arm_acknowledged=true`、`arm_unreachable=false`。 |

## 2. rollback が成功し、現状が適用前と一致するか: PASS

rollback の report `41df93b2...`: mode=rollback、status=rolled_back、error 空、rc=0(ログの PLAY RECAP は `failed=0`)。`restore_comparison` は ok=true、added / disappeared / mismatches / required_missing はすべて空、netplan_matches=true。

| 項目 | 判定 | 根拠(実測、2026-12-11 16:23 時点の sandbox) |
|---|---|---|
| IPv6 アドレス | PASS | `ip -6 -br addr` は lo の `::1` と eth0 の link-local 1 つのみ。適用前 report `72b975bd...` の addresses と同じ構成(lo と eth0 の fe80)。docker0 / br-* に IPv6 アドレスなし(適用前も同じ)。 |
| `disable_ipv6` の実効値 | PASS | `/proc/sys/net/ipv6/conf/` の all / default / lo / eth0 / docker0 / br-ba2893f01158 がすべて 0。`original.json` の `sysctls` と、適用前 report の sysctls(同じ 6 項目、すべて 0)と一致。 |
| netplan | PASS | `/etc/netplan` は `50-cloud-init.yaml` 1 枚のみ(99-ubuntu-ipv6-disable.yaml なし)。sha256 `b64a68e9...`(326 bytes)が `original.json` の保存内容(base64 を復号)と完全一致。mode 0600 / uid 0 / gid 0 も記録と一致。`netplan get` のマージ結果も `original.json` の `effective` と同じ構成(アドレス・経路・DNS が元のまま、link-local の指定なし)。`/run/netplan` なし、`/lib/netplan` は PLACEHOLDER のみ。 |
| 管理対象ファイル | PASS | `/etc/sysctl.d/99-ubuntu-ipv6-disable.conf` と `/etc/cloud/cloud.cfg.d/99-ubuntu-ipv6-disable.cfg` は存在しない。`original.json` 上でも両者は null(元は存在しない)。`/etc/sysctl.d` に残るのは元からの `99-cloudimg-ipv6.conf` と README だけ。 |
| `original.json` が変わっていない | PASS | sha256 `58174b69...`。2026-12-09 の最初の適用後に採取した値(`_014`)と同一。mtime も 2026-12-09 14:19:36 のまま。失敗した適用(e8643cbd)は新しい backup を作っていない(`original` が既にあるため)。 |
| rollback が作った退避 | PASS | `pre-rollback-41df93b2...json` を新規作成(16:15:01)。内容は `created_at` を除いて `original.json` と同一(失敗した適用が自動復旧で適用前へ戻っていたため)。過去の `pre-rollback-e36aacb6...json` は残っている。 |
| pending が残っていない | PASS | `pending.json` なし。`/run/ubuntu-ipv6-disable` は空(0 件)。rollback の report の after に pending が出ているのは取消前の観測で、journal 16:15:05 に `state.py cancel --token 41df93b2...` が実行され、`ubuntu-ipv6-deadman-41df93b2....timer` が Deactivated / Stopped。 |
| timer・service が残っていない | PASS | `systemctl list-units --all "ubuntu-ipv6*"` は 0 件、`list-timers --all` に ipv6 関連なし。`systemctl --failed` は空。 |
| rollback の journal | PASS | 16:15:01 に dead-man timer と apply service を起動し、networkd が eth0 を再設定、16:15:02 に apply service が正常終了。16:15:05 に cancel。ログの `Cancel recovery only after all automatic checks and fresh IPv4 SSH` は changed、`Require an acknowledged cancellation` は通過。 |

## 3. AC1「途中失敗からの rollback」を満たすかの判定: 満たす(限定つき)

満たすと判断する。理由:

- 変更が実際に入った後(sysctl 全 1、link-local 消滅)の失敗で、同じ回のうちに自動で適用前の実効値・netplan・管理対象ファイルへ戻り、timer も後始末された(1)。
- 続く rollback も成功し、適用前の状態と、IPv6 アドレス・`disable_ipv6`・netplan・管理対象ファイル・`original.json` が一致した(2)。

ただし、この試験が確かめた範囲は次のとおりで、R7 の「適用の途中で失敗した場合」の全体ではない。

- 注入した失敗は、適用が完了した後の最終確認(verify.yml:58)の失敗である。`state.py apply` の最中(sysctl は書いたが netplan が失敗した、など)に失敗する経路は、実ホストでは通していない。コード上は同じ rescue 経路に載る(transaction.yml:74 の assert、main.yml の rescue)が、実測はしていない。リポジトリのテストにはこの経路(`test_transaction.py` の `test_apply_failure_rescues_and_records_recovery`、`test_engine.py` の `test_recovery_failure_keeps_pending_then_retry_succeeds` など)があることを名前で確認しただけで、実行はしていない。
- 続く rollback は、失敗した適用が自動復旧で既に適用前へ戻った状態から実行されている(rollback report の before は sysctl すべて 0、pending なし)。したがって「自動復旧済みの状態への rollback」の結果であり、「適用された状態からの rollback」は含まない。後者は 2026-12-09 の report `e36aacb6...`(`_014` で検証済み)の経路で、今回の再検証対象ではない。

## 気づいた点(判定には影響しない)

- 失敗した適用の report `e8643cbd...` の `after` は復旧の前に採取されたため、sysctl=1、pending あり、`recovery.status=ready` を示す。復旧が完了したことは report からは読めず、`automatic_recovery`(ssh rc=0)と、sandbox 側の `recovered-e8643cbd...`・`recovery-e8643cbd...json`・journal から確かめた。report だけを証拠にすると、失敗した適用が戻ったかどうかが判断できない。
- 復旧は attempts=1 で成功した。リトライ経路(15 秒 → 1 分 → …)と上限到達はこの試験では通っていない。

## 未確認として残るもの

- `state.py apply` の途中で失敗する経路の実ホスト通過(上記)。
- 「適用された状態からの rollback」の今回のリビジョン(50b5624)での再実行結果。最後の実測は 2026-12-09 のリビジョンの report。
- dead-man timer 自体の発火による復旧(今回は即時復旧が先に働き、timer は発火前に停止)。2026-12-09 の `_014` で発火は確認済みだが、リビジョンは当時のもの。
- 失敗時の再起動を越える動作、複数回リトライ、上限到達、別 boot での retry。
- repo のテスト(`roles/ubuntu_ipv6_disable/tests/`)は実行していない。
