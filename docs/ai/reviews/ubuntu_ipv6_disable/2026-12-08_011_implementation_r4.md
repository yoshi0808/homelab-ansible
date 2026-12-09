# Ubuntu IPv6禁止 — 再試行の時間幅と異常記録への対応 r4

Implementer、2026-12-08。入力は `_010_diff_review_r3.md`、Coordinator判断、指摘3への追加回答、および `_012` のMinor対応依頼。**指摘1〜3と時計の巻き戻し補正の実装・ローカル自己検証を完了。最終49件成功。** `_009` は変更していない。実機受入は未判定。

## 現在の対応

| 指摘 | 状態 | 内容 |
|---|---|---|
| 1 時間的な広がり | 実装済み | 初回を含め5回、失敗後の間隔15秒・60秒・300秒・900秒。最終試行まで最短1275秒（21分15秒）を確保する。即時復旧・timer・resumeはcounterと次回予定時刻を共用し、予定前には設定を変えず回数も消費しない。 |
| 2 壊れた回数記録 | 実装済み | 明示retryに限って、workerを停止し、不正JSON/型/値/UTF-8の元bytesを `recovery-corrupt-<token>-<JST時刻>.json` に保存した後、新しい枠を作る。通常resume/recoverでは壊れた記録を上書きしない。pauseは壊れた記録でもworkerを止め、その後非ゼロで返す。 |
| 3 記録不能時の1回復元 | 実装済み | 追加回答で「適用したbootの中で1回は復元を試み、以後のbootでは明示retryを必要とする」が承認された。pendingにboot IDを保存し、書込不能時は/runの排他的な使用済み記録を確保してから一度restoreする。同bootの再実行は使用済み記録、別bootの再実行はpendingのboot IDで停止する。詳細と試験は末尾。 |

5回とした理由は、短い一時障害には15秒・1分の再試行を残し、networkd/udevの競合などが長引いても5分・15分後まで機会を残すため。恒久原因では有限回で停止する点を維持する。待ち時間はengine内でsleepせず、保存した次回時刻を各workerが検査する。15秒のservice再起動は予定時刻の確認だけであり、予定前のnetplan applyはしない。長いsleepでflockを保持しないため、pause/cancelを待ち時間の間ずっと妨げない。

試行前に次回予定も保存し、途中でworkerが止まった場合の次回が早まりすぎないようにする。通常の失敗/timeoutの場合は終了時点から間隔を取り直すため、90秒timeoutを繰り返した場合も直後に再試行を重ねない。予定時刻は永続的なepoch時刻であり、同bootのresumeも同じ予定を読む。これは時計の正しさを前提にする。追加回答後は、別bootでは明示retryによる新しい枠とbootの再承認を必要とする。

## 初回の変更範囲（指摘3への回答前）

- `roles/ubuntu_ipv6_disable/files/state.py`: backoff・予定前の非消費、次回時刻の検証、明示retryによる不正記録のbytes退避。
- `roles/ubuntu_ipv6_disable/README.md`: 5回/21分15秒の時間幅、壊れた記録のretry/pause手順。
- `roles/ubuntu_ipv6_disable/tests/test_engine.py`: 模擬時計、予定前の複数起動、21分以上後の成功、不正記録の明示retry。
- `roles/ubuntu_ipv6_disable/tests/test_transaction.py`: 別processが同じ模擬時計と予定を読む試験環境へ変更。停止上限の期待値を5回へ更新。
- 本記録。

## ローカル確認（指摘3への回答前の記録）

