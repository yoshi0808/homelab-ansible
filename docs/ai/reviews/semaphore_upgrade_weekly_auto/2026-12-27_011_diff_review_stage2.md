# Code Review: Semaphore週次入口の2段目(未commit差分)

2026-12-27 / Reviewer(差分レビュー。計画査読009とは別体)。入力は008(8a優先、9節はYoshinobu決定)、009、010、`git diff`と未追跡ファイル全部。

## Summary

8aの10項目は、ほぼ計画どおりに実装され、判定できないときに止める方向で書かれている。ただし**blocking 3件**がある。(1) 探索段のansyへの`delegate_to`が、play単位の`connection: local`のせいでquory上で実行される。(2) `SEMAPHORE_TASK_ID`が無い版では手動の版上げも`rollback=true`も止まる。(3) 手動`rollback=true`が、除外台帳の書込みに失敗すると復元に入らず止まる。手元の単体試験は実行して77件中76件合格・1件skip(root所有権)を確認したが、(1)(2)(3)はいずれも試験が通る形で入っている。

## Critical Issues

| # | File | Line | Issue | Severity |
|---|---|---|---|---|
| 1 | `playbooks/semaphore_upgrade_weekly.yml`、`roles/semaphore_upgrade_weekly/tasks/deploy_pair.yml`、`collect.yml`、`discover.yml` | weekly.yml:23、deploy_pair.yml:3、collect.yml:3、discover.yml:59 | **ansyへの`delegate_to`が、実際にはquory上で動く。** 探索のplay(`hosts: quory`)に`connection: local`があり、ansyは`inventories/homelab/hosts.yml`で`ansible_connection`を持たない(quoryだけhost_varsで持つ)。この条件でdelegate先がlocalになることを、scratchで再現した(`connection: local`のplayから、到達できない名前のホストへ`delegate_to`して`hostname`が成功する)。結果は次のとおり。(a) ヘルパーはquoryへ2回入り、ansyへは入らない。(b) `collect`のansy分はquoryの版・binary・台帳を読む。したがって`select_release`の`ansy`が実はquoryで、「ansyが新しい版なら止める」「ansyが同版なら合格記録で再開」の判定が空文字のように通る。(c) 後続の`hosts: ansy`のplayは`/usr/local/libexec/semaphore-upgrade-weekly`が無く`provision`で落ちる(止まる側には倒れる)。(d) discoveryの後始末のansy側`file: absent`もquory上で動く。計画8a-1・7・8の「ansyの状態を読む」が成立していない。 | blocking |
| 2 | `roles/semaphore_upgrade/tasks/capture_origin.yml`(`rollback.yml:8`と`upgrade.yml:127`の両方から入る) | 70-90 | **`SEMAPHORE_TASK_ID`が空のとき、Semaphore上の手動の版上げも`rollback=true`も止まる。** `launched_by_semaphore`はcgroupで決まるので、値が無い版のSemaphoreでは常に`controller_job_id is match('^[1-9][0-9]*$')`が偽になる。`rollback.yml`も同じincludeを通るため、`rollback=true`が止まる。依頼の観点(「`rollback=true`が止まらないか」「版上げ・ロールバックが、版下げの防止と起動元の見分け方以外で変わらないか」)に反する。下の「SEMAPHORE_TASK_IDの評価」を参照。 | blocking |
| 3 | `roles/semaphore_upgrade/files/semaphore-upgrade-detached.py` | 775(rollback)、806(upgrade失敗) | **手動`rollback=true`は、除外の記録が書けないと復元へ入らない。** `exclude_version`は`boundary_crossed = False`の間に呼ばれ、例外になると`except`は`mode == rollback`かつ境界前の分岐で何もしない。台帳が`blocked`印のまま(前回の書込み中断。これは台帳が壊れたときの正常な状態)、ディレクトリのmode違い、ディスク満杯などで、復旧手段である手動ロールバックが動かなくなる。`test_manual_rollback_record_failure_does_not_stop_or_restore`がこの挙動を固定している。同様に、upgrade失敗の自動復元(806)でも、記録に失敗すると**壊れた新版を動かしたまま**になる。8a-4の字面(「書けなければ、その回は失敗」)と、依頼の観点が食い違うのでCoordinatorの判断が要るが、私の推奨は「`blocked`印を先に書き、全文の書込みに失敗しても復元は続ける」。`blocked`が残れば次回の探索は`state_read`で必ず止まるため、除外を書けなかった版が再度当たることはない。 | blocking(8a-4の読み替えが要るならCoordinator判断) |

