"""Pattern summary and masked controller reports; collector remains observation only.

IPv4 masking deliberately also catches version-like dotted quads. Other secrets
are outside the accepted masking contract (requirement _001 §5 / _006 §4.4).
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import ipaddress
import json
from pathlib import PurePath
import re

_IPV4_RE = re.compile(r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)")
_JST = timezone(timedelta(hours=9))
_REPORT_NAME = re.compile(r"^\d{8}_\d{6}\+0900\.(?:txt|json)$")
_ISO_TIME = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
_SYSLOG_TIME = re.compile(
    r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+"
    r"\d{2}:\d{2}:\d{2}\s+(?:\[?[^\s:\[\]]+\]?\s+)?")
_PROGRAM = re.compile(r"^([^\s:\[\]]+)(?:\[\d+\]:?|:)\s*")
_CEF = re.compile(r"CEF:0\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|[^|]*\|(.*)")


def syslog_weekly_digest_redact_ipv4(text):
    """Mask the final formatted string, including labels and failure reasons."""
    return None if text is None else _IPV4_RE.sub("[ip-redacted]", str(text))


def _mask(text):
    return syslog_weekly_digest_redact_ipv4(text)


def _clamp(text, limit):
    limit = max(limit, 0)
    if len(text) <= limit:
        return text
    return text[:limit - 3] + "..." if limit >= 3 else text[:limit]


def _line_limit(data):
    limit = data["max_line_length"]
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise ValueError("invalid collector max_line_length")
    return limit


def _one_line(text):
    return " ".join(str(text).split())


def _date(text):
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("digest timestamp must include a timezone")
    return parsed.astimezone(_JST)


def _normalize_ipv6(match):
    token = match.group()
    try:
        ipaddress.IPv6Address(token.split("%", 1)[0])
    except ValueError:
        return token
    return "<ip>"


def syslog_weekly_digest_normalize(line, unit="", journal=False):
    """Return (program, message) before masking; retain short IDs such as VMID."""
    line = _one_line(line)
    if journal:
        # Journal messages have no syslog tag: the entire line is the body.
        program = unit.removeprefix("snap.").removesuffix(".service") if unit else "kernel"
        body = line
    else:
        line = _ISO_TIME.sub("", line, count=1).lstrip() if _ISO_TIME.match(line) else line
        line = _SYSLOG_TIME.sub("", line, count=1)
        cef = _CEF.search(line)
        if cef:
            program, body = cef[2] + "/" + cef[5], cef[6]
        else:
            match = _PROGRAM.match(line) or re.match(r"^(kernel)(?:\s+|$)", line)
            program, body = (match[1], line[match.end():]) if match else ("-", line)
    # Consume URLs before times/IPs/ports/IDs can change pieces of the URL.
    body = re.sub(r"https?://[^\s<>\"'`]+", "<url>", body)
    body = _ISO_TIME.sub("<time>", body)
    body = re.sub(r"\[\s*\d+\.\d+\s*\]", "<kernel-time>", body)
    body = re.sub(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b", "<time>", body)
    body = re.sub(r"\b(eventId|timestamp)=\S+", lambda m: m[1] + ("=<id>" if m[1] == "eventId" else "=<n>"), body)
    body = body.replace("[ip-redacted]", "<ip>")
    body = _IPV4_RE.sub("<ip>", body)
    # Bracketed IPv6 (including a numeric final hextet) must be consumed before
    # ports. Bare IPv6 is validated, so message colons stay intact.
    body = re.sub(r"(?<![\w:])[0-9a-fA-F]*:[0-9a-fA-F:]+(?:%[\w.-]+)?", _normalize_ipv6, body)
    body = re.sub(r":\d+\b", ":<port>", body)
    body = re.sub(r"\bport\s*:?\s*\d+\b", "port <port>", body, flags=re.IGNORECASE)
    body = re.sub(r"\bpid[= :]+\d+\b|\[\d+\]", "pid=<pid>", body, flags=re.IGNORECASE)
    body = re.sub(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b", "<id>", body)
    body = re.sub(r"\b\d{5,}\b", "<n>", body)
    body = re.sub(r"\b(?:0x[0-9a-fA-F]+|[0-9a-fA-F]{8,})\b", "<id>", body)
    return program, _one_line(body)


def syslog_weekly_digest_patterns(data):
    """Group raw host × program × normalized body, then sort deterministically."""
    counts = Counter()
    for entry in data["error_entries"].get("entries", []):
        program, message = syslog_weekly_digest_normalize(
            entry["line"], entry.get("unit", ""), entry.get("journal", False))
        counts[(entry["host"], program, message)] += 1
    return [dict(host=h, program=p, message=m, count=n)
            for (h, p, m), n in sorted(counts.items(), key=lambda item: (-item[1], *item[0]))]


def _series_lines(data):
    grouped = defaultdict(Counter)
    for row in data["series"].get("rows", []):
        level = "(no level)" if row["level"] == "(no level label)" else row["level"]
        grouped[(row["job"], row["host"])][level] += row["count"]
    return [_mask(f"{job}/{host}: " + " / ".join(
        f"{level} {count}" for level, count in sorted(levels.items())))
        for (job, host), levels in sorted(grouped.items())]


def _header(data, patterns):
    window = data["window"]
    entries = data["error_entries"]
    fetched = len(entries.get("entries", []))
    total = data["error_total"].get("count") if data["error_total"].get("ok") else "不明"
    lines = [f"対象期間: {window['since']} 〜 {window['until']} (JST、直近{window['days']}日)",
             f"error: 総数 {total} 行(Loki集計) / パターン {len(patterns)} (取得 {fetched} 件)"]
    if entries.get("hit_query_limit"):
        missing = max(total - fetched, 0) if isinstance(total, int) else "不明"
        lines.append(f"[上限到達] Lokiの総数{total}件のうち、取得できたのは新しい側から{fetched}件"
                     f"(取得上限{entries['query_limit']}件)。パターン集計とファイルはその{fetched}件だけが対象で、残り{missing}件は未取得。")
    else:
        lines.append("取得上限: 未到達")
    for section in ("series", "error_total", "error_entries"):
        if not data[section].get("ok"):
            reason = _clamp(_mask(_one_line(data[section].get("error") or "原因不明")), 500)
            lines.append(f"[取得失敗] {section}: {reason}")
    if not data.get("ok"):
        lines.append("[取得失敗] 一部のLoki問い合わせに失敗。取得できた分だけを掲載。")
    return [_mask(line) for line in lines]


def _report(data, reports_dir, retention_days):
    """Return only masked final text/JSON plus paths; do not write from a filter."""
    stamp = _date(data["window"]["until"]).strftime("%Y%m%d_%H%M%S%z")
    base = str(PurePath(reports_dir) / stamp)
    patterns = syslog_weekly_digest_patterns(data)
    max_line = _line_limit(data)
    lines = _header(data, patterns) + ["", "--- job×host×level 件数 ---"]
    lines += _series_lines(data) or ["(該当ログなし)" if data["series"].get("ok") else "[取得失敗] series"]
    lines += _series_notes(data)
    lines += ["", "--- error 全文(level=error、時刻順) ---"]
    error_lines = [
        _clamp(_mask(f"{entry['ts']} [{entry['job']}/{entry['host']}] {entry['line']}"), max_line)
        for entry in sorted(data["error_entries"].get("entries", []), key=lambda e: _date(e["ts"]))]
    lines += error_lines
    if not data["error_entries"].get("entries"):
        lines.append("0件" if data["error_entries"].get("ok") else "[取得失敗] error_entries")
    text = _mask("\n".join(lines)) + "\n"
    structured = _mask_fields(dict(
        window=data["window"],
        error_total=data["error_total"].get("count") if data["error_total"].get("ok") else None,
        fetched=len(error_lines), hit_query_limit=data["error_entries"].get("hit_query_limit", False),
        query_limit=data["error_entries"]["query_limit"], max_line_length=max_line,
        patterns=patterns, series=dict(data["series"], table=_series_lines(data)), lines=error_lines,
        ok=data.get("ok", False),
        errors={name: data[name].get("error") for name in ("series", "error_total", "error_entries")
                if not data[name].get("ok")}, text=text))
    return dict(txt_path=base + ".txt", json_path=base + ".json", text=text,
                json=json.dumps(structured, ensure_ascii=False, indent=2) + "\n",
                retention_days=retention_days, error="")


def _mask_fields(value):
    """Sanitize every string in the structured artifact, preserving native types."""
    if isinstance(value, dict):
        return {_mask(key): _mask_fields(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_fields(item) for item in value]
    return _mask(value) if isinstance(value, str) else value


def syslog_weekly_digest_report(data, reports_dir, retention_days):
    """A report error must reach Slack; mark it unwritable instead of raising."""
    try:
        return _report(data, reports_dir, retention_days)
    except Exception as error:
        # Notification is the exception boundary. Expose only the exception
        # type, since exception messages can contain unformatted raw inputs.
        reason = f"[整形失敗] 本文を組めなかった ({type(error).__name__})"
        try:
            stamp = _date(data["window"]["until"]).strftime("%Y%m%d_%H%M%S%z")
        except Exception:
            stamp = "[算出失敗]"
        base = str(PurePath(reports_dir) / stamp)
        return dict(txt_path=base + ".txt", json_path=base + ".json", text=reason + "\n",
                    json=json.dumps({"text": reason}, ensure_ascii=False) + "\n",
                    retention_days=retention_days, error=reason)


def _series_notes(data):
    series = data["series"]
    if series.get("truncated"):
        return [f"[TRUNCATED] seriesはcollectorの上限{series['limit']}件に到達。"
                f"全{series['total_count']}系列のうち{len(series.get('rows', []))}系列を取得。"]
    return []


def _fit_section(candidates, budget, note, code_block=False):
    """Fit a prefix and its exact omission note together; never omit silently."""
    cost = sum(len(line) + 1 for line in candidates)
    for shown in range(len(candidates), -1, -1):
        suffix = note(shown) if shown < len(candidates) else []
        fences = ["```"] if code_block and shown else []
        fence_cost = 2 * sum(len(line) + 1 for line in fences)
        if cost + fence_cost + sum(len(line) + 1 for line in suffix) <= budget:
            return fences + candidates[:shown] + fences + suffix
        if shown:
            cost -= len(candidates[shown - 1]) + 1
    raise ValueError("digest budget cannot fit required omission notes")


def _pattern_line(pattern, max_line, width):
    # Bound displayed labels too, so an unusually long host cannot displace
    # the program and normalized message. Grouping still uses the full labels.
    prefix = f" {pattern['count']:>{width}}  {_clamp(_mask(pattern['host']), max_line // 4)}  "
    prefix += _clamp(_mask(pattern['program']), max_line // 4) + "  "
    return _clamp(prefix + _clamp(_mask(pattern['message']), max_line - len(prefix)), max_line)


def _render_message(data, report, char_budget, storage_error, controller):
    """Reserve fixed text, then table rows, then patterns; display patterns first."""
    if report.get("error"):
        raise ValueError("report rendering failed")
    patterns = syslog_weekly_digest_patterns(data)
    header = _header(data, patterns)
    if storage_error:
        location = "[保存失敗] " + _clamp(_mask(_one_line(storage_error)), 500)
    else:
        location = f"{controller}:{report['txt_path']} ({report['retention_days']}日保存)"
    header += [_mask("全文: " + location), "", "--- error パターン(件数の多い順) ---"]
    width = max((len(str(p["count"])) for p in patterns), default=1)
    pattern_lines = [_pattern_line(p, _line_limit(data), width) for p in patterns]
    if not patterns:
        header.append("0件" if data["error_entries"].get("ok") else "[取得失敗] error_entries")
    middle = ["", "--- job×host×level 件数 ---"]
    table_lines = _series_lines(data)
    if not table_lines:
        middle.append("(該当ログなし)" if data["series"].get("ok") else "[取得失敗] series")
    footer = [_mask(line) for line in _series_notes(data)]

    def pattern_note(shown):
        missing = patterns[shown:]
        return [f"(残り {len(missing)} パターン({sum(p['count'] for p in missing)} 件)は予算に入らないため省略。全文はファイル参照)"]

    def table_note(shown):
        return [f"[TRUNCATED] job/host表は{len(table_lines)}行中{shown}行を表示。残りは予算に入らないため省略。"]

    fixed_cost = sum(len(line) + 1 for line in header + middle + footer)
    # At least the exact "all patterns omitted" note must survive even when
    # the table itself needs truncation. All other available space is table-first.
    pattern_reserve = sum(len(line) + 1 for line in pattern_note(0)) if patterns else 0
    table_output = _fit_section(table_lines, char_budget - fixed_cost - pattern_reserve, table_note)
    pattern_budget = char_budget - fixed_cost - sum(len(line) + 1 for line in table_output)
    pattern_output = _fit_section(pattern_lines, pattern_budget, pattern_note, code_block=True)
    message = _mask("\n".join(header + pattern_output + middle + table_output + footer))
    if len(message) > char_budget:
        raise ValueError("digest fixed content exceeds budget")
    return message


def _minimal_message(data, report, char_budget, storage_error, controller, reason):
    """Keep period, total and path, abbreviating values if fixed content is huge."""
    data = data if isinstance(data, dict) else {}
    report = report if isinstance(report, dict) else {}
    window = data.get("window") if isinstance(data.get("window"), dict) else {}
    total = data.get("error_total") if isinstance(data.get("error_total"), dict) else {}
    values = [f"{window.get('since', '?')} 〜 {window.get('until', '?')}",
              str(total.get("count", "不明")) if total.get("ok") else "不明",
              f"{controller}:{report.get('txt_path', '[算出失敗]')}"]
    values = [_mask(_one_line(value)) for value in values]
    labels = ["対象期間: ", "error: 総数 ", "全文: "]
    notice = f"[整形失敗] 本文を組めなかった ({reason})"
    if storage_error:
        notice += " [保存失敗]"
    if not data.get("ok", False):
        notice += " [取得失敗]"
    minimum = sum(map(len, labels)) + len(notice) + len(labels)
    # Below this literal minimum, preserving all required labels and enforcing
    # a custom budget are mathematically incompatible. Still return a notice.
    try:
        budget = max(int(char_budget), minimum)
    except (ValueError, TypeError, OverflowError):
        budget = minimum
    available = budget - minimum
    limits = [len(value) for value in values]
    while sum(limits) > available:
        index = max(range(len(limits)), key=limits.__getitem__)
        limits[index] -= min(limits[index], sum(limits) - available,
                             max(limits[index] - sorted(limits)[-2], 1))
    return "\n".join(label + _clamp(value, limit) for label, value, limit in zip(labels, values, limits)) + "\n" + notice


def syslog_weekly_digest_render_result(data, report, char_budget, storage_error="", controller="localhost"):
    """Return a masked final string AND failure state so tasks can notify then fail."""
    try:
        return dict(text=_render_message(data, report, char_budget, storage_error, controller), error="")
    except Exception as error:
        reason = type(error).__name__
        return dict(text=_minimal_message(data, report, char_budget, storage_error, controller, reason), error=reason)


def syslog_weekly_digest_render_message(data, report, char_budget, storage_error="", controller="localhost"):
    return syslog_weekly_digest_render_result(data, report, char_budget, storage_error, controller)["text"]


def syslog_weekly_digest_expired(files, until, retention_days):
    """Select regular report files by filename time, strictly older than cutoff."""
    cutoff = _date(until) - timedelta(days=retention_days)
    expired = []
    for item in files:
        path = item["path"]
        name = PurePath(path).name
        if not item.get("isreg") or item.get("islnk") or not _REPORT_NAME.fullmatch(name):
            continue
        try:
            stamp = datetime.strptime(name.rsplit(".", 1)[0], "%Y%m%d_%H%M%S%z")
        except ValueError:
            continue
        if stamp < cutoff:
            expired.append(path)
    return sorted(expired)


class FilterModule:
    def filters(self):
        return {name: value for name, value in globals().items()
                if name.startswith("syslog_weekly_digest_") and callable(value)}
