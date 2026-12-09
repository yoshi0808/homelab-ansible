# Test result: sandbox 再起動後の確認だけのモード(AC1 の一部)

- 日時: 2026-12-09 14:21 JST 前後(実行は ansy から)
- 対象: sandbox のみ。Git revision a4fdb8d(作業ツリーは未commit差分あり)
- 範囲: AC1 のうち「適用 → 再起動 → R5b で共通項目が通る」。適用・rollback・切断試験・再起動は対象外(Coordinator 担当、R10)
- tester-gate: check-mode-native。本実行は verify(設定を変えないモード)

## 前提の現物確認(Coordinator の指示との照合)

- sandbox の起動時刻は 2026-12-09 14:20:06(`uptime -s`)。指示の 14:20:05 と一致。
- 適用の痕跡が残っている: 管理対象3ファイル(netplan / sysctl / cloud-init)が存在、`backups/original.json` と `completed-c06f0251...` あり。completed の run_id は適用 report と同一。
- 差異は無かった。

## 実行したもの

1. 実行前の状態採取(読み取りのみ。inventory が定める sandbox 用の identity と鍵で ssh): 管理対象3ファイルと `/var/lib/ubuntu-ipv6-disable/` 配下全ファイルの sha256、ディレクトリの mtime、transient timer / unit の有無、`/run/ubuntu-ipv6-disable`、`pending.json` の有無。
2. `ansible-playbook playbooks/ubuntu_ipv6_disable.yml -e target_host=sandbox -e ubuntu_ipv6_disable_mode=verify -e ubuntu_ipv6_disable_phase=再起動後`(rc=0。recap は sandbox ok=20 changed=1 failed=0。changed=1 は制御ノードへの report 書込み)。
3. 実行後に同じ状態採取を行い、実行前と diff。

report: ansy の `reports/ubuntu_ipv6_disable/sandbox/11b409640b8b40088cc62e3b4a65dca5.json`(status=verified、phase=再起動後、mode=verify、check_mode=false、error 空)。

## 結果

| 項目 | 判定 | 根拠(実測) |
|---|---|---|
| ループバック以外の IPv6 アドレスが無い | PASS | `checks.items.ipv6_addresses=true`、`unexpected_ipv6=[]`。`ip -6 addr` の対象は lo の `::1` のみ。 |
| `disable_ipv6` が all / default / 各 interface で期待どおり | PASS | `checks.items.sysctls=true`。実効値は all=1、default=1、eth0=1、docker0=1、br-*(1本)=1、lo=0。 |
| failed unit が無い | PASS | `checks.items.failed_units=true`、`systemctl --failed` の出力は空。 |
| 新しい IPv4 の SSH が通る | PASS | `controller_ipv4.ssh.rc=0`。ホスト鍵検証あり・多重化なしの新規接続(playbook 実装どおり)。HTTP の対象は無く `http=[]`。 |
| services / ports / ipv4_services | PASS | いずれも true。22/tcp は IPv6 ワイルドカードと IPv4 ワイルドカードの両方で待受(`[::]` は v6only=1)、IPv4 側の待受あり。 |
| status / 全体 | PASS | `checks.ok=true`、`status=verified`、assert 通過。 |
| 本番固有のサービス(qnetd、monnie の Monitoring healthcheck、authy の freeradius 等) | 対象外 | sandbox に無い。`qnetd.required=false`、`monitoring_healthcheck={}`。AC1 の記載どおり、sandbox で確かめない項目は未確認。 |
| 確認だけのモードが設定を変えない | PASS | 実行前後の採取が diff で完全一致: 管理対象3ファイルと `/var/lib/ubuntu-ipv6-disable/` 全ファイル(original.json、completed、lock、state.py)の sha256、ディレクトリ mtime。 |
| dead-man switch の timer が残っていない / pending が無い | PASS | `systemctl list-timers --all` に ipv6 関連なし、`ubuntu-ipv6*` unit は 0 件、`/run/ubuntu-ipv6-disable` なし、`pending.json` なし。report でも `pending=null`、`retry_required_after_boot=false`、`emergency_recovery=null`、`recovery=null`。 |

## 気づいた点

- `reports/` の JSON は制御ノード側に新規1件(11b4...)増えた。これは verify の仕様(README どおり)で、sandbox は変化していない。
- verify の `monitoring_healthcheck` は sandbox では空。monnie 向けの確認は本番側で別途要る。
- 再起動を越えて設定が残ることの直接の根拠: 再起動後(起動時刻 14:20:06)の実効値が、適用時の管理対象ファイルの内容どおり(IPv6 無し、disable=1)であること。ただし「再起動前の実効値」との比較自体は今回していない(適用 report は読んでいない)。
- Docker の bridge(docker0、br-*)に IPv6 アドレスが付いていないことは確認できたが、「network / container 作り直し後も戻らない」(AC2、ansy 向け)は今回の範囲外で未確認。

## 未実施

- rollback、切断試験(dead-man switch の自動復旧)、途中失敗からの rollback、戻した後の実効値確認(AC1 の残り)。いずれも Coordinator 担当の工程で、今回は検めていない。

## 残存リスク

- sandbox は本番と違い、IPv6 を待ち受けるサービスが ssh と chrony だけ。本番固有サービスの再起動後の挙動は、各本番ホストの verify でしか確かめられない。
