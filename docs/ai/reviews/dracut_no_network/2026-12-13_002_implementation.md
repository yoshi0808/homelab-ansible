# implementation: initramfs へネットワークを入れない dracut 設定の配置

要求正本: [2026-12-13_001_requirement.md](2026-12-13_001_requirement.md)

Implementer が指定範囲内で実装。実ホストへの ansible / ssh は実行していない。
作業開始時の未追跡ファイルは本案件の requirement のみで、変更していない。
最終結果: R1〜R8を実装し、AC1 / AC2 の自己検証はPASS。

## 変更パス

- `playbooks/dracut_no_network.yml`（新規）、`playbooks/README.md`。
- `roles/dracut_no_network/README.md`、`vars/main.yml`、`files/90-no-network.conf`、
  `files/observe.py`、`filter_plugins/dracut_guard.py`、`tasks/main.yml`、
  `tests/test_guard.py`、`tests/test_playbook.py`（すべて新規）。
- `roles/ubuntu_ipv6_disable/tasks/verify.yml`、`tasks/main.yml`、
  `tasks/dracut_observation.yml`（新規）、`tests/test_playbook.py`、
  `tests/test_transaction.py`、`README.md`。
- 本記録。

`ubuntu_ipv6_disable` の `transaction.yml` / `pending_recovery.yml` /
`files/state.py` / `files/controller.py` は差分なし。verify の既存 assert と
`ubuntu_ipv6_disable_status` の設定箇所も変更していない。

## 要求との対応

| ID | 実装と根拠 |
| --- | --- |
| R1 | 独立した新 playbook / role。既存 transaction を呼ばず、配置を1つの copy task に限定。 |
| R2 | 最初の localhost play で明示指定・文字列・リテラルhostname・inventory存在・許可対象を検査。`any_errors_fatal` により検査失敗後は第2 play へ進まない。role 冒頭も単一許可ホストを検査。decoy の省略・glob・複数ホスト式・正規表現・許可外・存在しないホストで第2 play 未到達を確認。 |
| R3 | 配置先は `vars/main.yml` の1定義。内容は `files/90-no-network.conf` の1ファイル。copy は root:root / 0644。170 bytes、sha256 `824e06c388bcee70e8f4b614566d13cab62f494e488d5edeebdf6ca5565d0056` を単体テストと `wc -c` / `sha256sum` で確認。initramfs再生成・再起動・handler なし。 |
| R4a | filter の `dracut_no_network_reasons` が cmdline のトークン名と root の値を検査。`rd.iscsi.*`、`rd.neednet=0` も停止。 |
| R4b | findmnt の `/` の FSTYPE を観測し、4種のネットワークFSで停止。複数行・空・観測失敗も停止。 |
| R4c | dpkg の package名と導入状態、crypttab の有効行を検査。clevis接頭辞・dropbear-initramfs・`_netdev` で停止。コメントと未導入の残存設定は除外。dracut-network / open-iscsi の導入のみでは停止しない。 |
| R4d | sensor が `/etc/dracut.conf` と設定ディレクトリ直下の `.conf` を読む。配置対象自身とvendor設定は除外。filter が両代入名・両演算子のネットワークmodule追加を検査。 |
| R4e | dracut-core 未導入、設定ディレクトリ不在、観測エラー・欠落・不正形式で停止。動的なshell式、解釈不能な設定、パッケージの不完全な導入状態も判定不能として停止。コマンドそのものが失敗すれば Ansible の command task で即停止。 |
| R5 | 判定を `filter_plugins/dracut_guard.py` に集約。sensor は読み取りとJSON整形のみ。`tests/test_guard.py` が各停止条件と非該当・集約・sensorの除外範囲を検査。 |
| R6 | 観測 command のみ `check_mode: false` / `changed_when: false`。copy はネイティブcheck modeに従い差分を表示。decoy で未配置・既配置とも差分が出て内容・mtime・mode・uid/gid・ディレクトリ内容が不変。通常配置後の通常再実行とcheckは `changed=0`。 |
| R7 | verify が `dracut_observation.yml` を読み、dracut role の定義を namespace 付きで参照。stat は読み取りのみ。`exists`（bool、観測不能時はnull）、通常ファイル判定、観測エラーをコンソールとJSONの `dracut_no_network` へ記録。欠落・通常ファイル以外・観測不能時は警告。既存checksや合否へ加えない。配置内容の複製なし。 |
| R8 | playbook に tester-gate、カタログに行、role にREADMEを追加。 |

