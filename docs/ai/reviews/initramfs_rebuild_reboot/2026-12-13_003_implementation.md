# initramfs_rebuild_reboot 実装記録

2026-12-13、Implementer。着手時 HEAD は `bc47820`。tracked 差分は無く、案件フォルダの requirement / OPRES は未追跡で存在していた。両入力は変更していない。差し戻し時も同じ作業treeを確認し、レビュー004は変更していない。

## 結果と変更範囲

R1〜R11 と、R12 の wrapper 本体・そのテストを実装した。AC1・AC6 は自己検証合格。AC2 は syntax-check / tester-gate / 新規コード lint / 関連既存テストが合格し、**Semaphore 既存 role 全体の lint は変更前からの109件により未達**。本番への接続・適用・reconcile・operator-runtime 配備・stage・commit はしていない。

差分レビュー004の M1 と今回指定された Minor を修正した。rebuild の mutation 開始時に旧 baseline を削除し、今回の UUID を独立した `.attempt` に保存する。予約成功後の epoch / boot ID を schema=2 の baseline に記録し、post は同じ実行ID・同じノード・予約した起動のID・予約後の起動時刻・異なる事後boot IDをすべて要求する。非quory / quory post とも、上限180秒(+強制終了の猶予5秒)で起動完了を待ってから事後 failed units を収集する。wrapper には inspect を省略する理由をコメントした。

今回の差し戻しで変更したのは `roles/initramfs_rebuild_reboot/files/observe.py`、`filter_plugins/initramfs_guard.py`、`tasks/{main,quory,post}.yml`、`tests/{test_guard,test_playbook}.py`、新設 `tasks/{begin,settle}.yml`、wrapper 本体のコメント、本記録。playbook / defaults / カタログと既存2roleは再変更していない。

初回からの変更・新設パス:

- `playbooks/initramfs_rebuild_reboot.yml`
- `roles/initramfs_rebuild_reboot/defaults/main.yml`
- `roles/initramfs_rebuild_reboot/files/observe.py`
- `roles/initramfs_rebuild_reboot/filter_plugins/initramfs_guard.py`
- `roles/initramfs_rebuild_reboot/tasks/{main,observe,begin,quory,post,settle}.yml`
- `roles/initramfs_rebuild_reboot/tests/{test_guard,test_playbook}.py`
- `roles/semaphore_templates/defaults/main.yml` — カタログ1件追加のみ
- `roles/semaphore_templates/tests/task_flow/test_initramfs_catalog.py`
- `playbooks/README.md` — カタログ1行追加のみ
- `docs/ai/reviews/initramfs_rebuild_reboot/operator-runtime-patch/bin/semaphore-initramfs-reboot`
- `docs/ai/reviews/initramfs_rebuild_reboot/operator-runtime-patch/bin/test_semaphore_initramfs_reboot.py`
- 本記録

`dracut_no_network` / `ubuntu_ipv6_disable` のコード・挙動は変更していない。Slack 通知は追加していない。

## R ごとの実装根拠

