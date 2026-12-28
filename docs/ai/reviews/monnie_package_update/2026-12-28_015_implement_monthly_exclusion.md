# 実装: monnieの月次full-upgradeから週次4製品の版変更を外す

2026-12-28 (JST)、Implementer。基準commitは `1312f56`。
入力は `2026-12-28_013_plan_monthly_exclusion.md` 全文。実装方式は改訂1〜3を合わせ、当初の一時hold方式は採用していない。

## 方式と実装の要点

- monnieだけで、defaultsの `ubuntu_vm_full_upgrade_weekly_packages` にある完全一致の4 packageを扱う。入っている版への実行ごとのpinをpriority 999で作る。`grafana-foo` 等の関連package、重要コンポーネントの正規表現、他ホストのapt引数は変えない。`apt-mark` は既存の `showhold` だけで、hold/unholdしない。
- 共通の `files/ubuntu-full-upgrade-pin.py` がapt設定とdpkgの観測結果をJSONで返し、利用可能な場合だけ一時preferencesを書く。epoch、Debian revision、`+git` を含む版は加工しない。未インストールの製品は書かず、query失敗、installedなのに版が空、不完全なpackage状態では進まない。
- `/etc/apt/preferences` が存在する場合と、`apt-config dump` の `Dir::Etc` / `Dir::Etc::Preferences` が既定でない場合は止める。設定のキーは大文字小文字を区別しない。`Dir::Etc` は既定の `etc/apt` または同じ絶対パス `/etc/apt`、Preferencesは `preferences` を受ける。`preferences.d` の設定は差し替えない。
- inspectのcollectorは `apt-get update` を1回、`apt-get check`、pinなし／ありのsimulationを各1回実行する。pin作成失敗時にはpinありのsimulationを実行せず、失敗rcと理由を返す。`mktemp -d` のディレクトリはEXIT trapで消す。作成失敗時に作業ディレクトリへpreferencesを書かない。
- collectorの `pin` は設定・現在版・一時パス・エラー、`unpinned.rc` / `unpinned.inst_detail` はpinなしのrcとInst全件を保持する。`simulation.inst/remv/*_detail/phased_detail` はpinありの結果を保持する。4製品の抽出とStatus判定は `classify.yml` で行い、抽出後の行は `simulation.weekly_handled` と報告JSONの `weekly_handled` に置く。
- pinありの4製品のRemv、版が違うInst、版を読めないInstは `BLOCKED`。reasonに対象・版と調査の案内を出す。同じ版のInstは残して従来の件数・重要コンポーネント判定を通す。同版のunpollerだけなら従来どおり `REVIEW_REQUIRED`。pinなし／ありのsimulationのどちらかの失敗も `BLOCKED`。
- inspect通知と適用後の通知に、週次扱いの候補をold→new付きで別記する。通常の候補・適用件数はpinありの結果だけを使う。通知用の週次行は `weekly_notice.yml` で一度確定し、候補なしの場合は空文字列として下流まで通す。
- applyは既存の共有lock取得後、muteを入れた状態で `prepare_pin.yml` を呼ぶ。0700の別の一時ディレクトリに、lock内で読み直した現在版のpinを作り直し、updateせずsimulationする。Remvまたは版違いのInstがあれば実適用を実行せず、`#patches` / `status: error` へ通知して停止する。muteは消さない。同版のInstは許可する。
- 実適用には、その検査で使ったpreferencesを `apt-get` より後の `-o Dir::Etc::Preferences=...` で渡す。task名 `Run apt full-upgrade`、setsid/timeout、kill-after、conffile/needrestartの設定は維持する。一時ディレクトリは `apply_result` の有無に依らずalwaysでlock解放より先に削除する。rc=124/137でもpinは消し、従来どおり共有lockだけ残す。

## 変更ファイル