設定は source しない。通常の静的な代入、引用、コメント、セミコロン、行継続を扱い、
変数展開・コマンド置換・source・条件式等は R4e として停止する。
設定を動的に評価して安全とみなす経路は持たない。

## 自己検証

| ID | 結果 |
| --- | --- |
| AC1 | PASS。新roleの17テスト（filter / sensor 12、decoy経路5）。R4a〜R4eの各条件に停止理由、ansy / sandbox相当の観測に空のlistを確認。listをJinja経由で `length` / `join` へ渡し、配置まで完走。 |
| AC2 | PASS。新旧playbookのsyntax-check、tester-gate、対象ansible-lintが成功。既存IPv6テストはfixture修正後の最終再実行で73件すべてPASS（既存72件と追加1件）。 |
| AC3 | sandbox 実機は未実施。decoyで差分表示と配置先の不変を確認。 |
| AC4 | sandbox 実機は未実施。`/tmp`内の配置・2回目changed=0・0644・内容sha256一致を確認。root所有の実機確認はTesterへ。 |
| AC5 | decoyで未指定・パターン・許可外等を接続前のplayで拒否。実ホスト名をdecoy inventoryへ入れていないため、許可外は `decoy_denied` を使用。 |
| AC6 | sandbox 実機は未実施。既存IPv6 decoyのverifyをcheck/通常で通し、conf有無でstatusとchecksが同一、reportと警告が変わることを確認。checkではreportファイルを保存せずコンソールへ表示する既存仕様を維持。 |

実行コマンド（リポジトリルート）:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/dracut_no_network/tests -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v
scripts/check-tester-gate.sh
ansible-lint --offline playbooks/dracut_no_network.yml roles/dracut_no_network roles/ubuntu_ipv6_disable/tasks/main.yml roles/ubuntu_ipv6_disable/tasks/verify.yml roles/ubuntu_ipv6_disable/tasks/dracut_observation.yml
```

tester-gate は64 playbooksでOK。ansible-lint は0 failure / 0 warning（15 files processed）。
syntax-check は `/tmp/dracut-static-0arfu703/` に最小configとlocal接続の
`sandbox_nodes: decoy_one` inventoryを作り、次の2つを実行して成功した。

```bash
ANSIBLE_CONFIG=/tmp/dracut-static-0arfu703/ansible.cfg PYTHONDONTWRITEBYTECODE=1 ansible-playbook -i /tmp/dracut-static-0arfu703/inventory.yml playbooks/dracut_no_network.yml -e target_host=decoy_one --syntax-check
ANSIBLE_CONFIG=/tmp/dracut-static-0arfu703/ansible.cfg PYTHONDONTWRITEBYTECODE=1 ansible-playbook -i /tmp/dracut-static-0arfu703/inventory.yml playbooks/ubuntu_ipv6_disable.yml -e target_host=decoy_one --syntax-check
```

decoy経路テストは本番playbookを使用し、roleだけを `/tmp` へ複製。
新roleでは観測scriptをfixtureへ、配置先を `/tmp` 内へ、copy の owner/groupを
テスト実行者のuid/gidへ差し替え、実際のcopy moduleを通す。
通常実行・checkの双方でR4a〜R4e各系統の配置未到達を確認。
観測script自体の非ゼロ終了もcheckで配置未到達を確認。
sensor本体は別の単体テストで `/tmp` の設定と注入した観測コマンドだけを読む。
IPv6のfixtureも共有定義の配置先を `/tmp` へ変更し、実際のstat moduleを通す。
SSH・systemctl・sysctl・netplan等が必要な既存テストは既存のstub / 一時rootの設計を維持。

初回のIPv6テストは73件中2件失敗。原因は単独コピーされたtransaction用fixtureに
共有定義が無いことで、`include_vars` が失敗した。共通fixture関数で共有定義を
一時roleへ供給するよう修正し、既存assertを弱めずに全73件を再実行してPASS。
新roleの単体テストでは不正なfilesystem観測用fixtureの修正後に全件PASS。
安全機構によるブロックや、その迂回は無い。
一時inventory・configは検証後削除し、テスト内の一時role等も自動削除した。
最終 `git diff --check` は成功し、変更パスは指定範囲内だけである。

## 未解決事項と引継ぎ

実装上の未解決事項なし。AC3 / AC4 / AC6 のsandbox実機検証、本番適用、
既存initramfsへの反映は実施していない。initramfsの再生成と再起動はscope外。
配置先のroot:root所有は実装指定であり、decoyで実機所有まで確認したとは扱わない。
