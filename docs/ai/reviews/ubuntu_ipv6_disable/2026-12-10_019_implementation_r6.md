# Ubuntu IPv6 disable — implementation r6

Implementer、2026-12-10。requirement R6「2026-12-10 追記」に対応。実ホスト（sandboxを含む）への接続・観測・適用は行っていない。検査はローカル、decoy、/tmp内のみ。git add / commit は行っていない。

## 入力と変更範囲

着手時HEADは `6fa24ed00847e4ab894cfb4624cfb1383accbff1`。作業ツリーにはCoordinatorによる `2026-12-08_001_requirement.md` のR6追記だけがあった。requirementと既存案件記録は変更していない。

変更は次のrole内6ファイルと本記録だけ。

| パス（`roles/ubuntu_ipv6_disable/` 起点） | 変更 |
| --- | --- |
| `defaults/main.yml` | ホスト別 `ubuntu_ipv6_disable_outbound_udp` を追加。authyだけにFreeRADIUS proxy送信用の指定を置く。 |
| `filter_plugins/ipv6_guard.py` | 指定の検証・ソケット照合・理由付き証拠を追加。IPv4提供の元の真偽と、サービス判定からの除外を別々に保持する。 |
| `tasks/preflight.yml` | 適用前の判定へ対象ホストの指定を渡し、除外したエントリを失敗件数から外す。rollback時は空の指定を渡して従来の判定証拠・bypassを維持。 |
| `tasks/verify.yml` | 同じ指定をverifyの判定へ渡す。最終assertは変更なし。 |
| `tests/test_outbound.py`（新規） | authy観測、指定外の不合格、他ホストとの比較、decoyによる下流task・JSONまでの検査。 |
| `README.md` | 指定形式、照合条件、report表現、用途判定の限界を説明。 |

## 契約の充足

指定は `process`（完全一致）、`port_range`（両端を含む整数2個、1024〜65535の範囲で下限<上限）、`reason`（空でない文字列）を持つリスト。必須キー不足・余分なキー・型不正・空の理由はfilterエラーになり、通常の失敗report経路へ進む。ホストに指定が無ければ空リストを渡す。

authyの指定は `process: freeradius`、`port_range: [32768, 60999]`(Linux 既定の `ip_local_port_range`。差分レビュー `_020` Minor 1 を受けて Coordinator が上限を 65535 から絞った)。IPv6側がワイルドカード（`::` / `*`）のUNCONN UDPであり、所有者がその単一process/PIDであることを要求する。さらに、同じprocess/PIDが所有するIPv4ワイルドカード（`0.0.0.0`）のUNCONN UDPが同じ範囲内にある場合だけサービス判定から外す。IPv4とIPv6でポート番号が等しいことは要求しない。個別の観測番号やPIDを製品コードへ固定していない。

除外理由は、依頼にある `proxy_requests = yes` と送信用自動割当ソケットという判断に基づく。対象ファイルを新しく読んだり、ssだけから送信用途を推測したりする実装ではない。範囲はこの用途を宣言する設定であり、カーネルの実際の自動割当範囲を観測した値ではない。

| 条件 | 結果・根拠 |
| --- | --- |
| authyのIPv6 UDP/47257と同じPIDのIPv4 UDP/45511 | `checks.items.ipv4_services: true`。エントリ自身の `ipv4_provided: false` と `ipv4_peers: []` は維持する。 |
| 外したソケットの証拠 | `checks.ipv4_services` または `ipv4_preflight` に元のエントリを残し、`excluded: true`、`exclusion_reason`、`exclusion_rule`、`ipv4_sender_peers` を付加。コンソールとJSONは既存の同一report経路を使う。 |
| 指定外のIPv6のみのサービス | 他process、異なるPID、所有者不明・複数所有者、範囲外（1812 / 1813 / 18120等）、TCP等は除外しない。従来のIPv4証拠が無ければ不合格。 |
| IPv4サービスポートの確認 | UDP/1812・1813は従来どおり実際のIPv4証拠を要求。送信用ソケットを除外できても、サービス用IPv4ソケットが欠ければ `ports: false`。 |
| 指定のないansy / monnie / quory / sandbox | HEADのfilter現物を読み込み、同じ観測に対するエントリ一覧とchecks全体が一致することを検査。ホスト名からの特別扱いをfilterへ追加していない。 |
| 他要求・r5・復旧 | サービス・port・HTTP一覧、問い合わせ位置、最終assert、playbook、state/controllerセンサー、transaction/pending_recoveryは変更なし。dead-manの予約・取消、rollback、r5の部分失敗時の証拠保持は既存検査で確認。 |