| 要求 | 実装・判定 |
|---|---|
| R1 | playbook の localhost play が、実 inventory のリテラル名1件・許可リスト / sandbox_nodes 所属・同名 confirm・phase を接続前に assert。role にも単一対象・confirm の assert を置く。gather_facts は無効。post は quory 専用 |
| R2 | `include_vars` で `dracut_no_network/vars/main.yml` を名前付き読込し、その path を slurp。期待内容は同 role の files から `lookup(file, rstrip=false)` で読む。末尾改行まで比較し、欠落・不一致なら mutation の前で失敗。path / 内容の定義を複製していない |
| R3 | 配置を伴わない Python sensor を root の command で実行。failed units、各 disable_ipv6、`ip -j -6 addr show` の原文、`/proc/stat` の btime、`/proc/sys/kernel/random/boot_id`、実行中 kernel を収集。値とコマンドの rc / stderr を filter で検査して、構造化した事前状態を debug 出力 |
| R4 | quory の sensor だけが `corosync-qnetd-tool -l -v` を実行。単一 Cluster、異なる2 Node ID・2 Client address、各 membership がその2 ID、2件の同じ Ring ID を要求。既存出力の2形式の Node ID 行に対応。null・空出力・stderr・非0終了・欠落・重複・不一致はいずれも mutation 前で失敗 |
| R5 | 収集した `uname -r` を argv に渡して `update-initramfs -u -k <running kernel>`。root の `lsinitrd` に rc=0・stderr無し・dracut version / modules header・対象 conf の通常ファイル一覧行を要求し、networkd / zzzz-dracut-default の部分文字列を全行から拒否。空 / ヘッダのみも拒否。rescue の fail が、再生成した image が残ることと mute / reboot を開始していないことを明示 |
| R6 | 検査合格後、authy / monnie だけ `include_role: recovery_mute, tasks_from: set`。既存 upgrade と同じ120分、target別 mute を再起動前に設定 |
| R7 | quory 以外は reboot module の reconnect 待機後、`timeout --kill-after=5s 180s systemctl is-system-running --wait` で起動完了を待ってから再収集。running(rc0) / degraded(rc1) だけを受付け、timeout・未知状態・コマンド失敗は不合格。degraded は failed units 比較を省略しない。all / default / lo以外の全 disable_ipv6=1、IPv6 address は lo の ::1 のみ、新規 failed unit 無し、事前より新しい btime と異なる有効な boot ID を要求 |
| R8 | quory の mutation block 先頭で旧 baseline を削除し、root:root 0700 の専用ディレクトリ / 0600 の `<record_path>.attempt` に schema=1・node・新しい run_id(UUID) を保存する。検査合格後に60秒遅延予約し、その成功後に epoch / boot ID を観測。schema=2・status=reserved・node・run_id・reservation・before を0600の baseline に保存する。post は起動完了待ち後の観測と両ファイルの slurp / 比較のみ。attempt と baseline の run_id / node 一致、予約した boot ID と before.boot_id 一致、before.boot < reservation.epoch < after.boot、before / after の異なる boot ID に加え、R7 と qnetd を検査。旧schema・前回ID・別ノード・予約前の起動・記録欠落 / 破損は拒否。post は両記録を書換・削除しない |
| R9 | authy の reboot 後検査合格時に `manual_followup` と Wi-Fi 認証の人手確認を表示 |
| R10 | mutation とそれに依存する連鎖を `not ansible_check_mode` の named block にまとめ、destructive tag を付けた。check_mode:false は読み取りのみに付ける。check は前提を実際に検査して予定を表示し、post 指定なら読み取りの比較も行う |
| R11 | `UN-SAFE: Initramfs rebuild reboot` を1件追加。survey は target_host (表示名 node、4台 enum)、confirm (既定値無し)、phase (rebuild / post)。sandbox は列挙しない。wrapper 定数との名前・playbook・survey 整合を追加テストで検証。reconcile は未実施 |
| R12 担当分 | quory 上の専用 Python wrapper 案を新設。引数は node 1件と `--post` のみ。confirm は node から自動設定。project / template を固定名で一意解決し、playbook path も照合。同 template に非終端または未知 status の task があれば拒否。全 task 一覧を使い、直近N件への限定はしない。POST は template_id と固定3変数の environment のみ。応答 template_id も照合。redirect は拒否、timeout は20秒。API / token の原文をエラーに出さない |

収集はコマンドの生データを返すだけとし、検査・比較・継続 / 停止は controller 上の filter と Ansible assert に置いた。failed units の空出力は `--no-legend` で failed が0件の正当な結果なので rc=0・stderr無しのときだけ空リストを許可する。lsinitrd / qnetd / kernel / address / btime / boot ID の空は不合格。post の記録に default の空リストを補って正常化する経路は無い。

## wrapper の配置案とトークン判断

パッチ案は runtime ルートから `bin/semaphore-initramfs-reboot` として追加できる単独ファイルで、既存 wrapper は変更しない。OPRES の定数・hostname / API / name / playbook の固定・拒否条件・JSONL audit の作法に合わせた。現物全文は OPRES に含まれていないため、既存 wrapper と行単位で同一であることを主張しない。

inspect 相当の別テンプレートは存在しないため、その直近成功を wrapper の拒否条件には持たせていない。実行ごとに playbook が live の前提を検査し、生成後の image 検査に合格するまで mute / reboot に進まない。意図的な省略であり、wrapper 本体の定数付近にも同じ理由をコメントした。

**専用 task_runner トークンを推奨**し、既定の `TOKEN_FILE` は `~/.semaphore/initramfs-reboot-token` とした。Ubuntu 月次 apply とは独立に失効でき、運用上の用途を分けられるため。共用する判断になった場合は、先頭の `TOKEN_FILE` だけを `Path.home() / '.semaphore/ubuntu-apply-token'` に変更できる。トークン自体を template 単位に制限できるという意味ではなく、起動範囲は wrapper の固定検査で制限する。トークンの発行・現物読込・権限確認は行っていない。

