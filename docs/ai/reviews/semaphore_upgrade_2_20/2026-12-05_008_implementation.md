# Semaphore rollback の SQLite WAL 混入修正

状態: Implementer 実装・ローカル自己検証完了(2026-12-05 JST)。AC5 の ansy 受入判定は Tester 待ち。

## 原因を確かめた手段と結果

対象は `roles/semaphore_upgrade/files/semaphore-upgrade-detached.py`。既存の `restore()` とロールバック失敗時の `pre_rollback_recovery` は、停止後に DB 本体だけを `shutil.copy2()` で上書きし、置換前の `-wal` / `-shm` を残していた。SQLite は読み取り時に本体より WAL のページを優先するため、旧 snapshot と新版の WAL が混在する。[SQLite の説明](https://www.sqlite.org/wal.html#how_wal_works)とも一致する。

Tester の推定を引き継ぐだけにせず、次のように確かめた。

1. `/tmp` に残されていた upstream checkout を **tag 指定の `git show v2.20.23:db/sql/migrations/v2.20.1.sql`** で確認した(tag commit `1d78fefe333f44e8f1709da44f7941834e104b2a`)。`access_key.task_id` / `expire_at` の追加と `access_key__task_id` の作成が存在する。
2. `/tmp` の合成 DB に旧 schema を作り、SQLite backup API で独立した snapshot を保存した。同じ migration の3文を別プロセスで実行し、列追加の後に checkpoint、索引追加・データ更新の後に `os._exit(0)` して WAL を残した。schema の表定義と索引定義を別ページに置くため、試験では page size 512 とダミーの表定義を使う。
3. WAL / SHM が存在し、WAL が非空であることを確認してから、修正前と同じ DB 本体だけの上書きを行った。新規接続の `PRAGMA integrity_check` が **`malformed database schema (access_key__task_id) - no such column: task_id`** で失敗した。観測された schema error と一致した。恒久試験は `test_sqlite_restore.py::test_old_copy_reproduces_observed_schema_error`。
4. 追加で接続寿命を確認した。`counts()` と `sqlite_backup()` の `with sqlite3.connect(...)` は接続を閉じない。旧実装で呼び出し後の DB / WAL / SHM の FD が `/proc/self/fd` に残ることを確認した。恒久試験では接続への強参照を保持して GC の影響を除き、関数終了後にも `execute('select 1')` が成功してしまうことを確認した。修正後は成功・例外の両経路で `ProgrammingError`(closed connection)となる。[Python の接続 context manager の説明](https://docs.python.org/3/library/sqlite3.html#how-to-use-the-connection-context-manager)も、接続を閉じないと明記している。

したがってコード上の原因は、**別世代の DB 本体と WAL を混ぜる復元**と、**detached 処理自身が接続を停止境界の先まで保持し得ること**である。サービス停止だけで WAL が必ず消えるとは扱えない。

この確認は合成 DB とローカル Python によるもの。ansy の実 DB / backup / WAL は読んでいない。実際の WAL のページ配置、残存した接続の持ち主、checkpoint の発生順序は未確認であり、上記の checkpoint 順序が実ホストでも起きたと断定しない。上流 binary による全 migration と HTTP 起動もここでは検証していない。

## 変更内容

- `counts()` と `sqlite_backup()` に `contextlib.closing` を使い、観測・backup の成功時と例外時に接続を閉じる。
- 共通の `restore_database()` を追加。snapshot を同じディレクトリの一時ファイルに全量コピーし、設定済み UID / GID / mode を適用してから、置換前の DB に属する WAL / SHM を除去し、`os.replace()` で DB を置換する。一時ファイルの準備失敗なら現 DB と sidecar を変えない。一時ファイルは例外時も掃除する。
- 手動ロールバック・版上げ失敗時の自動ロールバック(`restore()`)と、ロールバック失敗時の復旧(`pre_rollback_recovery`)の両方で共通処理を使う。呼び出しは既存の `stop()` 成功後だけで、停止確認に失敗した場合は sidecar を除去しない。
- 退避時刻の記録、復旧前の online backup、起動後の版・hash・件数・HTTP・journal・consumer query の照合は既存の経路を維持する。
- 追加試験: `roles/semaphore_upgrade/files/test_sqlite_restore.py`。

自分の変更は上記 Python 2ファイルと本記録のみ。Coordinator が変更した `defaults/main.yml` の対象版・sha256 は編集していない。既存の他者ファイルも編集していない。stage / commit / push は行っていない。

## ローカル試験

環境: Python 3.14.4 / SQLite 3.46.1。scratch は `/tmp/semaphore-rollback-investigation/` と各試験が作る `/tmp/semaphore-restore-*`。後者は試験終了時に削除する。サービス操作・起動後照合・通知をモックし、`run()` の予期しない呼び出しも例外にして実コマンドへの到達を防いだ。SQLite とその backup / schema / data / sidecar 操作は実処理である。

実行コマンド:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/semaphore_upgrade/files -p 'test_*.py' -v
git diff --check
```

結果: **22 tests、全件 PASS**(既存 `test_detach_boundary.py` 13件 + 追加9件)。`git diff --check` も PASS。

| 追加試験 | 確認した結果 |
|---|---|
| 旧方式の上書きによる対照 | 観測された索引・列の schema error が再現する |
| DB 置換と再実行 | stale WAL / SHM を消し、snapshot と同じ hash の DB を復元。snapshot は不変、UID / GID / mode 維持、integrity・schema・値が正しい。sidecar 不在でも再実行できる |
| 接続の寿命 | counts / backup の成功時、および query / backup 先 open の例外時も接続が閉じる |
| migration 後 rollback → 再 upgrade | 実際の `main()` から旧 schema へ戻り、再度 migration して新 schema へ進む |
| upgrade 失敗 | migration 後の失敗注入から、自動 rollback が旧 binary・旧 schema・旧 data を復元する |
| rollback 失敗 | 旧 DB 起動を模した検査後に旧側の WAL 書き込みと失敗を注入。復旧は元の新版 binary・schema・WAL 内の data を含む退避内容を復元する |
| migration のない往復 | 2.19.8 → 2.19.12 を模した同一 schema の upgrade → rollback が通る |
| stop 失敗 | DB 本体・WAL・SHM は変更せず、start に進まない |
| 一時ファイル準備失敗 | DB 本体・WAL・SHM は不変 |

修正が失敗を検出できることも確認した。HEAD の修正前 script を `/tmp/semaphore-rollback-investigation/before.py` に保存し、上表の接続寿命・migration 往復・upgrade 失敗・rollback 失敗の4試験へ差し替えて実行すると、**4件とも FAIL(エラー0件)**。同じ4件は修正後に PASS した。記録ログは scratch の `before-regressions.log` / `after-test.log`、独立した最小再現は `reproduce.py`。恒久試験には scratch のファイルや upstream checkout への依存はない。

実ホストへの Ansible / API / systemctl、Slack・メール送信は一切行っていない。Ansible の YAML fixture、実バイナリの server 起動、実機の health / journal / consumer identity は今回の自己検証には含まない。

## Tester が ansy で確かめる点

- 更新した detached script が配備される経路で `rollback=true rollback_to=2.19.12` を実行する。playbook の緑ではなく detached result の成功、版 / binary sha256、HTTP の安定、journal、DB integrity・件数、読み取り経路で判定する。
- 復帰した DB は退避時点の台帳である。復活した running 行があれば、既存の通知・preflight の案内に従って扱い、その後 2.20.23 へ再アップグレードする。これで AC5 を判定する。
- ロールバック前に WAL が存在する状態でも復元が通り、journal に上記 schema panic が出ないこと。起動後に新しく作られる WAL / SHM 自体は正常であり、単に存在することを失敗条件にしない。
- 手動 rollback / 再 upgrade の後も、既存の版・hash・件数・consumer query の機械照合が完了すること。自動 rollback と rollback 失敗時の復旧はローカルで実分岐を通したが、実際の systemd / HTTP での健全性は未確認として扱う。
- 通知抑止と inactive schedule の条件は requirement R3d に従う。今回の修正はその受入条件を変更しない。