- `playbooks/ubuntu_vm_full_upgrade.yml`: headerコメント2行のみ。
- `roles/ubuntu_vm_full_upgrade/defaults/main.yml`: 完全一致package一覧、fixtureで差し替え可能なpath、影響表示のlabel。
- `roles/ubuntu_vm_full_upgrade/files/ubuntu-full-upgrade-pin.py` (新規): 共通pin生成。
- `roles/ubuntu_vm_full_upgrade/files/ubuntu-full-upgrade-simulate.sh`: 2種類のsimulationと観測JSON、一時ファイルの管理。
- `roles/ubuntu_vm_full_upgrade/tasks/main.yml`: helper配備、collector引数、通知整形と報告JSONの接続。
- `roles/ubuntu_vm_full_upgrade/tasks/classify.yml`: 週次候補の抽出、pin関連のBLOCKED判定。
- `roles/ubuntu_vm_full_upgrade/tasks/prepare_pin.yml` (新規): lock内の再生成・simulation確認。
- `roles/ubuntu_vm_full_upgrade/tasks/weekly_notice.yml` (新規): 週次扱いの通知行。
- `roles/ubuntu_vm_full_upgrade/tasks/apply.yml`: lock内の事前確認とpin付き適用、後始末。
- `roles/ubuntu_vm_full_upgrade/tasks/reboot_local.yml`: 適用後の通知に週次扱いの行を追加。
- `roles/ubuntu_vm_full_upgrade/tests/exclusion_fixture.py` (新規): apt/dpkg観測と実適用のスタブ。
- `roles/ubuntu_vm_full_upgrade/tests/run-exclusion-tests.py` (新規): 実collector、分類、報告JSON、実通知task、apply事前確認の試験入口。
- `roles/ubuntu_vm_full_upgrade/tests/test_monnie_package_lock.py`: 実applyのpin付き経路と失敗時の後始末を追加。
- `roles/ubuntu_vm_full_upgrade/tests/test_status_order.yml`: 新しい分類入力を明示。
- `scripts/tests/apply_timeout/run-tests.sh`: argvのliteral部分を辿る抽出処理。
- 本記録 (新規)。

## 自己検証

実行先はansyのlocal fixtureだけ。Ansible inventoryはlocal接続か、既存の到達不能試験で使うloopback閉ポート。月次fixtureはrecovery mute・reboot・Slack includeを `/tmp` のスタブへ置換し、実際のapt/dpkg/apt-configはPATHのスタブへ置換した。実ホスト接続、実apt操作、Slack送信、commit/pushは行っていない。

| 検査 | 結果 |
|---|---|
| `python3 roles/ubuntu_vm_full_upgrade/tests/run-exclusion-tests.py` | 22/22 PASS |
| `python3 roles/ubuntu_vm_full_upgrade/tests/test_monnie_package_lock.py` | 10経路 PASS (unittest 1件) |
| `ansible-playbook -i localhost, -c local roles/ubuntu_vm_full_upgrade/tests/test_status_order.yml` | Status/reason 8 fixtures PASS、failed=0 |
| `bash scripts/tests/apply_timeout/run-tests.sh` | pass=5 fail=0、期待値・時間上限・子孫processの検査は維持 |
| `python3 roles/semaphore_templates/tests/task_flow/run_task_flow_tests.py` | 11 scenarios PASS |
| `python3 roles/semaphore_templates/tests/task_flow/test_codex_model_catalog.py` | 1 test PASS |
| `python3 roles/semaphore_templates/tests/task_flow/test_initramfs_catalog.py` | 1 test PASS |
| `python3 roles/semaphore_templates/tests/task_flow/test_catalog_safety.py` | PASS |
| `python3 roles/monnie_package_update/tests/run-tests.py` | 79/79 PASS |
| `python3 roles/monnie_package_update/tests/test_weekly.py` | 28/28 PASS |
| `python3 scripts/tests/semaphore_schedules/run-tests.py` (追加の回帰確認) | 143 tests PASS |
| `ansible-playbook -i localhost, -c local --syntax-check playbooks/ubuntu_vm_full_upgrade.yml` | PASS。対象groupがfixture inventoryに無い旨のwarningのみ、接続なし |
| `bash -n` (変更したcollectorとapply_timeout) / Python構文確認 | PASS |
| 新規 `prepare_pin.yml` / `weekly_notice.yml` の `ansible-lint` | 0 failures / 0 warnings |
| 変更したAnsible YAML全件の `ansible-lint` (対象は下記) | 既存指摘による失敗: 66 failures / 2 warnings。HEADの比較は68 failures / 2 warnings。追加指摘なし |
| `scripts/check-tester-gate.sh` | 69 playbooks PASS |
| `python3 scripts/check-doc-consistency.py` | check1〜4すべてPASS (138 / 4 / 186 / 6 compared) |
| `git diff --check` | PASS |

