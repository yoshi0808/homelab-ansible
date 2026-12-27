# 実装記録: Operatorのwrapper用トークンをジョブで管理する

2026-12-27 / Implementer。正本021を全節読み、指定範囲を実装した。必須のansible-implementation-styleと、credentialの非露出・command argvについてansible-security-reviewを適用した。実ホスト・本物のSemaphore APIには触れていない。sudo実行、commit、push、Git操作はしていない。Policy・ADR・Role本文・inventory・statusは変更していない。

## 1. 変更ファイル

| ファイル | 内容 |
|---|---|
| `playbooks/semaphore_operator_token.yml` | `semaphore_servers`のうち明示的に選んだ1台で実行する入口。tester-gateはcheck-mode-native |
| `roles/semaphore_operator_token/defaults/main.yml` | 種類の2行、owner、入力の対応、既存defaultsへの参照、helperとlockのpath |
| `roles/semaphore_operator_token/tasks/main.yml` | 対象・引数のassert、check modeの表示、helper配置、private入力、no_log付きcommandとalwaysでの入力削除 |
| `roles/semaphore_operator_token/files/semaphore-operator-token.py` | ユーザー・membership確認、ensure/revoke、CLI発行、所有者・project確認、原子的配置、旧トークン削除、lock |
| `roles/semaphore_operator_token/files/test_operator_token.py` | 偽API・偽CLI、実際の/tmpファイル、ローカルAnsible、偽HTTPエラーの試験 |
| `roles/semaphore_operator_token/files/test_ansy_operator_token.py` | Coordinator専用の実機試験。明示オプション・ansy・root・試験用path・専用ユーザー不在を要求する。Implementerは実行していない |
| `roles/semaphore_templates/defaults/main.yml` | UN-SAFEのcatalog entry、`--limit quory`、任意enumのtoken_kind、ensure/revokeのaction survey |
| `playbooks/README.md` | 新playbookの行 |
| 本ファイル | 判断・自己検証・Coordinatorへ渡す手順 |

## 2. 設計の判断

### 入口・変数・check mode

- catalogは`UN-SAFE: Semaphore operator token`。surveyに自由記述のpathやユーザー名は出さない。token_kindの空文字・null・未指定はensureの全行、actionの空文字・null・未指定はensureにする。不正な値、revokeで種類未指定、複数対象、ansy/quory以外はassertで止める。
- hostsはinventoryの`semaphore_servers`。catalogはquoryにlimitし、Coordinatorの検証時はansyにlimitする。1台のassertを先に行うので、limitなしで両方へ適用しない。
- 種類の表はこのroleのdefaultsだけが持つ。ownerは既定yoshi。API URL・binary・config・admin token path・project名は、weeklyのdefaultsを名前空間付きinclude_varsで読み、その値を参照する。weeklyが参照するupgrade/templatesのdefaultsも既存ファイルから読む。API URL等の並行した既定値は作っていない。
- include_varsを使う理由は、file lookupのfrom_yamlだけでは、weeklyのURLに入るJinja文字列が未展開のまま下流へ渡ったため。実際のcopy taskに同じ入力式を消費させ、JSONの型、展開済みURL/path、nullの種類入力までローカルAnsibleで確認した。
- check modeでは入力・対象検証と表示だけを行う。helper配置、lock、API、CLI、tokenファイル、private入力は扱わない。通知もない。通常実行の一時入力の作成・削除はchangedに数えず、helperのchangedを反映する。2回目のensureで配備物も同じなら、play全体もchanged=0になる。

### identity・発行・失効・途中失敗

