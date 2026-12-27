# Code Review: Semaphore週次入口2段目、差分レビュー(011)後の直し

2026-12-27 / Reviewer(011の直しだけの再レビュー。011とは別の目)。対象は `git diff --cached`(作業ツリーと同一、unstaged差分なし)のうち、011のblocking 3件、should 2件、nit(rollback_reference)と、Coordinator判断6・7の直し。未修正の残りは再査読していない。

## Summary

011のblocking 3件とshould 2件は、実際に閉じている。pushの直後から使われる手動 `semaphore_upgrade.yml` の版上げと `rollback=true` は、`SEMAPHORE_TASK_ID` が空でも旧来どおり進み、値があって違うときだけ止まる。トークンや秘密の新たな露出、元へ戻す処理が止まる新しい経路は見つからなかった。blockingは無い。残るのは、記録に失敗したrollbackと版上げ失敗の通知文が実態を書かない点(Minor)と、試験の穴(Minor、Suggestion)。

実行した確認(すべてローカル、実ホストなし)
- `python3 -B -m unittest discover -s roles/semaphore_upgrade/files -p 'test_*.py'`: 99件OK(skipped=1、root所有権)。
- `ansible-lint --offline`(roles 2本、入口とquory確認の2 playbook): 0 failure / 0 warning。
- `SEMAPHORE_TASK_ID=986 ansible-playbook -i localhost, test_capture_origin.yml`(通常と `-e semaphore_upgrade_fixture_weekly=true`): failed=0。`test_weekly_handoff.yml`(リポジトリ根から): failed=0、rescued=3。
- `ansible-inventory -i inventories/homelab --host ansy|quory`: ansyに `ansible_connection` 無し(sshになる)、quoryは「hostnameがquoryならlocal」。
- scratchで、`ansible_connection: local` のhostを対象にしたplay(`connection:` 指定なし)から、`ansible_connection` 無しのhostへ `delegate_to` して `command` を流すと、`UNREACHABLE ... Failed to connect to the host via ssh` になる(`ssh` が使われる)ことを実際に確認した。

## Critical Issues

なし。

## 各直しの判定

| 直し | 判定 | 根拠 |
|---|---|---|
| 1 ansyへのdelegate | 閉じた | `playbooks/semaphore_upgrade_weekly.yml:20-26` の探索playから `connection: local` が消えた。`quory` はhost_varsで自己接続だけlocal、ansyはssh。上のscratch実測で、この形ではdelegate先がsshで引かれる。 |
| 2 SEMAPHORE_TASK_ID | 閉じた、退行なし | `roles/semaphore_upgrade/tasks/capture_origin.yml:70-90`。空なら旧来(起動元ちょうど1行)、値があれば行と一致必須、cgroup外(CLI)なら0行必須。weekly入口は `playbooks/semaphore_upgrade_weekly.yml:15`(`lookup('env','SEMAPHORE_TASK_ID') | trim | length > 0`)で事前に止める。手動の版上げと `rollback.yml` は同じincludeを通り、版下げ防止(`upgrade_diagnose.yml:19`)は `rollback` を通らない点も変わらない。 |
| 3 記録できないとき | 閉じた | `semaphore-upgrade-detached.py:516-523` が例外を飲み、`_exclusion_error` を残して復元へ進む。呼び出しは手動rollback(804)と版上げ失敗の自動復元(834)の2か所。`finally`(863-867)で結果をfailed・rc=1にする。blockedを書いた後の失敗はblockedが残り、探索は `state_read` で止まる。印すら書けないときは `_exclusion_error` が結果へ残る。 |
| 4 結果待ち | 閉じた | `ansy.yml:14-18` の上限は `job_wait + 2*smoke + 2*health + api + 300`(既定で1870秒)。ansyのdetachedが持つ時限は、起動元待ち1回、新版のsmoke最大2回、新版と復元のhealth各1回、smoke API(旧版の事前smokeはquoryだけ)で、これを覆う。上限を超えても終端が取れなければ `always` の条件(同 `when:`)が `handed_off and not result_received` で偽になり、失効しない。detachedの `revoke_smoke`(850前後)は結果ファイル書込みより前なので、結果ファイルが出た後にAnsibleが失効しても、detachedはもうトークンを使わない。 |
| 5 alertの確認位置 | 閉じた | 境界の前(`detached.py:761`)で確認し、復元後の確認(672)は `start_and_verify` の後。復元後に1を見つけたとき、サービスは起動済みで、`rollback=failed` として報告される。 |
| 6 alert省略 | 閉じた | `semaphore-upgrade-weekly.py:191-193`。キー無しはfalse、あれば `type in (int, bool)` かつ `== 0`(0.0、None、文字列は拒否)。`test_weekly.py:200-216` が省略・False・0と、True/1/-1/None/文字列/0.0等の拒否を通す。実機記録012・013とも整合。 |
| 7 ダミー秘密 | 閉じた | `test_weekly.py:25`、`test_smoke.py`、`test_smoke_unit.py`、`test_metadata.py` が `secrets.token_hex` 由来。リテラルのトークン風値は残っていない(長さ超過の入力も `token_hex(8193)`=16386文字で上限超過を保つ)。確かめる内容は変わっていない。 |
| nit rollback_reference | 閉じた | キーと読み手の試験が消えた。 |

## Suggestions