audit は runtime の `audit/semaphore-initramfs-reboot.jsonl` に分離し、time(JST) / node / result / task_id / detail の既存と同じ5 field。ディレクトリ0700・ファイル0600・実行 uid 所有・通常ファイルを要求し、token / audit の symlink を拒否。POST 前に requested、応答後に started、拒否は refused、応答 template 相違は started_unexpected_template を残す。audit への flock で同 wrapper の検査〜POST を直列化する。

Semaphore UI 等からの同時起動との API の check / POST は原子的ではない。wrapper 外で同時起動しない運用が必要。POST timeout は「未起動」と断定できないため、audit と task 一覧を確認するまで再試行しない旨を返す。権限設定の確認画面、Operator / runtime 文書、ADR / Policy の変更は本依頼の担当外であり、別担当での整備と Reviewer の AC7 確認が必要。

## 自己検証 (AC1・AC2・AC6)

実ホストへの Ansible / SSH は実行していない。新規 role の decoy は `decoy_*` 名、`ansible_connection: local` の使い捨て inventory を使用し、role と playbook のコピーを /tmp に置いた。sensor を固定 JSON に置換し、update-initramfs / lsinitrd / systemd-run / reboot / recovery_mute / timeout の全 task を /tmp 内で action log を書くだけの Python double に置き換えてから実行する。予約時刻・boot ID の観測も /tmp fixture に置換し、置換したコマンドの集合も assert する。読み取りの observe / settle / stamp と mutation の両方を /tmp の log で区別して順序を検査する。qnetd の実体はコピーした sensor に存在しない。conf / baseline / Ansible tmp / owner も /tmp または実行 uid に変更する。production に検証用の guard 迂回変数は足していない。

| 検証 | 実行・結果 |
|---|---|
| AC1、新規判定と decoy | `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/initramfs_rebuild_reboot/tests -v` — 差し戻し対応後は19 tests 合格(判定8件・decoy11件)。最終の記録不変assert追加後、予約/post と旧記録拒否の2 decoyを再実行して合格 |
| AC1、不合格の内訳 | lsinitrd の非0・stderr(Permission denied、rc0でも拒否)・空・ヘッダのみ・conf無し / symlink行・禁止文字列。qnetd の非0・空・stderr・cluster / connection / membership の欠落や重複・異なる Ring ID・不正書式。sensor のコマンド失敗・空・欠落・読取失敗・sysctl不明値。post の古い起動時刻・同一 / 不正 / 欠落 boot ID・前回 run_id・別ノード・予約前 / 予約時刻と同秒の起動・予約記録欠落・新 failed unit・IPv6 の戻り・空address・不正 / 欠落記録・node / schema違い。それぞれ正常例と併せて確認 |
| AC6、quory経路 | decoy の mutation log が rebuild → listing → reserve の順となり、baseline が書かれた。post は同じ起動で非0、予約後の btime と異なる boot ID で成功、eth0=0 に戻すと非0。post を通常 / check 両方で実行し baseline / attempt byte列と mutation log が変わらないことを確認。前回予約成功 → 次回initrd検査失敗 → 無関係な新bootでpost の再現が非0になり、旧baselineを戻しても新attemptと不一致で非0。予約コマンド失敗でもbaselineは無く、不合格 |
| R10 / check | quory と authy の check が完走して予定表示し、mutation log が空、baseline / attempt 未作成。既存baseline / attempt がある状態の check も両ファイルのbyte列を維持。authy の通常decoyは rebuild → listing → mute → reboot の順で事後比較と manual_followup まで完走。型を持った Jinja の dict / list が後続の `.kernel` 参照と post 比較に実際に消費され、None / 空文字への誤変換がないことも確認 |
| 接続前拒否・停止 | confirm 不一致時に role が始まらないこと、conf 不一致 / qnetd null で mutation log が空、initrd不合格で rebuild / listing だけを記録して reserve へ進まず残存imageの説明を出すことを確認 |
| 起動完了待ち | 単体テストで running / degraded を許可し、starting / maintenance / timeout / 空 / stderr を拒否。decoy は reconnect → settle → observe の順を確認。quory post の timeout では後続sensor未実行。degraded に落ち着いてから新 failed unit が現れるfixtureは事後比較で非0 |
| wrapper | `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s docs/ai/reviews/initramfs_rebuild_reboot/operator-runtime-patch/bin -v` — 11 tests 合格。全 API を mock、token / audit は /tmp の inert fixture。引数制限・host / token / audit拒否・名前 / path照合・実行中 / 未知status拒否・terminal / 他template許可・正確なPOST・post制限・応答相違audit・redirect拒否・token非露出を確認 |
| カタログ契約 | `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/semaphore_templates/tests/task_flow -v` — 新規1 test 合格。既存 `test_catalog_safety.py` の関数は下の11シナリオから呼ばれる |
| AC2、syntax | `ANSIBLE_LOCAL_TEMP=/tmp/initramfs-rereview-local ANSIBLE_REMOTE_TEMP=/tmp/initramfs-rereview-remote ansible-playbook -i 'decoy,' playbooks/initramfs_rebuild_reboot.yml --syntax-check` — 合格 |
| AC2、tester-gate | `bash scripts/check-tester-gate.sh` — 全65 playbooks 合格 |
| AC2、新規 lint | `ANSIBLE_LOCAL_TEMP=/tmp/initramfs-rereview-local ANSIBLE_REMOTE_TEMP=/tmp/initramfs-rereview-remote ansible-lint --offline playbooks/initramfs_rebuild_reboot.yml roles/initramfs_rebuild_reboot` — 差し戻し対応後15 files、0 failure / 0 warning、production profile 合格 |
| AC2、既存 dracut (初回実施、本改修では対象不変) | `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/dracut_no_network/tests -v` — 17 tests 合格 |
| AC2、既存 IPv6 (初回実施、本改修では対象不変) | `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v` — 73 tests 合格。既存 HTTP fixture の ResourceWarning が1件出たがテスト失敗は無し |
| AC2、既存 Semaphore (初回実施、本改修では対象不変) | `PYTHONDONTWRITEBYTECODE=1 python3 scripts/tests/semaphore_schedules/run-tests.py` — 136 tests 合格。`PYTHONDONTWRITEBYTECODE=1 python3 roles/semaphore_templates/tests/task_flow/run_task_flow_tests.py` — 全11 scenarios 合格 |
| README整合 | `scripts/check-doc-consistency.py` の check1 に、indexの代わりに作業tree readerと新規playbook pathをmock供給し検査 — compared=130、findings=[]。index は変更していない |
| 差分 | `git diff --check` 合格。最終 status の自分の変更は上記scope内だけ |

