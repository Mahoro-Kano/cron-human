"""Natural-language explanations of cron schedules (English and Simplified Chinese)."""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from .parser import CronSchedule, Field, parse_cron

MONTHS_EN = ["", "January", "February", "March", "April", "May", "June", "July",
             "August", "September", "October", "November", "December"]
DOW_EN = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
DOW_ZH = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]

LANGS = ("en", "zh")


def _check_lang(lang: str) -> str:
    lang = (lang or "en").lower()
    if lang in ("zh", "zh-cn", "zh_cn", "cn", "chinese"):
        return "zh"
    if lang in ("en", "en-us", "english"):
        return "en"
    raise ValueError(f"unsupported language {lang!r}; use 'en' or 'zh'")


# --------------------------------------------------------------------------
# helpers on value sets
# --------------------------------------------------------------------------

def _runs(values: Sequence[int]) -> List[Tuple[int, int]]:
    vals = sorted(set(values))
    out: List[Tuple[int, int]] = []
    for v in vals:
        if out and v == out[-1][1] + 1:
            out[-1] = (out[-1][0], v)
        else:
            out.append((v, v))
    return out


def _step_of(values: Sequence[int], lo: int, hi: int) -> Optional[int]:
    """If values form lo, lo+n, lo+2n... covering up to hi (step pattern), return n."""
    vals = sorted(set(values))
    if len(vals) < 3 or vals[0] != lo:
        return None
    n = vals[1] - vals[0]
    if n <= 1:
        return None
    expected = list(range(lo, hi + 1, n))
    return n if expected == vals else None


