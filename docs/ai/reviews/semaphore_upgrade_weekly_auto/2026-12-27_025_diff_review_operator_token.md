# 差分レビュー: Semaphore operator token(ADR-022 実装)

対象: `playbooks/semaphore_operator_token.yml`、`roles/semaphore_operator_token/`(tasks / defaults / files の3ファイル)、`roles/semaphore_templates/defaults/main.yml`の新entry、`playbooks/README.md`の新行。正本は案021、実装記録023、実行記録024、要件022。実ホストへは接続していない。トークンファイル・configの中身は読んでいない。

## Code Review: semaphore_operator_token

### Summary
トークン値の経路、失敗途中の収束、既存ユーザーの取り込み拒否、ファイル配置、check modeのいずれも、読んで確かめた範囲でblockingな欠陥は見つからなかった。指摘は、revokeが「作成途中のユーザー」で止まること(Minor)と、記録上の未確認事項である。

### Critical Issues
| # | File | Line | Issue | Severity |
|---|---|---|---|---|
| なし | | | | |

### Suggestions
| # | File | Line | Suggestion | Category |
|---|---|---|---|---|
| 1 | roles/semaphore_operator_token/files/semaphore-operator-token.py | 143-159, 250 | revokeが`resolve_user(create=False)`を通るため、「ユーザーは作られたがproject追加(POST)前に失敗した」状態では`member is None`で`project role differs`となり、ユーザーを消せずに止まる。ensureを再実行すれば戻るが、失効が目的のときに失効できない経路が残る。revokeではメンバー不在(許容)と、役割違い(停止)を分けるのが安全側。ただし、管理者権限も無くprojectにも居ないユーザーなので実害は小さい | Minor / 失敗途中の収束 |
| 2 | 同上 | 29-33, tasks/main.yml 29-37 | 共有helperを`/usr/local/libexec/semaphore-operator-token-shared`へ複製し、`SourceFileLoader`で読む。`semaphore-upgrade-detached.py`は`__main__`ガード付きでimport時に副作用が無いことを確認した(未変更)。weeklyが使う本体のパスには触れないので、既存の週次版上げを壊さない。複製はweekly側の版更新に追随しない(次回のensureで再配置される)ため、運用で古い複製を見ても問題ではない、という注記が実装記録にあると良い | Suggestion |
| 3 | 同上 | 213 | トークンの解析が「32文字以上の英数字等が1個」に依存する。名前`semaphore-upgrade-<16hex>`は34文字でこの正規表現に合う。実機(024)でPASSしているのでCLIが名前を出力しないことは確認済みだが、CLIの出力が変わると`cannot uniquely parse token creation`で止まる(安全側に倒れる)。名前を17文字以下の接頭辞にするか、CLI出力の形が変わったら止まる旨を記録しておく | Suggestion |
| 4 | 同上 | 202-205 | ファイルの権限が0600でない・所有者違いのときは`require`で止まり、自動では作り直さない(上書きしない側で正しい)。復旧はrevoke後の再ensureと手動になる。要件側で承知の上なら対応不要 | Suggestion |
| 5 | tasks/main.yml | 74-79 | `no_log: true`のため、失敗時の理由が(stderrの汎用文も)Semaphoreのログに出ない。トークン保護としては正しい。失敗の原因を後から見る手段が無いので、`rc`だけ別taskで出す程度は検討してよい | Suggestion |
| 6 | roles/semaphore_operator_token/files/__pycache__ | - | rootが所有する`__pycache__`(0700)が作業ツリーに残っている(過去のsudo実行由来)。`.gitignore`(20行目)で除外されているのでcommitには入らない。削除にはroot権限が要る | Suggestion |