- identityはusername、name=username、email=`<username>@invalid.local`、admin=false。週次provisionと同じ比較方法で、既存のname/email/adminやtask_runner以外のroleを取り込んで直さない。ユーザー・membershipの作成後も読み直して確かめる。パスワードは実行時の乱数をAPIへ渡し、保存・表示しない。
- adminトークンはroot:0600の既存ファイルから読む。既存detachedのsmoke_token、deadline、redirect拒否を再利用する。専用ユーザーの新トークンはCLIだけで作り、nameは種類＋乱数、TTLオプションは付けない。stdout/stderrはメモリ内で捕捉する。
- API呼び出しはweekly/detachedの10秒・proxy不使用・redirect拒否・8MiB上限の作法に揃えた。既存smoke_apiはHTTP失敗を一種類へまとめるため、再発行してよい401だけを区別する部分は新helperに置き、共通の安全機構を上記のとおり再利用する。
- 新トークンはGET /userで専用ユーザー・admin=false、GET /projectsで対象project1つだけを確認してから配置する。既存トークンもこの2つで確認する。GET /userの401と明確な所有者不一致だけを再発行の判断に使い、通信断・応答不正・404等は止める。ファイルの所有者・権限が違う場合も止める。
- 一覧の新トークンは作成時のnameで特定する。既存ファイルを使う回は、その値のprefixと一覧のidで特定する。idの形式は上流v2.20.23の8文字prefixに限定し、重複・自己を一意に特定できない応答は削除前に止める。DELETEには一覧のidを使い、トークン全文をURLに入れない。旧行はexpiredを含めて削除し、最後の一覧が自分の1行だけであることを確認する。
- 上流のgetAPITokensはidを8文字に短縮し、deleteAPITokenはそのprefixからユーザー内の該当トークンを解決する。根拠: [v2.20.23 api/user.go](https://raw.githubusercontent.com/semaphoreui/semaphore/v2.20.23/api/user.go)。実APIでのDELETE成功・旧トークンの401はCoordinatorのansy試験待ちである。
- 021の「有効ならchanged=false」と「途中で落ちても次で1つに戻す」を両立するため、有効な既存ファイルでも一覧を確認する。通常はchanged=false。前回の削除失敗で旧トークンが残っていれば、その回だけ削除してchanged=trueにする。検証・rename前の失敗では元のファイルを保ち、rename後の旧トークン削除失敗は失敗として返す。次回ensureで残りを削除する。
- revokeは明示種類のidentity・admin=falseを確かめ、projectに所属している場合はtask_runnerだけを許可する。ユーザー作成後・project追加前に失敗した状態も失効できるよう、未所属はrevokeだけで許可する(025 Minor 1対応)。admin=true・identity違い・所属role違いは従来どおり停止する。adminでユーザーをDELETEし、不在を確認してからファイルを削除する。ユーザーDELETEが失敗したらファイルは残す。他種類のユーザー・ファイルには触れない。既にユーザーもファイルも無い場合はchanged=false。ensureのmembership作成・確認は変更していない。

### ファイル・lock・出力

- ディレクトリの各要素をO_DIRECTORY/O_NOFOLLOWで開き、欠けている最後のディレクトリだけを0700・owner所有で作る。既存のディレクトリ権限は変えない。所有者が違う場合、途中や最後にsymlinkがある場合は止める。
- tokenファイルは0600・owner所有。開いた親ディレクトリfdに対して、乱数名の一時ファイルを排他的に作り、fchmod/fchown、fsync、rename、ディレクトリfsyncの順で配置する。読み取りとrevokeの削除も親fdを使う。一時ファイルの後始末はfinallyで行う。
- helper全体をO_NOFOLLOWのlockファイル＋非blocking flockで囲む。二重実行は待たずに失敗する。wrapper側の要件022は変更していない。
- helperの成功結果はchangedと固定の要約だけ。失敗は固定文だけで、例外・API応答・CLI出力を転記しない。Ansible commandはno_log。HTTPErrorも明示的にcloseし、Pythonの未close警告へ診断値が混ざる経路を閉じた。偽HTTPErrorの初回試験ではダミー値を含むResourceWarningが出たため修正し、ResourceWarningをerrorにした再試験が通った。実トークンは扱っていない。

## 3. 自己検証

実ホストへ接続しない偽API/CLIと、localhostのlocal接続・/tmpだけで実行した。試験用のトークン・パスワードは実行時のsecretsで作り、固定のダミー資格情報は置いていない。ansy用の一括試験はunittest discoveryで起動されず、mainの明示オプションが必要である。

025のMinor 1対応で変更したのは、`roles/semaphore_operator_token/files/semaphore-operator-token.py`、同ディレクトリの`test_operator_token.py`、本記録だけ。resolve_userはidentity確認後、create=Falseかつmembership不在のときだけユーザーを返す。追加した2試験で、未所属ユーザーのrevokeがユーザーを削除し、membership作成やCLI発行をしないこと、および所属role違い・admin=true・identity違いでは対応する理由で停止し、ユーザー・token・ファイルを保つことを確認した。今回の実機試験は行っていない。025の他の指摘は対応していない。

| コマンド | 結果 |
|---|---|
| `python3 -B -W error::ResourceWarning -m unittest discover -s roles/semaphore_operator_token/files -p 'test_*.py'` | Minor 1修正後は21件中20件合格、sudo専用1件skip、rc=0。未所属revoke、revoke時のidentity/admin/role不一致での停止を追加確認。既存の発行→再ensure→ファイル消失→外部失効→revoke、検証・rename失敗時の元ファイル維持、削除失敗後の再実行、symlink、lock、種類の分離、既存ディレクトリ権限維持、判定不能なAPI失敗、出力の非露出も合格 |
| 同上のローカルAnsible部分 | 実roleのcheck mode、実copy入力式のJinja→JSONと下流の型検証、実command/no_logとalways、変更なしのchanged=0を確認。偽helperが秘密値役の乱数をstdoutに出して失敗しても、Ansible出力に出ず入力ファイルが消える |
| `ansible-lint --offline roles/semaphore_operator_token playbooks/semaphore_operator_token.yml` | rc=0、failure/warning 0。依存pathspecのDeprecationWarningのみ |
| `ansible-playbook -i localhost, --syntax-check playbooks/semaphore_operator_token.yml` | rc=0。semaphore_servers不在の警告のみ。task実行・実ホスト接続なし |
| `scripts/check-tester-gate.sh` | rc=0、67 playbooks OK |
| `gitleaks dir --redact --no-banner roles/semaphore_operator_token` | rc=0、検出なし |
| `gitleaks dir --redact --no-banner docs/ai/reviews/semaphore_upgrade_weekly_auto/2026-12-27_023_implement_operator_token.md` | rc=0、検出なし |

補助確認としてPython 3ファイルのAST parse、変更したYAML 4ファイルのsafe_load、新role・入口・記録にIPv4リテラルが無いことも確認した。

## 4. Coordinatorがansyで行う試験

Coordinatorからの報告では、初回の一括試験は最初のensureでrc=1、cleanupはPASS、ユーザーは基準どおりだった。原因は子のAnsibleもrootで起動し、rootのHOMEにvault password fileが無かったこと。yoshiとして手動実行した同じplaybookはensure全行がchanged=3、両ファイルがyoshi所有0600、revoke各種類がchanged=1で通り、片付け済みとのこと。

今回の修正は`test_ansy_operator_token.py`と`test_operator_token.py`、本節だけ。子のAnsibleは`SUDO_USER`をpasswdから解決したUID・GID・補助グループで起動する。HOME・USER・LOGNAME・SHELLを同ユーザーの値にし、PATHは同ユーザーの`~/.local/bin`、`/usr/local/bin`、Pythonのos.defpathとする。root側のXDG/ANSIBLE環境等は子へ引き継がず、rootのvault設定を参照しない。`SUDO_USER`が無い場合や解決できない場合は、APIや試験用ファイルを扱う前に停止する。親の環境・root権限は変えず、APIとファイルの確認・cleanupは引き続きrootが行う。playbookのbecomeと既存の試験フローは変更していない。

ローカル検証コマンドは`python3 -B -W error::ResourceWarning -m unittest discover -s roles/semaphore_operator_token/files -p 'test_*.py'`。18件合格、sudo専用の1件はskip。追加した試験では、SUDO_USER無しで入力読み込み前に止まること、実際の子プロセス起動箇所にUID/GID/補助グループとユーザー環境が渡ること、親のHOMEが変わらないこと、偽の子が失敗してもcleanupが呼ばれることを確認した。子の起動とAPIは偽物で、実ホストには触れていない。

修正後に3節のgitleaksの2コマンドも再実行し、検出なし・rc=0。role側は`files/__pycache__`をpermission deniedでskipしたため、このcacheは未検査。cacheの変更・削除はしていない。

実際のUID/GID・補助グループ・環境の切り替えをOSの子プロセスで確認する試験も作成した。sudoが必要なのでImplementerは実行していない。Coordinatorはansy上で、次の1件を実行できる。実行する子はPythonによるidentity/環境の照合だけで、Ansible・API・tokenファイルには触れない。期待結果は1件合格、skipなし、rc=0。

```bash
sudo -n env PYTHONPATH=roles/semaphore_operator_token/files \
  python3 -B -m unittest test_operator_token.SudoUserChild.test_real_child_identity_and_environment
```

修正後の一括実機試験は**再実行待ち**。通常実行はUN-SAFEの適用であり、Coordinatorがansy上の作業ツリーで行う。以下の準備はsudo無しの呼び出しユーザーとして実行し、一括試験だけsudoで起動する(SUDO_USERが必要)。試験中は同じジョブを他から起動しない。一括試験は2つの専用ユーザーが既にいる場合、APIの変更前に止まる。既存のユーザーを削除して試験を続行する設計ではない。

試験用pathへの差し替えは、defaultsの種類表を読み、basenameを保って/tmpへ移す。token値・configの中身は出力しない。

```bash
umask 077
operator_token_test_root=$(mktemp -d /tmp/semaphore-operator-token-ansy-XXXXXX)
operator_token_test_vars="$operator_token_test_root/vars.json"
python3 - "$operator_token_test_vars" "$operator_token_test_root" <<'PY'
import json, sys
from pathlib import Path
import yaml
defaults = yaml.safe_load(Path('roles/semaphore_operator_token/defaults/main.yml').read_text())
kinds = defaults['semaphore_operator_token_kinds']
for row in kinds.values():
    row['path'] = str(Path(sys.argv[2]) / Path(row['path']).name)
Path(sys.argv[1]).write_text(json.dumps({
    'semaphore_operator_token_owner': defaults['semaphore_operator_token_owner'],
    'semaphore_operator_token_kinds': kinds,
}))
PY
scripts/safe-ansible-check.sh playbooks/semaphore_operator_token.yml \
  -i inventories/homelab/hosts.yml --limit ansy -c local --check \
  -e @"$operator_token_test_vars"
sudo -n python3 -I roles/semaphore_operator_token/files/test_ansy_operator_token.py \
  --run-on-ansy --vars-file "$operator_token_test_vars" \
  --api-url https://ansy.internal:3000/api \
  --admin-file /etc/homelab-recovery/semaphore-templates-api-token \
  --ansible-playbook "$(command -v ansible-playbook)"
```

check modeはassertと段取りの表示だけでchanged=0、fixtureのtokenファイルは作られないことを期待する。一括試験は、上記の試験用varsを`-e @...`で引き継ぎ、内部で次のplaybookを必要な種類・actionに変えて実行する(この行を一括試験より先に実行しない)。

```bash
ansible-playbook -i inventories/homelab/hosts.yml playbooks/semaphore_operator_token.yml \
  --limit ansy -c local -e @"$operator_token_test_vars" \
  -e '{"token_kind":"","action":"ensure"}'
```

一括試験の期待結果はrc=0と次の6つのPASS。child Ansibleの出力はメモリ内で捕捉し、token値が含まれないことを調べる。値・API本文・config本文・childの生出力は表示しない。失敗も固定文でrc=1になる。

1. ensureを2回行い、2回目はchanged=0。
2. semaphore-upgradeのファイルを消すと別のトークンを作る。GET /user/tokensは1行で、一覧のidをDELETEに使ったあと旧トークンが401。
3. 現トークンを一覧のidで外からDELETEすると401。ensureで再発行して1行に戻る。
4. operator-tokenをrevoke後、同名admin=trueのユーザーを作る。ensureは失敗し、そのユーザーを取り込まずファイルを作らない。試験が作った衝突ユーザーは削除して戻す。
5. 各種類のrevokeでユーザーとファイルが消え、その資格情報のGET /userは401。他種類のファイルは維持される。
6. finallyで試験ユーザー・ファイルを片付け、試験前のユーザーID/name一覧と一致する。試験開始前にいたユーザーには触れない。

一括試験が失敗した場合もfinallyで片付けを試みる。cleanup自体が失敗したときはrc=1なので、成功扱いで次へ進めない。削除が完了したかをCoordinatorが確かめるまで再試験しない。強制終了等でfinallyが動かなかった場合は、トークンが無期限であることを踏まえて、対象の試験用ユーザーとファイルを確認して片付ける。

成功後、試験varsと空のディレクトリを片付ける。tokenファイルが残っていればrmdirが失敗するので、無視しない。

```bash
python3 - "$operator_token_test_vars" "$operator_token_test_root" <<'PY'
import sys
from pathlib import Path
Path(sys.argv[1]).unlink()
Path(sys.argv[2]).rmdir()
PY
```

012の基準へ戻す対象は、この試験が足す2ユーザーとそのトークン・ファイルである。template・repository・schedule・taskはこの試験で作成しない。ユーザー全体のID/name一致まで一括試験が確認する。既にある実機全体の状態が012と同じかの照合はCoordinatorが行う。helperの配備物とlockファイルはジョブの実装物として残る。

## 5. 未確認事項・引き継ぎ

- 上記のsudo付き実機試験は作成のみ。実APIのtoken一覧のid/name/user_id/expiredの形、8文字idでのDELETE、CLIの実際の出力形式、ユーザー削除後の401、root→ownerの所有者変更はCoordinatorのansy試験待ち。形が違えば補完せずに止まる。
- quoryでの適用、Semaphoreのcatalogへのreconcile、surveyの実UI、最初の1回の画面起動、wrapper022との接続は未実行。scheduleやwrapperは作っていない。
- 種類の2行は021と依頼の範囲だけ。ADR-018/019/020のユーザーは取り込まない。既存ディレクトリのmodeは指定どおり保持する。
- Git操作は行っておらず、Git indexを使うstaged検査・commit hookは未実行。Coordinatorが既存の他変更と区別してdiff・staged検査を確認すること。
