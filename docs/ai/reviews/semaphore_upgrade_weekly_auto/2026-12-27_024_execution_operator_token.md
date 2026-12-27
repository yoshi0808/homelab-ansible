# ansyでの実行記録: wrapper用トークンを作るジョブ(2026-12-27)

Coordinatorが、作業ツリーのコードでansyに対して流した。quoryには触れていない。トークンの値とconfigの中身は表示していない。

## 1. 先に確かめたこと

ユーザーを消すとトークンも消えるか。試験用のユーザー `zz-userdel-probe` をadminのAPIで作り、CLIで1hのトークンを作った。

- 作ったトークンで `GET /user` を呼ぶと200で、持ち主はそのユーザーだった。
- `GET /user/tokens` は1行を返した。その行の `id` はトークンの値と一致しない。
- adminでユーザーを `DELETE /users/{id}` すると204になった。そのあと、同じトークンで `GET /user` を呼ぶと401になった。ユーザーは一覧から消えていた。

## 2. 実行

試験用の置き場(`/tmp/semaphore-operator-token-ansy-*`、yoshi所有0700)を使い、実装記録023の4節の手順で流した。

| 順 | 内容 | 結果 |
|---|---|---|
| 1 | check mode(`safe-ansible-check.sh`) | ok=3、changed=0。ファイルは作られない |
| 2 | 一括試験(1回目) | 失敗。cleanupはPASSで、ユーザーは基準どおり。原因は、子の `ansible-playbook` がrootで動き、rootにはvaultのパスワードファイルが無いこと |
| 3 | 原因の確認のため、yoshiで直接流した。`ensure` 全行 → `revoke` ×2 | ensureはchanged=3で、ファイル2つがyoshi所有0600で作られた。revokeはそれぞれchanged=1で、ユーザーとファイルが消えた |
| 4 | Implementerが、子をSUDO_USERとして起動するよう試験を直した | 記録023 |
| 5 | 一括試験(2回目) | rc=0。6項目すべてPASS(下) |
| 6 | 差分レビュー025のMinor 1(未所属ユーザーのrevoke)を直したあとの一括試験(3回目) | rc=0。6項目すべてPASS。終わったあとはユーザー2人、DBのトークン2本 |

2回目の一括試験でPASSした項目:

1. `ensure` を2回流すと、2回目はchanged=0
2. ファイルを消すと別のトークンを作り、古いトークンは401。DELETEには一覧のidを使う
3. 外から失効させたトークンは、`ensure` で作り直す
4. 同じ名前でadmin=trueのユーザーがあると失敗し、取り込まず、ファイルも作らない
5. `revoke` でユーザーとファイルが消え、古いトークンは401になる。ほかの種類のファイルは残る
6. 片付けのあと、ユーザーのIDと名前は試験前と同じで、試験用のファイルは無い

どの回も、捕捉した出力にトークンの値は含まれなかった(試験が確かめる)。

## 3. 終わったあとの状態

012の基準と同じである。

- ユーザー: `yoshi`、`semaphore-query`
- DBの `user__token`: 試験前の2本だけ。APIの `/user/tokens` はyoshiの1本だけを返す
- repositoryは1、templateは58、scheduleは24でactiveは0、通知(alert)は無効、版は2.20.23
- `/run/semaphore-upgrade-weekly*` は無い。試験用のディレクトリは消した

ジョブの実装物として、`/usr/local/libexec/semaphore-operator-token`、`/usr/local/libexec/semaphore-operator-token-shared`、`/run/lock/semaphore-operator-token.lock` が残る。

## 4. 確かめていないこと

- quoryでの実行、reconcileのあとのsurveyの画面、最初の1回をSemaphoreで押すこと、wrapper(要件022)との接続
- ansyでは置き場を `/tmp` へ差し替えた。本番の置き場 `/home/yoshi/.semaphore/` は、quoryで最初に流すときに使われる
