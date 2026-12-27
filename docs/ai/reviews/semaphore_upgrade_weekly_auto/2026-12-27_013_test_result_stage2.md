# test_result: 2段目のansyでの確認(試験用のものを作って片付ける)

判定: 2026-12-27 / Tester。対象は計画008の「ansyの実機」の範囲(8節)と、実行記録012。

## 方法と境界

- DBに関わる事実(ユーザー・repository・テンプレート・トークンの中身、片付け後の件数)は、Yoshinobuの決定(2026-12-27)に従い、012にCoordinatorが読み取り専用で記した値を証拠にした。私はDBを開かず、sudoを使わず、ansyのSemaphoreのAPIも呼んでいない。「記録上PASS」は、記録の値が計画と合うことの判定であり、私が実測したものではない
- 私が実測したもの(1)`semaphore version` = `2.20.23-1d78fef-1794296285`、(2)`ls /run/` に `semaphore*` のファイルは無い、(3)`journalctl -u semaphore`(本日分)、(4)作業ツリーのコードを読み、`python3 roles/semaphore_upgrade/files/test_weekly.py ResourceTests` を実行(8件OK。sudo・実ホスト不使用)
- 注: `python3 -I -m unittest test_weekly...` はcwdを引かないのでImportErrorになる。試験の失敗ではなく起動方法の問題で、上のようにファイルを直接実行して通った

## 項目ごとの判定

### 1. 作られたものが計画どおりか: PASS(記録上。1点は記録に値が無く、コードの強制で補う)

| 見るもの | 012の値 | 計画 | 判定 |
|---|---|---|---|
| 専用ユーザー | `semaphore-upgrade-smoke`、admin=0 | 非admin(4節、9節) | 一致 |
| repository | `semaphore-upgrade-smoke-https`、`https://github.com/yoshi0808/homelab-ansible.git`、鍵は `type=none`(id 11) | 鍵なしHTTPS(4節) | 一致 |
| テンプレート | 95 `SAFE: Semaphore upgrade smoke`、`playbooks/semaphore_upgrade_smoke.yml`、surveyに `smoke_nonce` | playbookとsurvey(4節) | 一致 |
| トークン | `weekly-coordinator-ansy`、user 6、期限14:00 JST | 短い期限、専用ユーザーが持ち主(4節、9節) | 一致。コードは `--ttl 1h` で(`semaphore-upgrade-weekly.py` の `provision`)、13:00頃の発行と整合する |
| 専用ユーザーのproject権限 `task_runner` | 012の手順2に値の記載なし | `task_runner`(9節) | 記録に値が無い。`provision` は `member.get('role') == 'task_runner'` を要求し、rc=0で返ったので、通った事実はある。さらに、journalで専用ユーザーが `task_runner` として任意のtaskを起動できたことは確認できる。DBの値そのものは未確認 |

コード側の根拠: `provision` は、ユーザーの `admin` が `False` であること、repositoryのURLがcredential無しのGitHub HTTPSであること、鍵が `type=none` で1つだけであること、surveyが `smoke_nonce` の1つだけで `arguments == []` であることを `require` で強制している。トークンの持ち主も `/user` で `id` と `admin is False` を照らす。

### 2. 2回目のprovisionで使い回され、増えていないか: PASS(記録上)

012の手順4: 同じtemplate_id 95、ユーザー・repository・テンプレートは増えていない。コードは、同名が1つあれば `unique(..., optional=True)` で取り、あれば作らず中身だけ `require` で照らす(作る分岐は `None` のときのみ)。試験 `ResourceTests` 8件OK。journalにも、本日13:01の起動はtask 30の1件のみ(2回目のprovisionが重複したテンプレートを作った形跡は無い)

### 3. cleanupでトークンが失効し、ファイルが消えたか: PASS(ファイルは実測、失効は記録上)

- ファイル: 手順3・5・6でファイルが無くなったと記録。現在 `ls /run/` に `semaphore*` は無い(実測)
- 失効: 手順5で、DBの `user__token` から消えたと記録。コードは `DELETE /user/tokens/<token>` を呼び、`finally` でファイルを `unlink` する。ただし、手順6のcleanup後の失効はDBで読んだ記録が見当たらない(「片付けた」のみ)。手順7の後の最終状態が「トークンは試験前からの2本」なので、そこから失効が読める

### 4. task_runnerのトークンで試験用ジョブを起動でき、nonceが出たか: PASS(起動と成功は実測、nonceは記録上)