## SEMAPHORE_TASK_IDの評価(依頼の明示観点)

**quoryを2.19系へ戻したあと、Semaphoreのボタンで上げ直すと何が起きるか。** 2.19.12にはこの環境変数が無いので、`capture_origin.yml`の2つ目のassertが偽になり、`upgrade.yml`の準備(install前、`capture_origin`は127行)で失敗する。バイナリも台帳も変わらないので安全に止まるが、**ボタンでは永久に版上げできない**。`rollback=true`のボタンも同じ。`--check`(Dry Run)は`not ansible_check_mode`のため`capture_origin`を通らず、Dry Runは通って本番だけ落ちる。CLIから直接流す道(cgroup外、`launched_by_semaphore`が偽)だけが残る。2.20.23と2.20.26は上流で確認済みだが、間の2.20.24-25と、2.20.0-22は未確認なので、同じことが2.20系の一部でも起き得る。

**手動の版上げだけ値が無いときは旧来の見分け方へ戻す案の当否。** 妥当。ただし次の形にする。

- 値が**空**のとき: 旧来のとおり、起動元の行が**ちょうど1行**のときだけ進む(0行、複数行は止める)。値が**ある**のに行のIDと違うときは止める(今のassertのまま)。
- 「手動の版上げだけ」ではなく、**値が空かどうか**で分ける。入口(weekly)が起動元になるのは、2.20.23以上のquory/ansyだけで、weekly自体はmajor不一致で2.19→2.20を扱わないため、weeklyで空になる経路は実質無い。weeklyの入口playbookに「`SEMAPHORE_TASK_ID`が非空」の事前assertを足せば、入口は厳格のまま、手動と`rollback=true`だけが旧来の挙動に戻る。
- 旧来の挙動は「他にマッチする行が1つでもあれば止まる」ので、2本同時に走る事故は引き続き防げる。`SEMAPHORE_TASK_ID`が加えている保護は、「自分の行がregexに当たらないのに、別の行が1つだけ当たる」場合に限られ、狭い。値が空のときだけ旧来へ戻しても、守りはほぼ落ちない。
- 試験は`test_weekly_ansible.py:56-66`の`('no independent ID', True, '', [manual], False)`を、版上げと`rollback=true`の両方で「空なら成功」へ改め、weeklyの事前assertの試験を足す。

## Suggestions

| # | File | Line | Suggestion | Category |
|---|---|---|---|---|
| 4 | `roles/semaphore_upgrade/files/semaphore-upgrade-detached.py` | 637 | `assert_notifications_disabled`はDBを戻した直後・startの前に例外を出す。スナップショットのalertが1だと、ansyのSemaphoreが**止まったまま**残る(復元失敗として報告はされる)。8a-9の「DBを戻したあとにも確かめ直す」の字面には合うが、止めるのは「起動前」でなく「起動後に通知を切る」か「起動はして失敗を報告」が安全。ansyは開発ノードなので許容できるなら、記録だけでよい。 | should |
| 5 | `roles/semaphore_upgrade_weekly/tasks/ansy.yml` | 15-24 | 結果ファイルの`slurp`を最大1200秒待つ(`retries: 400 × delay: 3`)。detachedの`job_wait_timeout`上限は600秒で、smokeにも600秒、再試行で更に伸びる。待ちを超えるとrescueで「合格を確認できない」になるが、その時点でdetachedはまだ走っていて、`always`のcleanupがtokenを失効させる。新版のsmokeがtoken失効で落ち、**ansyが誤って復元される**可能性がある。待ちの上限をdetachedの最長経過(待ち+smoke×2+復元)以上にするか、tokenの失効をdetachedの結果が出てからにする。 | should |
| 6 | `roles/semaphore_upgrade/files/semaphore-upgrade-detached.py` | 541 | `rollback_reference`はどこからも渡されない(`grep`で唯一の読み手が試験)。計画8a-5の「いま戻す先として参照している世代は消さない」は、weeklyの版上げ中には該当が無いので害は無いが、保護が実在するように読める。キーを削除するか、実際に渡す。 | nit |
| 7 | `roles/semaphore_upgrade_weekly/files/semaphore-upgrade-weekly.py` | 268-270 | token候補が2つ以上拾えると`require`で落ち、**発行済みのtokenが誰にも渡らずTTL(1時間)まで残る**。値は出ないので漏えいではないが、失効に使えない。CLIの出力が1語だと分かるなら、候補の数でなく全体の形を検査する、または失敗時にloginでtoken一覧から`--name`で探して失効する。 | nit |
| 8 | `roles/semaphore_upgrade/files/semaphore-upgrade-detached.py` | 430-436 | 初回だけ、`mkdir`のあと`state.json`を書く前に落ちると、ディレクトリだけがあり`state.json`が無い状態になり、以降は「破損」として全て止まる(直し方は手作業になる)。`initialize`を一時名で作って`rename`にするとよい。頻度は極小。 | nit |