lint対象: `defaults/main.yml`、`tasks/{main,classify,apply,prepare_pin,weekly_notice,reboot_local}.yml` (以上ubuntu_vm_full_upgrade)、同roleの `tests/test_status_order.yml`、`playbooks/ubuntu_vm_full_upgrade.yml`。lintが辿る既存のhealthcheck・common_slack・reboot_quory等にも指摘がある。HEADの対象を `/tmp/monthly-lint-baseline-m96zd0_u` に展開して比較した。既存の長い分類式2行は今回触れた式の改行で解消し、それ以外の既存指摘をこの変更で整形・抑止していない。

新規22経路は、4製品だけ／他package混在／関連package／同版unpoller／候補なし、既存preferences、非既定Preferences、非既定Dir::Etc、apt-config失敗、mktemp失敗、版違いInst、Remv、dpkg-query失敗、空のinstalled版、一部製品が未インストール、pinなし／ありsimulation失敗、authy/quory/ansy、判定後の現在版変更、版を読めないInst。実collectorを実行し、update 1回・simulation各1回、0700、priority 999、epoch/+git、現在版の読み直し、完全一致の抽出、pinなし全Inst、報告JSON・inspect/適用後通知の本文と件数、空文字列の下流利用、holdを変更しないこと、終了後のpin削除を検査した。判定後の版変更は新しい現在版をpinしたことと、新しい版へのInstがなお出れば停止することを確認した。

月次lockの10経路は、成功、競合、rc=124、rc=137、rc=100、他ホスト、版違いInst、Remv、query失敗、同版Inst。実apply taskをbyte-for-byteでfixtureへコピーし、lock取得中のapt呼び出し、simulationと実適用のpin内容一致、失敗前に実aptへ進まないこと、事前失敗後もmuteが残ること、timeoutを含むpin削除、lock残存/解放とreboot判定の順を確かめた。

ログと各caseの生成物は `/tmp/exclusion-*.log`、`/tmp/monthly-exclusion-*`、`/tmp/monthly-monnie-lock-*` に保存した。fixture作成途中に判明した不足入力(product_impact/date_time)と、失敗rcでもstdoutにある観測行を表示するケースの期待を修正し、全経路を再実行した。通知の改行がliteralにならない検査も追加した。

## 計画との差・未確認

- 方式・停止条件は改訂1〜3どおり。改訂3の「記録003」への項目名記録は、今回の依頼が指定する新規記録015の本書へ記した。003は変更していない。
- pin引数を末尾へ足すため、apt taskの従来argvを同taskの変数へ移した。apply_timeoutの抽出を対応させ、認識できない式は失敗させる。試験の期待は緩めていない。他ホストのargvは従来と同じ。
- 実ホストでは試していない。monnieの実apt版、既存preferencesの有無、実際のInst出力、root/0700の一時preferencesを実aptが読めることは確かめられない。スタブはファイルの存在・内容・0700を検査するが、実aptのpin解決は再現しない。最初の月次inspectでpinが効かなければ版違いInst/RemvをBLOCKEDとして観測する。同版のInstは改訂3の決定どおり許可する。
- SSH切断・停電・SIGKILLでcontroller/Ansibleのalways自体が動かない場合の実機検証はしていない。一時preferencesはそのapt呼び出しだけのoptionであり、残っても常設apt設定やdpkg holdにはならない。部分適用やlockの調査は別途必要になる。
- 改訂3が参照する再査読の「Test gaps still open」1〜9の別紙はこのフォルダに存在しないため直接照合できない。計画本文の改訂1〜3の明示ケースを上記で検証した。4製品以外の候補がinspectとapplyの間に変わる既存の隙間は計画どおり対象外。
- 着手時点で存在したADR/Context/Policy/Role/計画/カタログ等の他者差分は変更していない。

## 追補: 差分レビュー後の直し(Coordinator、2026-12-28)

差分レビューはApprove(blockingなし)。Minorを次のとおり直した。

- `Dir::Etc` の値の末尾の `/` を許した(`ubuntu-full-upgrade-pin.py`)。既定値が `etc/apt/` と出るaptで毎月BLOCKEDになるのを避ける。試験 `etc_slash` を足した。
- 4製品のRemvで、後継のInstが見える場合もBLOCKEDになることを試験 `remove_successor` で見る。判定のloopから `remv_detail` を外す変異で落ちることを確かめた。
- `always` でpin dirの削除がlock解放より前にあることを `test_pin_removed_before_lock_release` で見る。順を入れ替える変異で落ちることを確かめた。
- 通知の別記行を「月次では版を変えない。週次のjob、または承認のあとの単製品のjobで扱う」へ、ラベルを「監視基盤（apt4製品の候補は別記）」へ改めた。承認の要る版を週次のjobの扱いと読ませないため。