def _join_en(items: List[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return items[0] + " and " + items[1]
    return ", ".join(items[:-1]) + " and " + items[-1]


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def _hm(h: int, m: int) -> str:
    return f"{h:02d}:{m:02d}"


# --------------------------------------------------------------------------
# English
# --------------------------------------------------------------------------

def _list_en(values: Sequence[int], fmt) -> str:
    parts = []
    for a, b in _runs(values):
        if a == b:
            parts.append(fmt(a))
        elif b == a + 1:
            parts.extend([fmt(a), fmt(b)])
        else:
            parts.append(f"{fmt(a)} through {fmt(b)}")
    return _join_en(parts)


def _time_en(s: CronSchedule) -> str:
    mins = sorted(s.minute.values)
    hours = sorted(s.hour.values)
    m_full = s.minute.full
    h_full = s.hour.full
    if m_full and h_full:
        return "Every minute"
    if m_full:
        return "Every minute during " + _list_en(hours, lambda h: f"{h:02d}:00-{h:02d}:59")
    if h_full:
        n = _step_of(mins, 0, 59)
        if n:
            return f"Every {n} minutes"
        if len(mins) == 1:
            if mins[0] == 0:
                return "Every hour, on the hour"
            return f"Every hour, at minute {mins[0]}"
        n2 = _step_of(mins, mins[0], 59)
        if n2:
            return f"Every {n2} minutes, starting at minute {mins[0]} of every hour"
        return "Every hour, at minutes " + _list_en(mins, str)
    # hours restricted
    n = _step_of(hours, 0, 23)
    if len(mins) == 1:
        m = mins[0]
        if n and m == 0:
            return "Every hour, on the hour" if n == 1 else f"Every {n} hours, on the hour"
        if n:
            return f"Every {n} hours, at minute {m}"
        if len(hours) == 1:
            return f"At {_hm(hours[0], m)}"
        return "At " + _list_en(hours, lambda h: _hm(h, m))
    if len(hours) == 1 and len(mins) > 1:
        h = hours[0]
        n_m = _step_of(mins, 0, 59)
        if n_m:
            return f"Every {n_m} minutes, between {_hm(h, 0)} and {_hm(h, 59)}"
        return f"At {_hm(h, 0)[:3]}" + _list_en(mins, lambda m: f"{m:02d}") + f" (hour {h:02d})"
    times = [_hm(h, m) for h in hours for m in mins]
    if len(times) <= 8:
        return "At " + _join_en(times)
    return ("At minutes " + _list_en(mins, str) + " past "
            + _list_en(hours, lambda h: f"{h:02d}") + " (hours)")


def _days_en(s: CronSchedule) -> str:
    dom_star = s.dom.raw.startswith("*")
    dow_star = s.dow.raw.startswith("*")
    dom_all = s.dom.full
    dow_all = s.dow.full
    parts: List[str] = []

    def dom_phrase() -> str:
        vals = sorted(s.dom.values)
        n = _step_of(vals, vals[0], 31) if vals else None
        if s.dom.raw.startswith("*/") and n:
            return f"every {n} days of the month"
        return "on day " + _list_en(vals, str) + " of the month"

    def dow_phrase() -> str:
        vals = sorted(s.dow.values)
        if vals == [1, 2, 3, 4, 5]:
            return "Monday through Friday"
        if vals == [0, 6]:
            return "weekends (Saturday and Sunday)"
        return "on " + _list_en(vals, lambda d: DOW_EN[d])

    if s.dom_dow_or:
        parts.append(dom_phrase() + " or " + dow_phrase())
    else:
        dom_restricted = not dom_star and not dom_all
        dow_restricted = not dow_star and not dow_all
        # '*/n' dom is star-prefixed: still describes a restriction
        if dom_star and not dom_all:
            dom_restricted = True
        if dow_star and not dow_all:
            dow_restricted = True
        if dom_restricted:
            parts.append(dom_phrase())
        if dow_restricted:
            parts.append(dow_phrase())
        if not dom_restricted and not dow_restricted:
            parts.append("every day")
    if not s.month.full:
        parts.append("in " + _list_en(sorted(s.month.values), lambda m: MONTHS_EN[m]))
    elif s.month.raw.startswith("*/"):
        pass
    return ", ".join(parts)


def explain_en(s: CronSchedule) -> str:
    if s.reboot:
        return "At system startup (every reboot)"
    t = _time_en(s)
    d = _days_en(s)
    months = sorted(s.month.values)
    doms = sorted(s.dom.values)
    if (not s.dom_dow_or and len(months) == 1 and not s.month.full and len(doms) == 1
            and (s.dow.raw.startswith("*") or s.dow.full) and d.startswith("on day ")):
        d = f"on {MONTHS_EN[months[0]]} {doms[0]}"
    if d == "every day" and t.startswith("Every "):
        d = ""
    text = t if not d else f"{t}, {d}"
    if s.macro:
        text += f" ({s.macro})"
    return text


# --------------------------------------------------------------------------
# Chinese
# --------------------------------------------------------------------------

def _list_zh(values: Sequence[int], fmt, sep: str = "、") -> str:
    parts = []
    for a, b in _runs(values):
        if a == b:
            parts.append(fmt(a))
        elif b == a + 1:
            parts.extend([fmt(a), fmt(b)])
        else:
            parts.append(f"{fmt(a)}至{fmt(b)}")
    return sep.join(parts)


def _time_zh(s: CronSchedule) -> str:
    mins = sorted(s.minute.values)
    hours = sorted(s.hour.values)
    m_full = s.minute.full
    h_full = s.hour.full
    if m_full and h_full:
        return "每分钟"
    if m_full:
        return "在 " + _list_zh(hours, lambda h: f"{h:02d}") + " 点这个小时内每分钟"
    if h_full:
        n = _step_of(mins, 0, 59)
        if n:
            return f"每 {n} 分钟"
        if len(mins) == 1:
            if mins[0] == 0:
                return "每小时整点"
            return f"每小时的第 {mins[0]} 分钟"
        n2 = _step_of(mins, mins[0], 59)
        if n2:
            return f"每小时从第 {mins[0]} 分钟起每 {n2} 分钟"
        return "每小时的第 " + _list_zh(mins, str) + " 分钟"
    n = _step_of(hours, 0, 23)
    if len(mins) == 1:
        m = mins[0]
        if n:
            base = "每小时" if n == 1 else f"每 {n} 小时"
            return base + ("整点" if m == 0 else f"的第 {m} 分钟")
        if len(hours) == 1:
            return _hm(hours[0], m)
        return "、".join(_hm(h, m) for h in hours)
    if len(hours) == 1:
        h = hours[0]
        n_m = _step_of(mins, 0, 59)
        if n_m:
            return f"{h:02d}:00 至 {h:02d}:59 之间每 {n_m} 分钟"
        return f"{h:02d} 点的第 " + _list_zh(mins, str) + " 分钟"
    times = [_hm(h, m) for h in hours for m in mins]
    if len(times) <= 8:
        return "、".join(times)
    return ("在 " + _list_zh(hours, lambda h: f"{h:02d}") + " 点的第 "
            + _list_zh(mins, str) + " 分钟")


def _days_zh(s: CronSchedule) -> str:
    dom_star = s.dom.raw.startswith("*")
    dow_star = s.dow.raw.startswith("*")

    def dom_phrase() -> str:
        vals = sorted(s.dom.values)
        n = _step_of(vals, vals[0], 31) if vals else None
        if s.dom.raw.startswith("*/") and n:
            return f"每月每隔 {n - 1} 天" if n > 1 else "每天"
        return "每月 " + _list_zh(vals, lambda d: f"{d} 日")

    def dow_phrase() -> str:
        vals = sorted(s.dow.values)
        if vals == [1, 2, 3, 4, 5]:
            return "每周一至周五"
        if vals == [0, 6]:
            return "每周末（周六和周日）"
        return "每" + _list_zh(vals, lambda d: DOW_ZH[d])

    parts: List[str] = []
    if s.dom_dow_or:
        parts.append(dom_phrase() + "，或" + dow_phrase())
    else:
        dom_restricted = (not dom_star and not s.dom.full) or (dom_star and not s.dom.full)
        dow_restricted = (not dow_star and not s.dow.full) or (dow_star and not s.dow.full)
        if dom_restricted:
            parts.append(dom_phrase())
        if dow_restricted:
            parts.append(dow_phrase())
        if not dom_restricted and not dow_restricted:
            parts.append("每天")
    if not s.month.full:
        parts.append("（仅限 " + _list_zh(sorted(s.month.values), lambda m: f"{m} 月") + "）")
    return "".join(parts)


def explain_zh(s: CronSchedule) -> str:
    if s.reboot:
        return "系统启动时执行（每次重启）"
    t = _time_zh(s)
    d = _days_zh(s)
    months = sorted(s.month.values)
    doms = sorted(s.dom.values)
    if (not s.dom_dow_or and len(months) == 1 and not s.month.full and len(doms) == 1
            and (s.dow.raw.startswith("*") or s.dow.full)):
        d = f"每年 {months[0]} 月 {doms[0]} 日"
    if d == "每天" and t.startswith("每"):
        d = ""
    text = f"{d} {t} 执行" if d else f"{t}执行" if t.startswith("每") else f"{t} 执行"
    if t.startswith("每") and d:
        text = f"{d}{t}执行" if d.endswith("）") is False else f"{d} {t} 执行"
    if s.macro:
        text += f"（{s.macro}）"
    return text


def explain(expr, lang: str = "en") -> str:
    """Explain a cron expression (string or parsed CronSchedule)."""
    lang = _check_lang(lang)
    s = expr if isinstance(expr, CronSchedule) else parse_cron(expr, allow_command=True)
    return explain_zh(s) if lang == "zh" else explain_en(s)
