# 隔離実装と自己検証 (2026-12-29)

要求の正本は `docs/ai/reviews/operator_prohibitions/2026-12-29_003_test_isolation.md`。
002と003は着手前からの差分を保持し、編集していない。実ホストへの接続、権限昇格、git index・commitの操作は行っていない。

変更ファイル:

- `roles/operator_test_runner/files/operator-test-run`: 空から環境を構成し、clone・試験・`--check`を同じ起動経路へ通す。時間制限、資源制限、出力のpipe、ロックと掃除を外側で管理する。
- `roles/operator_test_runner/files/operator-test-inside`: 配置・mount・namespace・user namespaceの再作成禁止・uid/gid・capability・no_new_privs・資源制限・環境・fdを許可リストと期待値で照合する。検証成功を専用pipeで通知し、閉じてから同じプロセスでexecする。
- `roles/operator_test_runner/defaults/main.yml`: 検証スクリプトの配備先と説明。
- `roles/operator_test_runner/tasks/main.yml`: bubblewrapとroot:root 0755の検証スクリプトの配備、末尾のrunuserによる`--check`。Ansible moduleを試験ユーザーのプロセス掃除の対象にしない。`changed_when: false`、check modeでは実行しない。
- `roles/operator_test_runner/tests/test_operator_test_runner.py`: 既存のunittestへ否定試験・起動経路・資源制限・終了コード・配備契約・実隔離の試験を追加。試験用コピーの置換項目は試験ファイル冒頭に明記する。
- `playbooks/operator_test_runner_setup.yml`: ヘッダの説明と戻し方のみ。
- `playbooks/README.md`: 対象playbookの説明のみ。
- `roles/semaphore_templates/defaults/main.yml`: 対象playbookの説明のみ。classは維持。
- 本ファイル: 実装・検証記録。

sudoers.j2とfirewall.nftは変更していない。

| AC | 実装と確認範囲 |
|---|---|
| AC1 | cloneと試験は検証付きbwrap内のみ。配置は契約どおり。bundleはcloneの段だけ見せる。各namespaceとmount・配置の許可リスト、および5フォルダのbind元のdevice/inode同一性を検証する。check・cloneでは作業用3フォルダの空も確認する。追加契約の否定試験は成功。今回の実隔離はskip。 |
| AC2 | bwrapや起動環境が使えない場合、検証不一致、成功通知がない場合は78。起動失敗と各検証の否定試験を実行した。 |
| AC3 | sudoersと引数の契約、2/75/76/77/124/137、600秒とkill-after 10秒、既存の資源上限、ロックと掃除を維持。外側のtimeoutと独立した読み取り期限、終了コードと1行の理由表示、fd閉鎖、残留ロック解放を単体検証した。3000段・権限制限・symlinkの掃除、mount境界拒否、出力先閉鎖後の試験終了コード保持も確認した。実隔離の時間切れ・残留プロセス試験はskip。 |
| AC4 | 既存ユーザー・sudoers・firewall・tmpfsを継続利用し、1回のsetupで移行する構成。時刻をpreserveするロック、既存Linuxユーザーに対するAnsible moduleの無変更判定、全書き込みtaskのcheck modeゲートを確認した。実機の2回適用とchanged=0は未確認。 |
| AC5 | setup末尾の試験ユーザーによる`--check`が非0ならtaskが失敗する。taskの引数、順序、changed抑止とcheck modeゲートを単体検証した。実機実行は未確認。 |
| AC6 | 通常プロセスでのnamespace確認前後の厳密なfd照合、事前確認の失敗分類、各検証の不一致を検出する試験と、実隔離での成功・namespace/mount欠落・fd・切り離した子の時間切れ試験を既存ファイルへ追加。Coordinatorによる前回版の実隔離80件は成功。今回の修正後の実隔離群はsandbox制約でskipしており、再実測は未確認。 |

検証結果:

- sandboxの外の実測は、Coordinatorがansyで実行し、80件がskipなしで成功した(今回の差し戻しで受領した報告)。Implementer自身の実行ではなく、今回の修正を加える前の結果である。

- `python3 -B -m unittest discover -s roles/operator_test_runner/tests -q`: `Ran 67 tests`, `OK (skipped=2)`。実隔離の試験群のsetUpClassが1 skip、既存ACL実測が1 skip。
- 実隔離: `bwrap: No permissions to create a new namespace, likely because the kernel does not allow non-privileged user namespaces`。別の権限・経路での回避は行っていない。
- ACL実測: 使い捨てフォルダのfixture作成が `setfacl: Invalid argument`。否定試験を含むACLの単体検証は成功した。
- `ansible-playbook --syntax-check`: localhostだけの一時inventoryと、Vault設定を持たない一時ansible.cfgで成功。実ホストへの接続なし。対象hostがinventoryにない旨の警告のみ。
- `ansible-lint --offline`: 同じ一時設定でplaybook・tasks/main.yml・tasks/home.yml・defaults/main.ymlの4ファイルを検査し、0 failure / 0 warning。依存ツールのdeprecation表示はある。
- Pythonの2スクリプトの`compile()`と`git diff --check`: 成功。
- 当初の静的検査は空のVault入力で失敗した。一時設定のinventory表記にも誤りがあり、絶対パスの専用inventoryへ修正した後、上記の検査に成功した。

今回の差し戻し2回目の修正:

- `remove_run_dirs`はfd基準の反復処理に変更。パス長・再帰深さ・深さに比例するfd数に依存しない。ディレクトリの権限を戻し、symlink自身はunlinkし、先は辿らない。device番号とmount IDで別mountへ進む前に拒否する。3000段と権限制限、symlink先の保持、境界拒否と掃除不成立時の起動抑止を試験した。mount境界の試験はmount IDの観測値を模擬しており、新しいmountは行っていない。
- 新しい終了コード79は「後片付けが完了しない」を表す。開始時なら試験を起動せず止まり、終了時なら試験の成功を返さず79になる。既存の75(ロック)、76(bundle)、77(commit)、78(隔離)、124/137(時間切れ)と区別する。
- 外側が/work/src・/work/home・/tmp・/usr・/etc/alternativesのdevice/inodeをJSON引数で渡し、insideが実際の各フォルダと照合する。check・cloneでは作業用3フォルダの空も検証。各フォルダの不一致と初期内容の否定試験、および実隔離群へのbind差し替え試験を追加した。
- 出力はbufferへ残さず転送し、書き込み不能になった出力先を捨てても試験を継続する。runner自身の進捗・診断も同じ転送経路とし、終了時のbuffer flushで120にならない。書き込みはnonblockingとし、待機にも外側の期限を使う。先に閉じたpipeでも試験の23を返す回帰試験が成功した。
- 読み取りループはmonotonic時計で600+10秒の期限を持つ。timeoutの終了を待つだけにせず、期限を超えたらプロセス群をKILLし137を返す。timeoutを外した子を用いた回帰試験も成功した。
- 1・3・4の回帰試験は/tmpへ保存した修正前runnerで失敗することを確認した(4は試験のsleepだけ0.5秒へ縮め、回帰確認自体も有限にした)。2は照合処理を外すと否定試験が失敗することを確認した。いずれも修正版では成功。
- setupのヘッダへ、最後の検証が実行中の試験の回を止めるため、同時に流さない旨を追記した。

前回の差し戻しの修正(維持):

- bwrap事前確認に/libと/lib64のsymlinkを追加。namespace作成不能の既知の診断だけをskipし、exec失敗・引数誤りなどは試験失敗とする。分類と引数の回帰試験を追加した。
- 開発者の追加グループは、手元のinsideコピーで観測値のみを主gidへ置き換える。配備される追加グループ検証は維持した。置換項目を試験ファイル冒頭に記した。
- ctypesによるnamespace再作成禁止の確認は短命の子で行い、libffiのloader資源を親のfdに持ち込まない。許容する拒否errnoもfd許可リストも変更していない。通常プロセスで、読み込み直後・native確認後・namespace確認後・fd検証後・通知pipe閉鎖後のfdを実測した。namespace観測とsession番号のみ試験用に模擬し、native確認とfd検証は実際に実行した。既知の拒否以外は成功にしない試験も追加した。
- 手元の掃除fixtureは対象の終了またはzombie化まで待ち、ロック解放前に次の回を始めない。ロック取得完了をpipeで受けるようにし、隔離なしの回帰試験も成功した。
- 2(ユーザー違い)・75・76・77の標準エラーへの理由表示を復元し、各1行の診断を単体検証した。
- 記録をrole内から本案件ファイルへ移動した。実隔離に関する前回のskipは、sandbox外の成功を示すものではなかった。上記の事前確認修正後もこのsandboxではnamespace作成不能のためskipとなる。

契約・検証手段に関する補足:

- 環境の配置、配備先、Operatorから渡す引数の契約は維持した。追加契約に従うbind元照合と、掃除失敗を表す79を追加した。insideへの内部引数は同一性JSONの分だけ増えた。
- 実装スタイルskillの「100行超または複雑なshellはPythonへ書き直す」に従い、既存runnerをPythonへ移行した。`bash -n`はPythonファイルに適用できず、Python構文検査へ置き換えた。
- ファイルサイズの上限は、以前のBashの`ulimit -f 1048576`の実効値を維持した。ローカルの使い捨てbashで、soft/hardとも1073741824バイトになることを確認した。
- bubblewrapが自動で設定するPWD、固定のdevice symlink、条件付きproc coverも期待値に含む。[bubblewrap 0.11.1の上流実装](https://github.com/containers/bubblewrap/blob/v0.11.1/bubblewrap.c)のSETUP_MOUNT_PROC、SETUP_MOUNT_DEV、exec前処理を確認した。
- 起動側と検証側で固定値を独立に持つのは、起動設定の欠落・不一致を検出するためである。一致は単体試験で検査する。

未解決事項は、setupの実機再実行によるchanged=0、実際のoperator-runtime commitの試験。実測できていないACを充足済みとは扱わない。一時検証ファイルは削除し、起動した検証プロセスの残留がないことを確認した。

## Coordinatorの確認(2026-12-29、ansy、修正後)

上の表と検証結果で「実隔離はskip」「再実測は未確認」としている点は、Implementerのsandboxの中での話である。sandboxの外の一般ユーザーで、次を確かめた。

- 単体試験は、実隔離を含む89件がskipなしで成功した。
- 結果を出力するだけのcommitを隔離した環境で動かし、見えるもの、書けるもの、プロセス、fdが003の「形」のとおりで、ホストの通信とソケットに届かないことを確かめた。
- 残ったプロセスと一時フォルダは無い。

再レビューのMinor 3件はCoordinatorが直した(数行の修正のため、Implementerへ差し戻していない)。出力先のblockingの設定を元に戻す、診断の行も短い期限まで書けるのを待つ、期限のときに試験がすでに終わっていればその終了コードを返す。それぞれに試験を足し、上の単体試験の件数はこれを含む。

確かめていないこと: 専用のユーザーでの動作、roleを実際に流した移行と2回目のchanged=0、本物のpytestでの実行。quoryのジョブとOperatorの確認(003)で確かめる。