### What Looks Good
1. トークン値の経路: 値はプロセス内のメモリ・`Authorization`ヘッダ・0600のファイルだけを通る。argv(`--login`/`--name`のみ)、URL、入力JSON(パスと操作パラメータだけ)、stdout(`changed`と固定の要約)に出ない。例外は全て固定文に置き換えて`from None`で連鎖を切り、`main`は固定の1行だけをstderrへ出す。Ansible側は`command`に`no_log: true`で、debugは要約だけ。HTTPErrorは`close()`して本文を読まない。リダイレクトは`NoSmokeRedirect`で拒否、プロキシ無効。
2. 失敗途中の収束: 検証(`verify`)が通った後にだけ`install_token`が走る。ファイルは同一ディレクトリの一時ファイルへ書いて`os.replace`で置換する(0600、fsync、O_EXCL、O_NOFOLLOW)。作成後・検証前の失敗では旧ファイルは無傷で、孤児トークンが残るが、次のensureが名前指定のprune(`own`が現トークンと接頭辞一致)で1本に戻す。置換後・旧トークン削除前の失敗では、ファイルが有効なので次回のensureが名前なしpruneで残りを消す。削除は接頭辞一致の衝突を事前に拒否し、削除後に1本であることを再取得して確かめる。単一flock(LOCK_NB)で並行実行を拒否する。
3. 既存ユーザー: `identity`(username/name/email/admin=false)と`admin is False`、project role=`task_runner`の全一致が必要。admin=trueや役割違いは取り込まずに止まる(実機試験4で確認済み)。重複・欠落は`unique`が拒否する。
4. revoke: `kind`必須(playbook側のassertとhelper側の`execute`の両方)。specsは指定の1種だけで、他種のユーザー・ファイルに触れない。削除前に`resolve_user`で同一性を検証し、削除後に一覧で不在を確認する。ファイルは親のsymlinkを`O_NOFOLLOW`で辿らず、末尾がsymlinkなら止まる。ユーザー削除でトークンが401になることは先に実測済み(024の1節)。
5. 配置: 祖先を`O_NOFOLLOW|O_DIRECTORY`で1つずつ開き、無いのは最終ディレクトリだけを0700で作って所有者を変える。既存ディレクトリのモードは変えない(`fchmod`は新規作成分だけ)。置き場の所有者がownerと違えば止まる。ファイルはowner所有0600。
6. check mode: assertとdebugだけが走り、配置・tempfile・API・ファイル操作は`when: not ansible_check_mode`のblock内。実機試験1でchanged=0を確認済み。tester-gateヘッダ(`check-mode-native`)が既存のweeklyと同じ作法。
7. 対象の限定: `ansible_play_hosts_all | length == 1`と`inventory_hostname in [quory, ansy]`のassertで、`--limit`の外れを止める。`any_errors_fatal`。
8. 既存への影響: `semaphore-upgrade-detached.py`、weekly/upgrade/templatesのroleの本体は差分に無い(`git diff --stat`で確認)。weeklyのdefaultsを`include_vars`で読み、`semaphore_upgrade_weekly_upgrade_defaults`/`template_defaults`を同名でこのroleのdefaultsに定義して前方参照を解決している。
9. catalog: `class: UN-SAFE`、`arguments: ["--limit","quory"]`、`title`、`class_reason`(classとtester-gateが一致しない場合にだけ付ける既存規約どおり)、survey enumの`values`が`{name,value}`で既存のprometheusのentryと同形。`required: false`のenumで、`token_kind`が空ならensure全種、revokeはplaybook側で種類必須を拒否する。READMEの行も作法に合っている。
10. ローカルunittestは19件、skip 1件でOK(`python3 -B -m unittest discover -s roles/semaphore_operator_token/files -p 'test_*.py'`)。

### 確認範囲
読んだもの: tasks/main.yml、defaults/main.yml、semaphore-operator-token.py全体、共有helperの`smoke_token`/`smoke_deadline`/`NoSmokeRedirect`、catalogのentryと既存の作法、README、実行記録024。実行したもの: ローカルのunittestのみ。

### 未確認(実行・実機が要る)
- `token_kind`を空にした`required: false`のenumが、Semaphore UIで空のまま送信できるか、reconcileがこの形のsurveyをそのまま作れるか(024の4節でもreconcile後の画面は未確認)。空が送れない場合、全種ensureはUIから実行できない。
- 本番の置き場`/home/yoshi/.semaphore/`での最初の実行(ansyは`/tmp`へ差し替え)。`/home/yoshi`までの祖先が他者書込可能でないかは、コードは検査していない(各階層は`O_NOFOLLOW`だけ)。
- revokeでユーザーを消したときにDBのトークン行が残らないこと(401になることは実測済みだが、行の残存は未確認)。
- quory上のhelper配置(`/usr/local/libexec`のモード変更が他のhelperに影響しないか)。

### 推奨テスト
1. revokeの「ユーザーあり・project未所属」状態(指摘1)のユニットテストを足す。
2. quoryでの初回ensureの後、`ensure`を再実行してchanged=0、`token_kind=operator-token`のrevokeで他種が残ることを確認する。
3. reconcileのcheck(`--check`)でsurveyの差分が出ないことを確認する。

### Verdict
Approve(blocking findingなし。指摘1はMinor、他はSuggestion。未確認事項はquoryでの初回実行時に確かめる)