- journal(実測): 13:01:45 `Task added to queue` task_id=30 `SAFE: Semaphore upgrade smoke` username=`semaphore-upgrade-smoke` → starting → running → 13:01:48 `status=success`
- nonceが出力に出たことは012の記録(手順6)による。私は出力を読んでいない(taskの出力はAPIかDBが要る)

### 5. 終わったときの状態が試験前と同じか: FAIL ではないが、一部「未確認」(確認できた分は一致)

005の4節の値と012の3節の比較:

| 項目 | 005(試験前/終わり) | 012の終わり | 判定 |
|---|---|---|---|
| 版 | 2.20.23 | 2.20.23(`semaphore version` 実測も一致) | 一致 |
| テンプレート | 58 | 58 | 一致 |
| ユーザー | `semaphore-query`、`yoshi` | 同じ | 一致 |
| repository | `homelab-ansible` の1つ | 同じ | 一致 |
| トークン | 試験前からの2本 | 同じ | 一致 |
| 走行中のtask | 0 | 0 | 一致 |
| projectの `alert` | 0 | 0 | 一致 |
| `/run/` と `/etc/homelab-recovery/` のトークンファイル | 無い | `/run/` は実測で無い。`/etc/homelab-recovery/` は私はsudoなしでは見られないので記録のみ(012は `/run/` について書き、後者は触れていない) | 一部未確認 |
| schedule(24、active 0) | あり | 012に記載なし | 未確認 |
| environment(`default` の1つ) | あり | 012に記載なし | 未確認 |
| task件数(試験前9件) | あり | 012に記載なし。task 30が1件増えているはずで、DB上の履歴は9件のままではない | 未確認。差異が出る見込み。ただし走行中ではなく、履歴の1行 |

つまり、012が挙げた項目は005と一致するが、005が比べていたschedule・environment・task件数が012にない。件数の増分(task履歴1件)は、試験用ジョブの痕跡として予期できる差で、状態の悪化ではない。確認するなら、Coordinatorが読み取り専用でscheduleとenvironmentの件数を足せばよい

### 6. 1回目に止まった原因の説明がコードと矛盾しないか: PASS

012の1節の説明は、現状のコードと合う。

- `notification_check` は `alert = project.get('alert', False)` で、キーが無いときはfalse扱い。コメントに上流 `db/Project.go` の `omitempty` の理由が書いてある
- その後 `type(alert) in (int, bool) and alert == 0` で、キーがあるときは `False` / `0` だけを通す
- 試験 `test_notification_check_accepts_omitted_false_and_integer_zero`(キー無し、`False`、`0` を通す)と `..._rejects_enabled_and_invalid_values`(`True`、`1`、`-1`、`None`、文字列、リスト、辞書、`0.0` と、応答が `None`/配列/文字列の場合を止める)があり、説明と一致する。`ResourceTests` 8件の実行はOK
- 補足: `0.0`(float)は `type(alert) in (int, bool)` で弾かれる。これは試験が期待する止まり方と一致する
- 補足: 1回目の失敗の原因が上流のv2.20.23の `json:"alert,omitempty"` であることは、私は上流のソースを読んでいないので、012の主張として受け取った。ここで確認したのは「現状のコードと試験が、その説明と矛盾しない」まで

## 未実施・残るリスク

- DBの値は私は読んでいない(決定どおり)。012の記録の正しさはCoordinatorの読み取りに依存する
- nonceの出力、専用ユーザーのproject権限の値、schedule・environment・task件数の終了時の値は、私は確認していない
- quoryの段(専用ユーザー、確認ジョブ、登録鍵でのansyへの接続)と、版上げを伴う一連の流れは、今回の範囲外で未検証(012の4節と同じ)
- 通知: journalにSlack送信の痕跡は見ていないが、journalはSemaphore本体のログであり、通知の不送出を示す直接の証拠ではない。012の「`slack_alert: false` と `alert` 0で止まっている」は記録上の主張のまま

## 総合

項目1・2・3・4・6はPASS(DBに関わる分は記録上)。項目5は、記録された項目はすべて試験前と一致するが、schedule・environment・task件数は012に値が無く、未確認(task件数は1件増えている見込み)。FAILは無い。

---

Coordinator追記(2026-12-27): 項目5の未確認の3つ(schedule、environment、task件数)は、片付けのあとに読み取り専用で読み、012の3節に足した。schedule 24(active 0)、environment `default` の1つ、task 9件で、1段目の005の値と同じだった。
