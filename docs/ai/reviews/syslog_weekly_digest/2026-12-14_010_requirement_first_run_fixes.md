# Syslog Weekly Digest 初回実行(2026-12-14 09:00)を受けた4点の修正 — requirement

状態: Coordinator確定(2026-12-14、Yoshinobuの指示を計画とみなす)

前提: `c70a612`(requirement `_006`)の初回実行で、Yoshinobuが次の4点を指摘した。

## 1. 直すもの

| # | 現象 | 直し方 |
|---|---|---|
| R1 | quory の作業ツリーが汚れ、`worktree_sync` の `git pull` が止まった(09:01 #alerts)。`.gitignore` は `reports/**/*.json` を除外するが、全文 `.txt` は未追跡として残る | `.gitignore` に `reports/syslog-weekly-digest/` を足す(Coordinator が直接編集) |
| R2 | error 総数326件のうち、古い側から300件だけを取得した。いちばん新しい26件が抜けた | collector の `ERROR_QUERY_LIMIT` を 300 → 1000 へ上げ、`direction` を `backward` にする。超えたときは新しい側を残す。出力は従来どおり時刻順(古→新)に並べる。[上限到達] の文言は「新しい側から」とする。Slack の文字数予算は変えない |
| R3 | パターン行の URL が Slack で自動リンクになり、行が長く崩れる | ① 正規化で `https?://…` を `<url>` に置き換える(グループ化キーにも効く)。② Slack 本文ではパターン行をコードブロック(```)で囲む。省略注記はコードブロックの外に置く。フェンス2行の分を予算に含める。全文ファイル(`.txt` の error 全文)は生の行のまま |
| R4 | プログラム名が `-` になる。(a) monnie の行は journal から直接取り込んでおり、本文にタグが無い。プログラム名は stream ラベル `unit` にある。(b) ansy など rsyslog 経由の kernel 行は、タグにコロンが付かない(`kernel shpchp …`) | collector は entry に `unit`(ラベルがあれば文字列、無ければ空)と `journal`(stream に `filename` ラベルが無ければ真)を加える。filter は次の順で program を決める。journal の行は `unit` から、先頭の `snap.` と末尾の `.service` を外した名前にする。`unit` が無い journal の行は `kernel` とする。それ以外は従来のタグ解析に加え、行頭の `kernel`(コロンなし)を program `kernel` として認める |

## 2. 変えないもの

- Slack の文字数予算、1行300文字の上限、IPv4 マスク、84日保存、`--check` で書かないこと
- collector の fail-closed 検証(新しいフィールドは、ラベル値が文字列でなければ空として扱う。既存の malformed 判定は緩めない)
- Alloy / rsyslog の設定(本番の取り込みは変えない)

## 3. 受入条件

- AC1: `.gitignore` により `reports/syslog-weekly-digest/` 配下の `.txt` が未追跡に出ない(`git check-ignore` で確認)
- AC2: collector が `limit=1000`・`direction=backward` で問い合わせる。上限ちょうどの取得で `hit_query_limit` が真になる。出力の entries は時刻の昇順に並ぶ
- AC3: [上限到達] の文言が「新しい側から」になる
- AC4: URL を含む行が `<url>` に正規化され、URL だけが違う行は1パターンにまとまる
- AC5: Slack 本文でパターン行が ``` で囲まれ、省略注記はその外に出る。総文字数は予算以内。パターンが0件のときはフェンスを出さない
- AC6: journal の行で `unit=snap.canonical-livepatch.canonical-livepatchd.service` → program `canonical-livepatch.canonical-livepatchd`、`unit` 無し → `kernel`。rsyslog 経由の `kernel shpchp …` → program `kernel`、本文 `shpchp …`
- AC7: `scripts/tests/syslog_weekly_digest/run-tests.py` が全件通る。ansible-lint に新しい指摘が増えない

## 4. 残るリスク

- journal で `unit` を持たない行は kernel 以外にもありうる(例: unit 外のプロセス)。それも `kernel` と表示される。現状の monnie の error 行では kernel 以外に該当を確認していない(未確認)