## 8a 10項目の確認

| 項目 | 結果 |
|---|---|
| 1 再開 | 判定は`select_release`と`discover`にある。ただし**finding 1により、ansyの値を取れていない**。直せばよい。 |
| 2 起動元 | 手動・入口・CLI・複数・無関係・古い行の11通りを`test_weekly_ansible.py`で確認済み(実Jinja)。finding 2。 |
| 3 確認ジョブ | 旧版の事前確認は`wait_for_jobs`の後、`boundary_crossed = True`の前(detached.py:726-734相当)。失敗は`BoundaryTimeout`→`aborted`・除外なし。新版は`SmokeTerminalFailure`(`error`/`stopped`を観測したとき)だけ1回再試行、他は再試行せず復元へ。同じjob IDを拒否。計画どおり。 |
| 4 台帳 | 復元前に除外を書く順序は実装済み。壊れたとき: `blocked`印と`state_read`で探索側は止まる。finding 3(書けないときの復元)が未決。manual rollbackの除外対象は`rollback_recovery["version"]`(実測)で正しい。除外時にその版の合格記録を消す。 |
| 5 世代記録・掃除 | `outcome.json`なしの世代は保護される。successの新しい2つより古いsuccess/failed/abortedだけを消し、全記録の検証を削除前に済ませ、symlinkと`backup_dir`を保護。回収するのは名前の形が一致する世代だけ。**戻すのに要る世代を消す経路は見つからなかった**(新しい2つのsuccessと、それより新しいものは残る)。 |
| 6 tokenと通知 | 専用ユーザーのtask_runnerへTTL 1h、`/run`にroot:0600、`O_EXCL|O_NOFOLLOW`、値は標準出力・argv・Ansible引数・例外に出ない(固定文言に潰している)。quoryは`systemd-run`受理後にdetachedへ責任が移り、起動できなければ入口が消す。ansyはansy.ymlの`always`で失効。値が`transaction.json`に残らない(パスのみ)。finding 5(待ち超過での失効)に注意。 |
| 7 更新なし/判定不能 | `Link`を最後まで追い、origin/path変更・ループ・満杯ページ・形不正を拒否。両host major不一致・assetの欠落/重複・digest不一致・ダウンロード不一致で止まり、候補0件のときだけ`no_update`。 |
| 8 試験用資源 | 名前の重複・URL・鍵・survey・arguments・ユーザー権限・member roleを検査し、直さず止まる。quoryは確認テンプレートを一意に引き、ansyだけを対象にする(確認playbookのplay 2は`connection: local`を持たない)。 |
| 9 ansy通知 | 入口の前、結果検証、復元後に`slack_alert`とproject `alert`を検査。ansyにwebhookは置かれない(`notifications_suppressed`がansyで真、`prepare_detached.yml`の2タスクが`when`で外れる。入口の通知は`delegate_to: localhost`のcommon_slack経由でquory側だけ)。 |
| 10 push影響 | catalogに入口UN-SAFE・確認SAFE。scheduleは足されていない。`rollback=true`は版下げ防止を通らない(正)が、finding 2で別の理由で止まる。 |