### AC2 で残る既存 lint

`ansible-lint --offline playbooks/initramfs_rebuild_reboot.yml roles/initramfs_rebuild_reboot roles/semaphore_templates` は exit=2、109件。内訳は var-naming 96、yaml 8、name 2、risky-file-permissions 2、key-order 1。新規 role / playbook の指摘は無し。

既存を壊したことによる増加かを判別するため、/tmp に roles / playbooks をコピーして `ansible-lint --offline -f json roles/semaphore_templates` を実行し、次にそのコピーの `roles/semaphore_templates/defaults/main.yml` だけを `git show HEAD:<path>` の内容へ戻して同じ lint を行った。**両者とも exit=2 / 109件、(check_name, location.path, description) の multiset が同一**だった。行番号は追加行で動くため比較から除いた。生の比較結果は `/tmp/initramfs-lint-compare-xzi5gqkk/{current,baseline}.json`、stderr も同所。既存の命名・長行・共通通知role等の修正へ scope を広げていない。

## 未解決・後工程

- AC2 の全対象 lint 合格は未達。上記既存109件の扱いを Coordinator / Reviewer に返す。
- AC3〜AC5 の sandbox 実機検証、本番実行、テンプレート reconcile は未実施。sandbox の IPv6 適用状態は本依頼の観測以上には確認していない。
- AC7 はレビュー004で wrapper の単独追加案の形式は満たすとの評価。今回差し戻し対応後の再レビュー待ち。runtime へは未配備。
- R12 の ADR / Policy / Context / runtime 文書 / 権限設定は担当外。確認画面を通る運用をそこに接続してから使う必要がある。
- 予約成功後に baseline の観測 / 保存で失敗した場合、予約自体は存在し得る。baseline が無ければ post は失敗する。旧記録へのフォールバックは無い。
- btime の時刻比較も維持しているため、時計が大きく戻った場合は異なる boot ID でも安全側に不合格になり得る。また Docker の veth が収集途中に消えた場合、sysctl / address の証拠不足で不合格になり得る。取得競合が疑われる場合は読み取りの post を再実行する。
- wrapper の `/tasks` endpoint が全件を返すという既存wrapperと同じ前提は実機未確認(レビュー004 m6)。今回の契約変更対象には含めていない。
- systemd の実予約・実再起動、root での実 lsinitrd / qnetd 出力との適合は decoy では証明していない。quory を最後にし、再起動後の新しい Operator セッションから `semaphore-initramfs-reboot quory --post` で比較する手順を後工程へ引き継ぐ。