| # | File | Line | Issue | Severity |
|---|---|---|---|---|
| 1 | `roles/semaphore_upgrade/files/semaphore-upgrade-detached.py` | 102-140(`notification_text`) | 記録失敗時の通知文が実態を書かない。手動 `rollback=true` が復元に成功し台帳だけ書けなかったとき、結果は意図どおりfailedだが、通知は「失敗(ロールバック)」と理由1行(`exclusion record incomplete...`)だけで、復元が済んでサービスが旧版で動いていることを書かない。ローカルで `notification_text` を呼んで確認した。版上げ失敗(自動復元成功)の通知も `exclusion_error` を表示せず、「ロールバック: success」と元の理由だけになる。`exclusion_error` が結果JSONにだけ残り、Slackでは台帳が書けていないことが見えない。止まる側には倒れているので安全ではあるが、読み手が復元失敗と取り違えうる。 | Minor |
| 2 | `roles/semaphore_upgrade/files/test_weekly_ansible.py` | 29-60 | 接続の試験が実inventoryを通さない。`test_delegate_transport_uses_inventory_and_production_play` は、本番playに `connection` が無いこと(`assertNotIn`)と、fixtureのinventoryでの解決を確かめるが、実inventoryのansyが `ansible_connection` を持たないことは確かめない(私は `ansible-inventory` で確認済み)。また本番playで `include_role` したansy側の `delegate_to` は通っていない。将来inventoryでansyに `ansible_connection: local` を足すと、011と同じ欠陥が試験をすり抜けて再発する。`inventories/homelab` を読んで `ansy` の `ansible_connection` が未定義なことを1行assertするとよい。 | Suggestion |
| 3 | `roles/semaphore_upgrade/files/test_weekly_ansible.py` | 82-88(`test_origin_identity...`の行列) | 空IDの行が「1行なら進む」の1通りだけ。「空ID + 複数行」「空ID + 0行(Semaphore内)」が止まることを固定していない(式の上では止まる)。手動の版上げとrollbackの2名目も同じ行で、実際にrollback側のincludeを別に通してはいない(同じincludeなので実害は無い)。 | Suggestion |
| 4 | `roles/semaphore_upgrade/files/test_weekly_ansible.py` | 98-107 | 結果待ちの試験は、待ち秒数の式の下限と `always` の条件の3通りだけ。`retries` 式(`ansy.yml:31`)と `until`、missing fileからの再試行、rescueから失効しない経路そのものは通っていない。式は読んで正しいと確認した。 | Suggestion |
| 5 | `roles/semaphore_upgrade_weekly/files/semaphore-upgrade-weekly.py` | 188-193 | 応答が `{}`(他のキーを持たない空のdict)でも `isinstance(dict)` を通り、キー無し=falseとして合格する。`api()` がHTTPエラーで落ちる前提なら現実には当たらないが、応答の `id` が要求した project の id と一致することを足すと、省略をfalseとみなす緩和が空応答まで広がらない。 | Suggestion |

## What Looks Good

- 011のblocking 3件に対する直しは、どれも「止める」側を保ったまま手当てしている。特に3は、`blocked` 印を先に書く既存の順序を保ち、復元を止めない。
- 結果待ちの失効の条件が、`handed_off` と `result_received` の2つに分かれ、切り離し前の失敗(handed_off=false)では従来どおり失効し、切り離し後の不確定ではTTLに任せる。handoff fixture(rescued=3)が両方向を通す。
- 手動rollbackのsourceから `smoke`、`weekly`、`transaction` を除外しているので、週次世代を戻しても `assert_notifications_disabled` や `outcome.json`、トークン後始末が手動rollbackで動かない(`rollback.yml:29`)。
- 秘密の露出: ダミー値は実行時生成、実トークンはargv・Ansible引数・結果・transaction.jsonに出ない構造のまま。再レビュー範囲で新たに値を出す箇所は見つからなかった。

## 退行の確認(手動 `semaphore_upgrade.yml` と `rollback=true`)

- `SEMAPHORE_TASK_ID` が空でも通る。実Ansibleの式で、空+1行は進み、空+複数行は止まる(行列は `test_weekly_ansible.py` の `no independent ID` と `rollback no independent ID`、複数行の止まりは式を読んで確認)。
- 台帳が新たに関わる(手動upgradeの自動復元と手動rollbackが `/var/lib/semaphore-upgrade` へ除外を書く)。これは計画8a-4と010の記載どおりで、初回は同ディレクトリを作る。書けないときは復元を続けた上でfailedを返す(上のSuggestion 1のとおり通知が控えめなだけ)。
- 版上げの同一版(`>=`)は通り、版下げだけが止まる。`rollback=true` は版下げ防止を通らない。

## Not confirmed

- 実Semaphore各版が `SEMAPHORE_TASK_ID` を渡すか(未設定でも通るので、手動の版上げ・rollbackの退行にはならない。weeklyは入口で止まる)。
- ansyへの実ssh接続、ansy上の `become`、台帳ディレクトリの実所有権、`sudo -n python3 -B -m unittest ... test_weekly.py`(root所有権のskip分)は未実行。
- 実ansyのdetachedが結果待ちの上限内に終わるか(上限は式からの見積もりで、systemctlやSQLite自体の所要は有限と保証されない。010の記載と同じ)。

## Verdict

**Approve**(blocking無し)。Suggestion 1(通知文)は、手動rollbackの失敗表示が復元の成否を取り違えさせうるので、次の機会に直すと良い。Suggestion 2-5は試験の補強で、止める必要は無い。