## 依頼の個別観点への回答

- **計画に無い実装**: 見当たらない。`playbooks/semaphore_upgrade.yml`のヘッダ追記、`rollback.yml`のsource除外キー追加は計画の範囲。
- **版下げ防止の効き**: `upgrade_diagnose.yml:19`の`version(..., '>=', version_type='semver')`は、同じ版・新しい版を通し、古い版だけ止める。入口のweeklyには入らない経路でも同じ。`rollback`はdiagnoseを通らない。
- **webhook/token**: ansyにwebhookは置かれない。tokenの値がrepo・ログ・結果・台帳・通知のどこにも出ない。標準エラーは固定の1行。
- **quoryの確認ジョブ**: 接続先は`hosts: ansy`だけ、`ping`と`debug`だけで状態を変えない。テンプレートはcatalogで入口UN-SAFE・確認SAFE、scheduleは足されていない。nonceの形(64桁16進)は`run_smoke`の`token_hex(32)`と一致。
- **除外・合格記録の順序**: 除外は復元の前。合格記録は`record_success`でsmoke成功後、`outcome.json`より前。その後に`outcome.json`が`failed`に書き換わっても(掃除の失敗など)合格記録は残るため、次回のansy再開(reuse)は「結果はfailedだったが版は動いている」ansyを通す。版自体は合格しているので許容できるが、記録としての食い違いは残る。

## What Looks Good

- 判定できないときの既定が止まる側に統一されている。台帳の`blocked`印、固定文言の例外、世代の`outcome.json`なし=保護。
- `write_result`が`O_NOFOLLOW`・`fsync`・ディレクトリの`fsync`になり、置換の失敗を残す。
- 新規の入口が`--check`で何も変えない。探索のダウンロードも通常実行だけ。
- 手元の試験を実行して確認した: `test_detach_boundary test_sqlite_restore test_smoke_unit test_metadata test_weekly test_weekly_ansible test_weekly_transaction`は77件でOK(skipped=1、root所有権)。`scripts/check-tester-gate.sh`はOK(66 playbooks)。

## Test gaps

- `delegate_to`の接続先を確かめる試験が無い(finding 1)。`test_weekly_ansible.py`はローカルの実Jinjaで、`ansible-playbook`の接続層を通さない。ansyに見立てたinventoryのhost(`ansible_connection`なし)へ`delegate_to`して`ansible_play_hosts`/`hostname`が違うことを見る、play単位の確認が要る。
- `SEMAPHORE_TASK_ID`が空の経路が、手動の版上げ・rollback双方で「止まる」ことを固定している(finding 2)。
- 台帳が`blocked`のときの手動rollbackは「止まる」が正と試験されている(finding 3)。
- 実root所有権・sudo fixture・偽HTTP試験は未実行(010の記載どおり)。

## Not confirmed

- 実Semaphore(2.20.23/2.20.26)が`SEMAPHORE_TASK_ID`を`ansible-playbook`に渡すこと(上流の確認はCoordinator側)。2.20.0-22と2.20.24-25は未確認。
- quory登録鍵でのansyへの実接続、reconcileが作る確認テンプレートの`description`が`provision`の期待値(`semaphore-templates:playbook=... variant=`)と文字どおり一致するか。
- ansyにadmin token用ファイルがあること。
- scratchでの`connection: local`の再現は、`/tmp/claude-1000/s/358153091036/scratchpad/dt`で`ansible-core 2.20.1`を使った。実ホストへは接続していない。

## Verdict

**Request Changes**(blocking 3件)。

推奨テスト: (1) finding 1の修正後、`connection: local`を探索のplayから外し(quoryは`host_vars/quory.yml`が`local`にする)、ansyへのdelegateだけをTesterがansyのsandbox相当で確認。(2) finding 2の修正後、`SEMAPHORE_TASK_ID`を空・一致・不一致にした版上げ/rollbackをfixtureで。(3) finding 3の方針決定後、`blocked`印がある状態の手動rollbackを試験にする。
