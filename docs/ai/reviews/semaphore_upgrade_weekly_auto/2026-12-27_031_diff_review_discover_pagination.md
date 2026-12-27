# 差分レビュー 031: discover pagination・2部tag・失敗stage

2026-12-27 / Reviewer。対象は未commit差分(semaphore-upgrade-weekly.py、tasks/discover.yml、test_weekly.py、新規test_discover_pagination.py)と実装記録030。ファイルはこの記録以外変更していない。実ホスト・外部ネットワーク・sudoは使っていない。

## Code Review: semaphore_upgrade_weekly discover

### Summary
paginationの受理条件は旧版より狭いまま、数値ID形式のnextだけを追加しており、別repo・別hostのページが混ざる経路は見つからなかった。2部tagは比較専用で、最大候補になれば停止する。失敗stageは固定語のみ。blockingは無い。

### Critical Issues
| # | File | Line | Issue | Severity |
|---|---|---|---|---|
| (なし) | | | | |

### Suggestions
| # | File | Line | Suggestion | Category |
|---|---|---|---|---|
| 1 | tasks/discover.yml | rescueのdebug | helper実行前の失敗(deploy_pair/collect等)でも`default('input')`により`stage=input`と表示され、helperのinput段と区別できない。表示が誤誘導になる。helper由来でないときは別の固定語(例: not_run)にする | Minor |
| 2 | semaphore-upgrade-weekly.py | select_release | `v2.0`と`v2.0.0`が共存すると`versions[value]`が後勝ちで上書きされる。two_partに入るため最大候補になれば止まる(fail-closed)ので実害なし。ただし意図(共存許可)と挙動が一致しているか、コメントか試験で固定するとよい | Suggestion |
| 3 | all_releases | ループ | ページ上限は100だが、全体の時間上限が無い(1要求30秒×100)。実運用は3ページで問題なし。Semaphore側のtask timeoutに依存する旨を認識しておく | Suggestion |
| 4 | all_releases | repository_id | 数値IDは「ページ間で一定」しか拘束せず、正規repoとの結びつきは各行のurl接頭辞に依る。api.github.comを信頼する前提では十分。ただしページが空`[]`なら行検査が働かないので、空ページ+next連鎖(試験にある)は100ページ停止だけが守りになる | Suggestion |
| 5 | test_discover_pagination.py | - | releases_url(base)自体が不正な場合(別host・query付き)の拒否試験が無い。コードは拒否するが未固定 | Suggestion |

### 確認した範囲(What Looks Good)
- base: https・api.github.com・正規path・query/fragmentなしを入口で要求。nextはscheme/host完全一致(userinfo・portは`netloc`比較で排除)、fragment禁止、pathは正規baseまたは`/repositories/<数字>/releases`。数値IDは初出で固定。queryは`parse_qs`が`{per_page:[100], page:[len(seen)+1]}`と完全一致(重複・余計なキー・飛ばし・逆戻りを拒否)。循環検出と100ページ上限、1ページ100件超の拒否、各行urlが正規repoのAPI接頭辞であること。page 2正規path→page 3数値のような混在は許されるが、どれも上記条件を満たす必要があり問題ない。
- 2部tag: 正規表現`v数字.数字(.数字)?`のみ許可、v無し・4部・suffixは停止。2部は`.0`補完して比較・major集計に使い、選択時に`two_part`なら停止。3部の古い版へのフォールバックは無い。draft/prereleaseは従来どおり除外。valid_version(3部)で`version_tuple`を通すため旧検査と同等。
- 失敗出力: discoverのみ`{"status","summary","stage"}`の1行。stageは`stage()`が渡す固定リテラルだけで、例外文・URL・応答は出さない。rescueは`regex_findall`の許可リスト(11語)で抽出し、それ以外は表示されない。Link/応答由来の文字列がstageへ入る経路は無い。他コマンド・prepare-onlyの出力形式は不変。
- 既存の守り(版下げ拒否、asset URL完全一致、digest `sha256:`形式、public_requestのproxy無し・redirect拒否・256MiB上限、download後のSHA256照合、deb抽出、binary symlink拒否、台帳再利用)は差分で変更されていない。
- ローカルunittest全体を実行: 118件、OK(skip 1、root専用の台帳試験)。試験はCoordinator実測の形(3ページ275件、数値ID next/last、v2.0、release-assets側の最終URL)を再現しており、本物の形を表している。不正next9種、別repo行、100ページ停止、各stageへの失敗注入(秘密値・URLがstdout/stderrに出ない)、実Ansible rescueの局所実行まである。

### 030「外部応答・照合の棚卸し」の漏れ
大きな漏れは無い。小さく追記するなら次の2点。
- GitHub未認証APIのレート制限(403/429)。discoverでは`release_page`段で止まるが、quoryと同じ送信元で複数job並走した場合の影響が行として立っていない(「API制限はquory固有」の一言のみ)。
- 公開releaseの`digest`フィールドが将来nullになる/消える場合(select段のdigest拒否)。現行の2.20.26では有る(実測済み)が、契約として外部依存である。

### 未確認
本物のGitHubへの新helper実行はCoordinatorの報告に依る(私は再実行していない)。Ansible本体の実機(Semaphore)上でのrescue表示は未確認。

### Verdict
**Approve**(blockingなし。Suggestion/Minorは任意)
