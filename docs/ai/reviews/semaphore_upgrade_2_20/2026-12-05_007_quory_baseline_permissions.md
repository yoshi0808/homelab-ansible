# quory の版上げ前の権限(R4、2026-12-05)

状態: 証拠(Yoshinobuが quory の Semaphore UI で確認し、スクリーンショットを会話へ貼付。Coordinatorが転記)。版上げ後にも同じ確認を行い、Tester が前後の一致を判定する(R6 の表)。

## project `homelab-ansible` のチーム

| ユーザー名 | project role |
|---|---|
| yoshi | Owner |
| codex-readonly | Guest |
| coordinator-readonly | Guest |
| semaphore-query | Guest |

## システムのユーザー(管理者フラグ)

| ユーザー名 | 管理者 | アラート | 外部 |
|---|---|---|---|
| yoshi | ✔ | ✔ | — |
| codex-readonly | — | — | — |
| coordinator-readonly | — | — | — |
| semaphore-query | — | — | — |

## token の持ち主

| token | 持ち主 | 根拠 |
|---|---|---|
| 照会用(`/etc/homelab-recovery/semaphore-query-token`) | semaphore-query(Guest、非管理者) | Yoshinobu の申告 |
| テンプレート同期用(`/etc/homelab-recovery/semaphore-templates-api-token`) | yoshi(Owner、管理者) | yoshi の API トークン一覧に `quory`(2026-08-04 作成、期限なし、Active)が1本だけある |

**テンプレート同期用 token は管理者の token である。** 2.20 の権限判定は管理者を絞らない(`_002` Major 2)ため、この token では R4 の可視性・変更拒否の検査は意味を持たない。同期の書き込みが 2.20 で通ることだけを確かめる対象になる(R3b)。