## 自己検証

新規のdecoy検査は `test_playbook.py` のfixtureを利用する。inventoryは `decoy_one` / `decoy_two`、local接続のみ。実roleのtask・filterを/tmpへコピーし、state/controllerセンサーだけを観測fixtureに差し替える。実ホストの設定、SSH / HTTP / UDP、systemd、netplanを操作しない。authy用指定はdecoyの設定キーへ渡す。

| 検査 | 結果 |
| --- | --- |
| `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -p test_outbound.py -v` | 9件成功（10.920秒）。単体7件とdecoy2件。 |
| `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v` | 全71件成功（147.946秒）。既存62件と追加9件。復旧fixtureの後始末エラーも発生しなかった。 |
| `ansible-playbook playbooks/ubuntu_ipv6_disable.yml --syntax-check -i 'decoy,' -e target_host=decoy` | 成功。静的検査のみ。 |
| `ansible-lint --offline playbooks/ubuntu_ipv6_disable.yml roles/ubuntu_ipv6_disable/tasks/preflight.yml roles/ubuntu_ipv6_disable/tasks/verify.yml` | 成功。8ファイル、0 failures / 0 warnings。依存pathspecのDeprecationWarningは出力される。 |
| `scripts/check-tester-gate.sh` | 成功、64 playbooks。 |
| 動的include先を含むrole内YAMLの構文検査 | `scripts/check-staged-yaml.py` の実 `check_file` 関数へ作業ツリーの7ファイルを渡してすべて成功。git indexは変更しない。 |
| `git diff --check` / staged差分確認 | 成功、staged差分なし。 |

新規検査では、観測番号を独立に変更したケースと範囲の両端でも除外できること、同一PIDのIPv4側証拠が無い場合は除外しないこと、別process等の不合格エントリが正しい除外エントリと共存しても全体を不合格にすることを確認した。

decoyでは、指定ありverifyが `status: verified` となり、JSONに理由・元のIPv4判定・異なる番号のIPv4送信用証拠がlist/bool型で残ることを確認。指定なしでは `ipv4_services: false`、`status: failed`、終了非ゼロになる一方、portsとSSHは成功のまま残る。適用前 `--check` は指定ありで `planned` / `changed=0`、指定なしで非ゼロとなる。rollbackの `--check` は除外を行わない元の証拠を保持したまま、従来のbypassにより `planned` / `changed=0` まで完走する。Jinjaの出力の目視だけで終えず、rejectattr・最終assert・report保存まで通している。

初回検査では、新しい整数検証を `type(port) is int` としたためAnsibleのタグ付き整数を拒否し、decoy2件が失敗した。`isinstance(port, int)` とboolの明示拒否へ修正し、9件を再実行して成功。初回lintの長すぎるassert行もYAMLのfolded形式へ直し、再実行して成功した。

## 未解決・限界

実装上の未解決事項はない。実機確認は今回の境界により未実施。

この指定は明示されたパターンを送信用と扱う仕組みで、同じprocess/PID・高位ポート範囲・ワイルドカードUDPという条件を満たす固定サービスとは区別できない。将来FreeRADIUSでその種の固定サービスを追加する場合は指定範囲を見直す。指定範囲外へ送信用ポートが移った場合は自動で除外を広げず、従来どおり不合格となる。Wi-Fiの実認証と新規認証成功ログの確認は従来の手作業の条件を維持する。
