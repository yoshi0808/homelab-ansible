# ansyでの確認: 本物のGitHubでの探索(2026-12-27)

Coordinatorが、ansyから公開のGitHub APIへ読むだけでつないで確かめた。版上げはしていない。

## 1. task 2435 が止まった理由

- `https://api.github.com/repos/semaphoreui/semaphore/releases?per_page=100&page=1` は100件を返した。Linkヘッダーの `next` は `https://api.github.com/repositories/23267883/releases?per_page=100&page=2` だった。旧コードは `next` のpathが最初と同じであることを求めていたので、必ず止まる。
- 全3ページで275件ある。stableなtagのうち `v2.0` の1件だけが X.Y.Z の形でなく、旧 `select_release` はこのtagで止まる。重複したtagは無い。
- 各releaseの `url` は `https://api.github.com/repos/semaphoreui/semaphore/releases/<id>` の形である。
- `v2.20.26` の asset `semaphore_community_2.20.26_linux_amd64.deb` は1つで、`digest` は `sha256:` の形である。`browser_download_url` は302で `release-assets.githubusercontent.com` へ移る。
- task 2435 は、`discover` の前にある helperの配置と、両ホストの `collect` を通っている。ansyの `/var/lib/semaphore-upgrade/state.json` は、19:44にこのtaskが作った(`schema` 1、`host` ansy、`excluded` と `passed` は空)。

## 2. 直したhelperで通した結果

作業ツリーの `semaphore-upgrade-weekly.py discover` を、yoshiで直接流した。入力は次のとおりである。

- ansy: 実際の版(2.20.23)、binaryのhash、空の台帳
- quory: 版2.20.23、空の台帳

| 確かめたこと | 結果 |
|---|---|
| 3ページを読む、2.20.26を選ぶ、debを取る、digestを照らす、展開する、binaryのhashを取る | rc=0、`status` は `candidate`、`version` は `2.20.26`。約5秒 |
| 失敗したときの出力(quoryの版を3.0.0にして、majorを食い違わせた) | `{"status": "failed", "summary": "weekly discovery failed", "stage": "select"}`、rc=1 |

試験用の入力ファイルは消した。

## 3. ansyでは確かめていないこと

実装記録030の4節の一覧のうち、quoryでしか分からないもの。差分レビュー031で足した次の2つも含む。

- 認証なしのAPIの回数制限(403 / 429)
- 公開releaseの `digest` が無くなる場合。選ぶ段で止まる

次にansyだけの週次版上げをquoryから流すと、確かめられるものがある。

- 探索から、ansyでの版上げ、台帳への記録、`verify-result` までのつながり
- 新しい版(2.20.26)での `semaphore version` の出力、CLIでのトークン作成、journalの目印
