# 残りの観測を閉じる(2026-12-05)

状態: クローズ記録(Coordinator)。Auditor の受入は `2026-10-05_006_audit.md` で済んでいる。

## 残っていた観測

自律復旧の Codex(sandbox 経由)が次に調査を走らせたとき、wrapper の `denied: investigation wrapper requires` が出ていないこと。受入は ansy での実測を根拠に済ませ、quory 上では未観測のまま `docs/ai/status.md` の Now に残していた。

## 2026-12-05 に確かめたこと

- Yoshinobu: 2026-10-05 の配備以降、この経路で問題は出ていない。
- `ssh quory-investigate journal-unit <unit> 24h 10000` で `recovery-io.service` / `recovery-probe.service` / `homelab-incident-investigate.service` を見たところ、`denied: investigation wrapper` は0件。ただし、同じ24時間に自律復旧の Codex が調査を走らせた形跡も見当たらない。dispatch の journal 窓は最大24時間で、それより前は見ていない。

## 判断

quory での陽性観測(調査が走り、denied が出なかった)は取れていない。配備から2か月、自律復旧の調査が問題として表に出たことはなく、受入は ansy の実測で済んでいる。**観測待ちとして Now に置き続けることをやめ、quory 上で未観測であることを残余として本記録に残す。** 次に自律復旧の調査が走って denied が出た場合は、新しい Incident として扱う。
