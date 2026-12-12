#!/usr/bin/env bash
# OPREQ を登録し、Operator へ送る通知文を出す。
#
# **登録は通知ではない。** Operator セッションは自動起動せず、起動するのは
# Yoshinobu である。気づかせるのはメッセージの送り手である Coordinator であり、
# その手段は Claude Code のセッション間メッセージである(agmsg は 2026-12-12 に
# 廃止した)。このスクリプトはメッセージを送れないため、登録に成功したら
# **送るべき通知文をそのまま出力する。** Coordinator はそれを Operator の
# セッションへ送り、送れないときは Yoshinobu に中継を頼む。Operator は起動時に
# `operator-channel list-pending` で未処理の依頼を見るため、通知が遅れても
# request は見つかる。それでも通知を省いてよい理由にはしない。
# 規範は docs/ai/roles/coordinator.md、経路は
# docs/ai/context/operations/operator-request-channel.md が正本。
#
# **登録は取り消せない**(spool は append-only で削除手段が無い)。したがって
# 事前に判定できるものは、すべて submit より前に落とす。
#
# Usage: scripts/oprc-submit.sh <payload.json> <notice.txt>
#
#   payload.json : operator-channel-client submit へ渡す OPREQ 本文
#   notice.txt   : 通知に載せる要旨。**本文は載せない**(メッセージは DLP を通らない)
#
# 環境変数(試験用):
#   OPRC_CLIENT         client の名前(既定 operator-channel-client、PATH解決)
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OPRC_CLIENT="${OPRC_CLIENT:-operator-channel-client}"

# request_id の形式契約は roles/operator_request_channel/files/oprc/ids.py が
# 正本である。ここへ正規表現を写さない。
OPRC_LIB="$repo_root/roles/operator_request_channel/files"

die() { echo "oprc-submit: $*" >&2; exit 2; }

payload="${1:-}"
notice="${2:-}"
[ -n "$payload" ] && [ -n "$notice" ] || die "Usage: oprc-submit.sh <payload.json> <notice.txt>"
[ -f "$payload" ] || die "payload が読めない: $payload"
[ -f "$notice" ] || die "要旨ファイルが読めない: $notice"

# --- submit より前に落とすもの -------------------------------------------
# 通知文を作れない状態、および登録後に id を検証できない状態で登録しない。

notice_body="$(cat "$notice")"
[ -n "$(printf '%s' "$notice_body" | tr -d '[:space:]')" ] || \
  die "要旨が空である。通知できない依頼を登録しない"

python3 "$repo_root/scripts/oprc-prepare.py" "$payload" || exit 2

# id の検証に使うライブラリを、登録より前に読めることを確かめる。読めない
# まま登録すると、返ってきた id を検証できず fail-closed にしかできない。
python3 -c "
import sys
sys.path.insert(0, '$OPRC_LIB')
from oprc import ids
ids.is_valid_request_id('x')
" 2>/dev/null || die "oprc.ids を読めない: $OPRC_LIB (id を検証できない状態で登録しない)"

# --- ここから先は本番の spool へ書く。登録は取り消せない。 ---------------
if ! response="$("$OPRC_CLIENT" submit < "$payload")"; then
  echo "oprc-submit: submit に失敗した。登録されていないので通知も要らない。" >&2
  exit 2
fi

# 応答が object であり、request_id が形式契約に適合する文字列であることまで
# 見る。truthy かどうかで通すと、dict や改行入りの文字列をそのまま id として
# 通知し、登録成功として報告してしまう。
request_id="$(printf '%s' "$response" | python3 -c "
import json, sys
sys.path.insert(0, '$OPRC_LIB')
from oprc import ids
try:
    doc = json.load(sys.stdin)
except Exception:
    print(''); raise SystemExit(0)
if not isinstance(doc, dict):
    print(''); raise SystemExit(0)
value = doc.get('request_id')
# 末尾改行だけは正規表現の \$ を素通りするため、明示的に落とす。
if not ids.is_valid_request_id(value) or value != value.strip():
    print(''); raise SystemExit(0)
print(value)
")"

if [ -z "$request_id" ]; then
  # 登録された可能性があるのに id を読めない・形式が契約に適合しない。
  # 黙って成功にしない。
  echo "oprc-submit: submit の応答から、契約に適合する request_id を読めなかった。" >&2
  echo "  応答: $response" >&2
  echo "  **登録された可能性がある。通知文は出していない。**" >&2
  echo "  operator-channel-client list / status で現物を確かめ、通知を手で送ること。" >&2
  exit 3
fi

body="OPREQ を1件登録しました。

request_id: ${request_id}

${notice_body}

本文は spool の request を show-request で読んでください(このメッセージは DLP を通らないため要旨と ID だけを載せています)。"

echo "登録: ${request_id}"
echo "通知: 次の文面を Operator のセッションへ送ること(送れないときは Yoshinobu に中継を頼む)"
echo "-----"
printf '%s\n' "$body"
echo "-----"
