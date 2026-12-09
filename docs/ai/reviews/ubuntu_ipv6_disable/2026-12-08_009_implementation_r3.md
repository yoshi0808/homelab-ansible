# Ubuntu IPv6禁止 — 実機受入前の補足修正 r3

Implementer、2026-12-08。入力は `_008_diff_review_r2.md` と今回の依頼。Minor A / Suggestion Bを対応し、Suggestion Cは指示どおり変更しない。`_007`へは追記していない。実機受入の成否は未判定。

## 対応

| 指摘 | 対応 | 判断・実装 |
|---|---|---|
| Minor A 無制限の復旧 | **修正** | 同じtokenについて初回を含め3回まで。最初の一時失敗に加え、2回の再試行を許し、恒久原因でnetplanを繰り返し適用し続けない上限とした。timerと即時復旧/resumeはflockと同じ永続counterを共用する。上限到達時はexhausted markerとpendingを保持し、journalへ停止理由を出し、終了75と `RestartPreventExitStatus=75` で停止する。 |
| Suggestion B 同時実行 | **文書化** | READMEに、同じホストへのAnsible実行はapply / verify / rollbackを含め同時に1つだけ、別端末・別制御ノードから重ねないことを明記。手動pause/retryの前にはplaybookの実行を終了する。Ansibleの終了だけでは独立serviceは止まらないことも明記。 |
| Suggestion C SSH timeout | **変更しない** | 今回の明示指示どおり。controllerのtimeoutと、最終的なtimer復旧へ任せる安全側の経路は維持する。上限はtimer/即時復旧のどちらにも適用される。 |

回数は `/var/lib/ubuntu-ipv6-disable/recovery-<token>.json` へ、設定復元を始める前にatomicに保存する。プロセスが途中で中断されても、その回は消費済みになる。最終回で中断された場合も、次のworkerはcounterを検査して追加のnetplan applyを行わない。counterを保存できない場合は設定を変える前に終了75で止まる。markerはroot専用0600で、token、status、attempts、limit、JST更新日時、該当すれば例外の型を持ち、netplan原文は含まない。

復旧失敗が3回に達すると `status=exhausted`、`attempts=3` を残す。journalのメッセージは `Recovery halted: exhausted; attempts=3/3; ... pending retained`。timerの停止も試みるが、停止に失敗したり別workerが待機していても、共通counterにより復元処理へ入らない。verifyの観測にも `before.recovery` / `after.recovery` として状態を含めるため、後から制御ノードへ同じ状態をJSON保存できる。成功markerやpending削除によって停止を成功に見せることはしない。

`StartLimitIntervalSec=0` はservice起動間隔の制限としては残すが、復元の回数上限はそれに依存せずengineで判定する。上限・paused状態では通常のresumeやplaybookのrollbackも回数をリセットしない。

手動操作はroot helperの次の2つに限定して追加した。どちらも通常のapply/verify/check経路からは自動実行しない。

- **pause**: flockで進行中の処理を待ち、先にpaused markerを保存してから、該当tokenのdeadman timer、deadman service、retry serviceを停止する。待機中のworkerがあってもpausedを見て設定を変えずに止まる。pending/backupは保持する。
- **retry**: pausedまたは上限到達状態についてだけ、人が原因と現状を確認して明示的に実行する。既存workerを停止し、元の状態を `recovery-history-<token>-<JST時刻>.json` へ保存してから新たな3回の枠を与え、resumeする。

READMEには、走行中の復旧を止めるrootコマンド（tokenはpendingから自動取得）、journal/marker/現設定の確認、確認後だけのretry、中止する場合はpaused・pending保持のまま担当者へ引き継いで次ホストへ進まない手順を記載した。上限解除のために回数ファイルやpendingを手で消す操作は採用しない。PID1不在時の既存の復元手順についても、通常起動後にresumeでよい場合と明示retryが必要な場合を区別した。

## 今回変更したファイル

- `roles/ubuntu_ipv6_disable/files/state.py`: 永続counter、停止marker・終了75、pause/retry、観測への状態追加。
- `roles/ubuntu_ipv6_disable/README.md`: 再試行上限、停止/確認/再開/中止の手順、同一ホストの同時実行制約。
- `roles/ubuntu_ipv6_disable/tests/test_engine.py`: 上限、上限の暗黙リセット拒否、明示retry、pause、counter書込失敗を追加。
- `roles/ubuntu_ipv6_disable/tests/test_transaction.py`: 終了75による再起動抑止をstubで再現し、恒久エラーの実行経路とreportを検証。
- 本記録。

他の既存ファイル・案件記録は変更していない。`_007`のSHA-256は着手時・終了時とも `1ba172d4c0ed42efbae32c48631ec022195e6683c6459375b5b87206437ad4f2`。

## ローカル検証

`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/ubuntu_ipv6_disable/tests -v`: **40件成功**、88.459秒。既存36件と追加4件を完走した。

追加した試験の要点:

1. engineを/tmpへ向け、恒久的なnetplan失敗を注入する。復旧3回で停止、pending保持、復旧成功markerなし、通常resume/recoverを繰り返しても追加適用なしを確認する。原因除去後の明示retryで履歴保存・枠の更新・復旧成功まで通す。
2. pauseが3つの対象unitを停止し、queued recover / resumeも設定を変えず停止することを、実際のCLI/flock経路と外部効果のmockで確認する。
3. counterの保存が失敗すると、復元処理を呼ぶ前に停止することを確認する。
4. production engineとAnsibleのtransaction/rescueを/tmpのstubで実走し、恒久エラーの復旧serviceが3回目に終了75になることを確認する。stderr（journal相当）に停止理由、markerにexhausted、pending保持、初回適用1回+復旧3回だけのnetplan呼出しを確認する。追加resume/recoverでも回数は増えず、その後のverifyのJSONにもexhaustedが残ることを確認する。stub自体の安全上限5回より前にengineの上限で止まっている。

追加チェック:

- `PYTHONDONTWRITEBYTECODE=1 ansible-lint --offline roles/ubuntu_ipv6_disable/tasks/*.yml playbooks/ubuntu_ipv6_disable.yml`: 0 failure / 0 warning（依存pathspecのDeprecationWarningは別）。
- `PYTHONDONTWRITEBYTECODE=1 ansible-playbook playbooks/ubuntu_ipv6_disable.yml --syntax-check -i /dev/null`: 成功。
- `bash scripts/check-tester-gate.sh`: 成功、64 playbooks。
- 対象Python/YAMLのparse、行末空白、`_007`のハッシュ不変を最終確認。

実ホストへのAnsible/SSH/systemctl/sysctl/netplan apply、sudo、再起動、通知は行っていない。検証は/tmpのfixture、decoy、mock/stub、隔離rootへのnetplan getに限定した。stage/commit/push等のGit更新も行っていない。

## 実機受入への追加引継ぎ

sandboxで、復旧serviceに `RestartPreventExitStatus=75` が反映されること、永久エラー注入時に3回で止まりそれ以降IPv4の瞬断が増えないこと、marker/journal/verify JSON、pauseによるunit停止、原因除去後の明示retryを確認する。pauseは進行中の処理のflockを待つため、netplan applyの最大90秒などを待つ場合がある。PID1のproperty解釈、実際の停止・待機時間、SSH経路の成立はローカルstub試験では未確認である。既存のAC1〜AC5とSuggestion Cの実機確認事項はそのまま残る。
