#!/usr/bin/env bash
# scripts/oprc-submit.sh の回帰テスト。
#
# 見ているのは「登録できたときだけ通知文を出すか」と「登録の成否が曖昧な
# ときに黙って成功しないか」の2点である。本番の spool は append-only で削除
# 手段が無いため、**試験用の OPREQ を実際に登録しない。** client をスタブへ
# 差し替えて呼び出しを記録する。
set -uo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
target="$repo_root/scripts/oprc-submit.sh"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

fail=0
pass=0

# 形式契約(roles/operator_request_channel/files/oprc/ids.py)に適合する値。
VALID_ID='req-20260902T090000+0900-abcdef0123456789'

# --- スタブ ---------------------------------------------------------------
mkdir -p "$work/bin"
cat > "$work/bin/stub-client" <<'EOF'
#!/usr/bin/env bash
cat > /dev/null
echo "submit" >> "$STUB_LOG"
printf '%s' "${SUBMIT_OUT:-}"
exit "${SUBMIT_RC:-0}"
EOF
chmod +x "$work/bin/stub-client"

export OPRC_CLIENT="$work/bin/stub-client"
export STUB_LOG="$work/log"

good_payload="$work/payload.json"
printf '{"schema_version":1,"type":"OPREQ","purpose":"x"}' > "$good_payload"
good_notice="$work/notice.txt"
printf 'monnie の unpoller の設定を読んで確定してほしい。read-only のみ。\n' > "$good_notice"

run() {  # run <payload> <notice> ; 結果は rc / STUB_LOG / out / err
  : > "$STUB_LOG"
  "$target" "$1" "$2" > "$work/out" 2> "$work/err"
  rc=$?
}

check() {  # check <説明> <条件の真偽値>
  if [ "$2" = "0" ]; then
    pass=$((pass + 1))
  else
    echo "FAIL: $1"
    [ -s "$work/err" ] && sed 's/^/      stderr: /' "$work/err"
    fail=$((fail + 1))
  fi
}

# --- submit より前に落ちること -------------------------------------------

# 1. 要旨が空
printf '   \n\t\n' > "$work/empty-notice.txt"
run "$good_payload" "$work/empty-notice.txt"
[ "$rc" = "2" ] && ! grep -q submit "$STUB_LOG"; check "要旨が空: submit せず exit 2" $?

# 2. payload が JSON でない
printf 'not json' > "$work/bad.json"
run "$work/bad.json" "$good_notice"
[ "$rc" = "2" ] && ! grep -q submit "$STUB_LOG"; check "payload 不正: submit せず exit 2" $?

# --- submit 後の失敗を黙って成功にしないこと ------------------------------

# 3. submit 失敗なら通知文を出さない
SUBMIT_RC=1 SUBMIT_OUT='' run "$good_payload" "$good_notice"
[ "$rc" != "0" ] && grep -q submit "$STUB_LOG" && ! grep -q 'show-request' "$work/out"
check "submit 失敗: 通知文を出さない" $?

# 4〜9. 応答の request_id が契約に適合しないとき、通知文を出さず失敗する
#
# **末尾LFの1件は JSON escape のまま渡す。** 生LFを埋めると JSON 自体が壊れて
# json.load の失敗経路へ落ち、本体の `value != value.strip()` を一度も通らない
# (Python の `$` は末尾LFの手前で一致するため、この検査が無いと素通りする)。
# 生LF版は「応答がJSONとして読めない」経路として別に置く。
for bad in '{"conversation_id":"cnv-x"}' \
           '{"request_id":{"a":1}}' \
           '{"request_id":"req-20260902T090000+0900-abcdef0123456789\n"}' \
           '{"request_id":"req-20260902T090000+0900-abcdef0123456789 "}' \
           '{"request_id":"not-an-id"}' \
           '["req-20260902T090000+0900-abcdef0123456789"]'; do
  SUBMIT_RC=0 SUBMIT_OUT="$bad" run "$good_payload" "$good_notice"
  [ "$rc" != "0" ] && ! grep -q 'show-request' "$work/out" && grep -q '登録された可能性' "$work/err"
  check "request_id が契約に適合しない($bad): 通知文を出さず失敗" $?
done

# 10. 応答が JSON として読めない(本文に生LFが入る)
SUBMIT_RC=0 SUBMIT_OUT="$(printf '{"request_id":"%s\nEVIL"}' "$VALID_ID")" \
  run "$good_payload" "$good_notice"
[ "$rc" != "0" ] && ! grep -q 'show-request' "$work/out" && grep -q '登録された可能性' "$work/err"
check "応答が JSON として読めない: 通知文を出さず失敗" $?

# --- 正常系 ---------------------------------------------------------------

# 11. 登録し、request_id と要旨を載せた通知文を出す
SUBMIT_RC=0 SUBMIT_OUT="{\"request_id\":\"$VALID_ID\",\"conversation_id\":\"cnv-x\"}" \
  run "$good_payload" "$good_notice"
[ "$rc" = "0" ] \
  && grep -q submit "$STUB_LOG" \
  && grep -q "登録: $VALID_ID" "$work/out" \
  && grep -q '通知:' "$work/out" \
  && grep -q "request_id: $VALID_ID" "$work/out" \
  && grep -q 'unpoller' "$work/out" \
  && grep -q 'show-request' "$work/out"
check "正常系: 登録し、request_id と要旨を載せた通知文を出す" $?

echo "---"
echo "pass=$pass fail=$fail"
[ "$fail" = "0" ] || exit 1
python3 -m unittest discover -s "$repo_root/scripts/tests/oprc_submit" -p "test_*.py" -v
