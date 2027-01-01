# Ubuntu 4台への反映の結果

2027-01-01。OperatorがSemaphoreのテンプレート `SEMI-SAFE: Ubuntu sshd kex` を1台ずつ流した。どれも確かめを通り、確定した(`changed=5`)。

| 順 | ホスト | タスク | 結果 |
|---|---|---|---|
| 1 | ansy | 2525 | success |
| 2 | monnie | 2526 | success |
| 3 | authy | 2527 | success |
| 4 | quory | 2528 | success |

- authyは、反映のあとにFreeRADIUSの動作、ポートの待ち受け、設定の検査が正常だった(Operatorの確認)。
- 使っている端末から、quoryとansyにつながった(Yoshinobuの確認、13:30)。

この表は、監督者を通って届いたOperatorの報告による。