- engine試験12件: 成功。実際の待ち時間を使わず時計を進め、試行時刻が0/15/75/375/1275秒になること、予定前のrecover/resumeでは回数が増えないことを確認。
- transaction試験8件: 成功、78.266秒。以前の成功/失敗/rescue/rollback経路と、更新した有限回上限が/tmpのstubとproduction engineで成立。
- ansible-lint: 0 failure / 0 warning（依存pathspecのDeprecationWarningは別）。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v`: 既存40件を含む**42件成功**、88.808秒。指摘3の新しい経路は未実装・未検証であり、以前の「counterを書けなければ復元前に停止する」試験が現時点では残っている。
- syntax-check（`-i /dev/null`）成功、tester-gate検査成功（64 playbooks）、Python/YAML parse成功。

作業開始時と現在の `_009` のSHA-256は `067c4f3e4bf0cb6b4c00f128cf0d8c059f3df9a5990f931e80ece6f88cc29542`。実機へのAnsible/SSH/systemctl/sysctl/netplan apply、sudo、再起動、通知、stage/commit/pushは行っていない。検証は/tmp、decoy、stub/mock、隔離rootのnetplan getに限定する。

## 指摘3への追加回答後の実装

Coordinatorは、全永続領域が書けない状態をIPv6設定とは別の重大障害とし、**適用したboot内で一度は元へ戻ろうとすること**を契約とした。/runへのそのboot限りの記録を許容し、以後のbootでは明示retryを必要とする判断を受けた。以下はその仕様に基づく実装である。

- arm時、設定変更前にpendingへ現在のboot IDを保存する。`/run/ubuntu-ipv6-disable` を0700・実行identity所有で準備し、一時ファイルのwrite/flush/fsyncで利用可能なことも検査する。準備できなければtimerや設定変更へ進まない。
- 回数の保存がOSErrorで失敗した場合、同bootであることを確認し、`emergency-<token>.json` を/runへ `O_CREAT|O_EXCL|O_NOFOLLOW`・0600で作成する。復元より前に使用済み記録をflush/fsyncし、初回だけ元backupのrestoreを呼ぶ。既存のflockに加えて、排他的作成と使用済み記録で別processの重複を防ぐ。
- 成功・失敗のどちらも結果を/runとjournalへ残し、終了75で止まる。pendingは保持し、通常の復旧成功markerを作らない。別timerや別service、通常counterが再び書けるようになった場合でも、使用済み記録があればrecover/resumeは二度目を行わない。使用済み記録が途中までの不正JSONでも、存在だけで再実行を禁止する。
- 全永続領域が読取専用でもflockへ到達できるよう、既存のstate lockは読取専用で開く。初回arm時だけlockを新規作成する。counterに書けないことだけを理由に、lockをtruncateする段階で止まる経路を除いた。
- OS再起動で/runが消えても、pendingのboot IDが現在のbootと異なれば、通常recover/resumeは復元しない。追加回答の保証を守るため、緊急復元の実施有無にかかわらず、別bootへ残ったpendingは一律に明示retryを必要とする。boot ID欠落も同様に停止する。
- 明示retryは現在bootを再承認し、緊急記録が残っていれば永続履歴 `recovery-emergency-*` に保存してから解除する。pending更新・counter初期化・履歴保存ができなければ停止し、使用済み記録を先に消して再実行可能にすることはない。通常領域を修復した後、人が判断して新たな5回の枠で復旧を再開する。

verifyの観測へ `emergency_recovery` と `retry_required_after_boot` を追加した。緊急復元の `attempting` / `succeeded` / `failed`、boot ID、時刻、例外の型をconsole/JSONで読める。通常counterの内容が復元前のままでも、この別の状態を見落とさないようREADMEへ記した。/runまで利用できなくなる複合障害では一回性を記録できないため、追加の復元は行わずguest-exec/物理コンソールへ引き継ぐ。/runの利用可能性はarm前に確認している。

READMEには、緊急復元後のjournal/marker/IPv4確認、通常領域の障害原因の解消、明示retryによる復旧完了、中止時はpending/backup/使用済み記録を保持することを追記した。旧「再起動後は通常resume」の案内も、現在bootと別bootを区別する説明へ更新した。

## 追加回答後の変更ファイル

- `roles/ubuntu_ipv6_disable/files/state.py`: boot ID、/runの準備・排他的な緊急記録、1回のrestore、別bootのgate、明示retryによる再承認、読取専用lock、観測。
- role `README.md`: 承認仕様と緊急復元の診断/再開/中止、bootをまたぐ操作の説明。
- `tests/test_engine.py`: counter書込不能の既存caseを新仕様の「一度restoreして停止」へ更新。失敗時の再実行禁止、boot変更、明示retry、途中のclaim、lockの読取専用利用、runtime準備失敗を検証。
- `tests/test_guard.py`: 既存arm試験のboot IDとruntimeを/tmp fixtureへ向けた。
- `tests/test_transaction.py`: 実engineのcounter保存だけにOSErrorを注入し、別processからの再起動・別boot・明示retryを検証。既存timer喪失caseは同bootのfixtureとしてboot IDを明示した。
- 本記録。その他の文書/実装、`_009` は変更していない。

## 追加回答後のローカル検証

`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v`: **47件成功、107.227秒**。既存42件のcaseを維持し、counter書込不能caseの期待値を最新契約へ変更した。新規5件を加えて完走した。

個別検証ではengine16件、既存guard18件、transaction9件が成功した。追加の主な確認:

1. counterを書けなくてもrestoreが一度呼ばれ、その後のrecover/resumeでは追加実行しない。緊急restoreが失敗しても一回で止まる。
2. boot IDの変更と/run記録の消滅でOS再起動を模擬し、counterが古いままでも自動復旧しない。明示retry後には現在bootの承認が保存され、復旧を完了できる。
3. 使用済みclaimが途中まで書かれていた場合も再実行せず、明示retryではその元bytesを退避する。
4. lockの書込openを拒否するfixtureでも、既存lockへの読取openとflockで緊急経路へ到達する。runtime準備失敗はtimer予約/設定変更前に止まる。
5. Ansibleのtransaction/rescueと実engineを/tmpの別processで動かし、counter保存失敗→緊急restore成功→終了75、netplan呼出しは初回適用1回+緊急restore1回のみ、journal相当stderrとverify JSONの緊急状態を確認した。その後の同boot/別bootのrecover/resumeでも呼出しは増えず、明示retry後に通常復旧が完了した。

最終チェック: ansible-lintは0 failure / 0 warning（依存pathspecのDeprecationWarningは別）、syntax-check（`-i /dev/null`）成功、tester-gate検査成功（64 playbooks）、Python/YAML parse・行末空白検査成功。`_009`のSHA-256も上記の値から変わっていない。

実際の読取専用mountやOS再起動を行った試験ではない。OSError、boot ID fixture、/run相当ファイルの消滅、stubのsystemd unitを使う。PID1の終了75扱い、/runの実体と権限、実際のnetplanの復帰はsandboxで受入を確認する。全永続領域が書けない故障時に復元が成功することや、複合障害からの自動復帰までは保証していない。今回も実機操作・sudo・通知・Git更新は実施していない。

## 再レビューr4のMinor対応 — 時計の巻き戻し

入力は `_012_diff_review_r4.md` の残るMinor 1件（観点2）とCoordinatorの修正依頼。`recover()` で予定を日時へ変換する前に、保存された `next_attempt_at - now` と既存の最大間隔 `max(RECOVERY_DELAYS)`（900秒）を比較する。900秒を超えた場合は時計の巻き戻しとみなし、その回の予定を現在時刻へ丸め、追加待機をせず復元を試みる。journalへ `Recovery clock rollback detected; retrying now` を出す。

現在時刻へ丸める方式を選んだ理由は、巻き戻しの検出後にさらに900秒待つ必要をなくし、通常の試行前保存へ処理を一本化するため。予定の再保存だけに失敗して待機を繰り返す経路も追加しない。実行へ進むと既存の試行前counter保存で次の予定を記録し、以後は通常のbackoffを使う。900秒以下の予定前起動では従来どおり回数を消費せず待つ。上限・paused・boot ID・緊急復元の一回性の検査は、今回の丸めより先に成立させる。

READMEには「予定は壁時計に依存し、残り900秒超を巻き戻しとみなして現在時刻へ丸め、その回を直ちに試みる」と一文追加した。今回変更したファイルはroleの `files/state.py`、`tests/test_engine.py`、`README.md` と本記録のみ。

追加試験は2件:

1. 一度復元が失敗して予定が保存された後に、模擬時計を1時間戻す。次の呼出しが追加待機せず復元を行い、attempts=2・pending消滅・復元呼出し合計2回になることと、journalの補正メッセージを確認する。
2. 残りがちょうど900秒なら復元せず回数も維持することを確認した後、予定を巨大な有限値（`1e300`）へ変える。日時変換で例外にならず現在へ丸めて復元することを確認する。

`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v`: **既存47件と上記2件の全49件成功、107.317秒**。ansible-lintは0 failure / 0 warning（依存pathspecのDeprecationWarningは別）、syntax-checkとtester-gate検査（64 playbooks）、Python/YAML parse・行末空白検査も成功。`_009`のハッシュ不変も確認した。実際のホストの時計・chrony・ネットワーク、sudo、通知、stage/commit/pushには触れていない。
