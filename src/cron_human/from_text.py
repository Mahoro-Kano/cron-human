"""Convert common English / Simplified Chinese schedule descriptions to cron."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .explain import explain


class FromTextError(ValueError):
    """Raised when a natural-language description cannot be understood."""


@dataclass
class Conversion:
    input: str
    cron: str
    explanation_en: str
    explanation_zh: str
    confidence: float
    pattern: str

    def to_dict(self, lang: str = "en") -> dict:
        return {
            "input": self.input,
            "cron": self.cron,
            "explanation": self.explanation_zh if lang == "zh" else self.explanation_en,
            "explanation_en": self.explanation_en,
            "explanation_zh": self.explanation_zh,
            "confidence": self.confidence,
            "pattern": self.pattern,
        }


_EN_NUM = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
    "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45, "sixty": 60,
    "a": 1, "an": 1,
}
_ZH_NUM = {"零": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
           "七": 7, "八": 8, "九": 9, "十": 10}

_DOW_EN = {
    "sunday": 0, "sun": 0, "monday": 1, "mon": 1, "tuesday": 2, "tue": 2, "tues": 2,
    "wednesday": 3, "wed": 3, "thursday": 4, "thu": 4, "thur": 4, "thurs": 4,
    "friday": 5, "fri": 5, "saturday": 6, "sat": 6,
}
_DOW_ZH = {"日": 0, "天": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}
_MONTHS_EN = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
              "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
              "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9, "october": 10,
              "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12}


def _zh_num(s: str) -> Optional[int]:
    if s.isdigit():
        return int(s)
    if s in _ZH_NUM:
        return _ZH_NUM[s]
    m = re.fullmatch(r"([二三四五六七八九])?十([一二三四五六七八九])?", s)
    if m:
        tens = _ZH_NUM[m.group(1)] if m.group(1) else 1
        ones = _ZH_NUM[m.group(2)] if m.group(2) else 0
        return tens * 10 + ones
    return None


def _num(s: Optional[str]) -> Optional[int]:
    if s is None:
        return None
    s = s.strip().lower()
    if s.isdigit():
        return int(s)
    if s in _EN_NUM:
        return _EN_NUM[s]
    return _zh_num(s)


_FULLWIDTH = {ord("０") + i: ord("0") + i for i in range(10)}
_FULLWIDTH.update({ord("："): ":", ord("，"): ",", ord("、"): ",", ord("　"): " "})


def normalize(text: str) -> str:
    s = text.translate(_FULLWIDTH).strip().lower()
    s = s.replace("星期", "周").replace("礼拜", "周")
    s = re.sub(r"\s+", " ", s)
    s = s.rstrip(".。!！")
    return s


# --------------------------------------------------------------------------
# time parsing
# --------------------------------------------------------------------------

_ZH_PERIODS_AM = ("凌晨", "早上", "早晨", "上午", "清晨")
_ZH_PERIODS_PM = ("下午", "晚上", "傍晚")

_TIME_TOKEN = (
    r"(?:(?P<per>凌晨|早上|早晨|上午|清晨|中午|下午|晚上|傍晚)\s*)?"
    r"(?:(?P<h>\d{1,2}|[零一两二三四五六七八九十]{1,3})\s*(?:[:点时]\s*"
    r"(?:(?P<m>\d{1,2}|[零一两二三四五六七八九十]{1,3}|半)\s*分?)?)?"
    r"|(?P<word>午夜|半夜|noon|midnight))"
)


def _parse_time_zh(s: str) -> Optional[Tuple[int, int]]:
    s = s.strip()
    if not s:
        return None
    if s in ("午夜", "半夜"):
        return (0, 0)
    m = re.fullmatch(
        r"(?:(凌晨|早上|早晨|上午|清晨|中午|下午|晚上|傍晚))?\s*"
        r"(\d{1,2}|[零一两二三四五六七八九十]{1,3})\s*(?:[:点时]\s*"
        r"(\d{1,2}|[零一两二三四五六七八九十]{1,3}|半)?\s*分?)?",
        s,
    )
    if not m:
        return None
    per, hs, ms = m.group(1), m.group(2), m.group(3)
    h = _zh_num(hs)
    if h is None:
        return None
    if ms is None or ms == "":
        minute = 0
        # "9点" requires 点/时 or colon or a period; bare number without marker is ambiguous
        if not re.search(r"[:点时]", s) and per is None:
            return None
    elif ms == "半":
        minute = 30
    else:
        minute = _zh_num(ms)
        if minute is None:
            return None
    if per in _ZH_PERIODS_PM and h < 12:
        h += 12
    elif per == "中午" and h < 11:
        h += 12
    elif per in ("凌晨",) and h == 12:
        h = 0
    elif per in ("上午", "早上", "早晨", "清晨") and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= minute <= 59):
        return None
    return (h, minute)


def _parse_time_en(s: str) -> Optional[Tuple[int, int]]:
    s = s.strip()
    if s in ("midnight",):
        return (0, 0)
    if s in ("noon", "midday"):
        return (12, 0)
    m = re.fullmatch(
        r"(?:(?P<pre>noon|midnight)\s+)?"
        r"(?P<h>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
        r"(?:[:.](?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?",
        s,
    )
    if not m:
        return None
    h = _num(m.group("h"))
    minute = int(m.group("m")) if m.group("m") else 0
    ap = m.group("ap")
    if h is None:
        return None
    if ap:
        ap = ap.replace(".", "")
        if h < 1 or h > 12:
            return None
        if ap == "pm" and h != 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
    elif m.group("m") is None and not s.isdigit():
        return None
    if not (0 <= h <= 23 and 0 <= minute <= 59):
        return None
    return (h, minute)


def parse_time(s: str) -> Optional[Tuple[int, int]]:
    s = s.strip()
    s = re.sub(r"^(at|@)\s+", "", s)
    if not s:
        return None
    r = _parse_time_en(s)
    if r:
        return r
    return _parse_time_zh(s)


# --------------------------------------------------------------------------
# day-of-week parsing
# --------------------------------------------------------------------------

def _dow_field(days: List[int]) -> str:
    days = sorted(set(days))
    if days == [1, 2, 3, 4, 5]:
        return "1-5"
    return ",".join(str(d) for d in days)


def _parse_days_en(s: str) -> Optional[List[int]]:
    s = s.strip()
    s = re.sub(r"^(every|on)\s+", "", s)
    s = s.replace(" and ", ",").replace("&", ",")
    parts = [p.strip().rstrip("s") if p.strip().endswith("s") and p.strip()[:-1] in _DOW_EN else p.strip()
             for p in s.split(",")]
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        rng = re.fullmatch(r"(\w+)\s*(?:-|to|through|thru)\s*(\w+)", p)
        if rng and rng.group(1) in _DOW_EN and rng.group(2) in _DOW_EN:
            a, b = _DOW_EN[rng.group(1)], _DOW_EN[rng.group(2)]
            if a <= b:
                out.extend(range(a, b + 1))
            else:
                out.extend(list(range(a, 7)) + list(range(0, b + 1)))
            continue
        if p in _DOW_EN:
            out.append(_DOW_EN[p])
        else:
            return None
    return out or None


def _parse_days_zh(s: str) -> Optional[List[int]]:
    s = s.strip().replace("每", "").replace(" ", "")
    out: List[int] = []
    # ranges like 周一至周五 / 周一到周五
    pos = 0
    tokens = re.findall(r"周([日天一二三四五六])(?:(?:至|到|-)周?([日天一二三四五六]))?", s)
    consumed = re.sub(r"周[日天一二三四五六](?:(?:至|到|-)周?[日天一二三四五六])?", "", s)
    consumed = consumed.replace(",", "").replace("和", "").replace("及", "").replace("与", "")
    if consumed or not tokens:
        return None
    for a, b in tokens:
        if b:
            ia, ib = _DOW_ZH[a], _DOW_ZH[b]
            if ia <= ib:
                out.extend(range(ia, ib + 1))
            else:
                out.extend(list(range(ia, 7)) + list(range(0, ib + 1)))
        else:
            out.append(_DOW_ZH[a])
    return out or None


# --------------------------------------------------------------------------
# main conversion
# --------------------------------------------------------------------------

def _result(text: str, cron: str, conf: float, pattern: str) -> Conversion:
    return Conversion(
        input=text,
        cron=cron,
        explanation_en=explain(cron, "en"),
        explanation_zh=explain(cron, "zh"),
        confidence=conf,
        pattern=pattern,
    )


def _hm_fields(t: Tuple[int, int]) -> Tuple[str, str]:
    return str(t[1]), str(t[0])


_NUM = r"(\d+|[a-z]+|[零一两二三四五六七八九十]+)"


def from_text(text: str) -> Conversion:
    """Convert a natural language schedule description into a cron expression."""
    if text is None or not text.strip():
        raise FromTextError("empty description")
    orig = text
    s = normalize(text)

    def ok(cron: str, conf: float, pat: str) -> Conversion:
        return _result(orig, cron, conf, pat)

    # ---- shortcuts -------------------------------------------------------
    shortcuts = {
        "every minute": ("* * * * *", "every_minute"),
        "each minute": ("* * * * *", "every_minute"),
        "minutely": ("* * * * *", "every_minute"),
        "每分钟": ("* * * * *", "every_minute"),
        "每一分钟": ("* * * * *", "every_minute"),
        "every hour": ("0 * * * *", "hourly"),
        "hourly": ("0 * * * *", "hourly"),
        "each hour": ("0 * * * *", "hourly"),
        "once an hour": ("0 * * * *", "hourly"),
        "每小时": ("0 * * * *", "hourly"),
        "每个小时": ("0 * * * *", "hourly"),
        "每小时一次": ("0 * * * *", "hourly"),
        "every day": ("0 0 * * *", "daily"),
        "daily": ("0 0 * * *", "daily"),
        "once a day": ("0 0 * * *", "daily"),
        "每天": ("0 0 * * *", "daily"),
        "每日": ("0 0 * * *", "daily"),
        "每天一次": ("0 0 * * *", "daily"),
        "every week": ("0 0 * * 0", "weekly"),
        "weekly": ("0 0 * * 0", "weekly"),
        "每周": ("0 0 * * 0", "weekly"),
        "every month": ("0 0 1 * *", "monthly"),
        "monthly": ("0 0 1 * *", "monthly"),
        "每月": ("0 0 1 * *", "monthly"),
        "every year": ("0 0 1 1 *", "yearly"),
        "yearly": ("0 0 1 1 *", "yearly"),
        "annually": ("0 0 1 1 *", "yearly"),
        "每年": ("0 0 1 1 *", "yearly"),
        "at midnight": ("0 0 * * *", "midnight"),
        "midnight": ("0 0 * * *", "midnight"),
        "every midnight": ("0 0 * * *", "midnight"),
        "every day at midnight": ("0 0 * * *", "midnight"),
        "daily at midnight": ("0 0 * * *", "midnight"),
        "午夜": ("0 0 * * *", "midnight"),
        "每天午夜": ("0 0 * * *", "midnight"),
        "每日午夜": ("0 0 * * *", "midnight"),
        "半夜": ("0 0 * * *", "midnight"),
        "每天半夜": ("0 0 * * *", "midnight"),
        "at noon": ("0 12 * * *", "noon"),
        "noon": ("0 12 * * *", "noon"),
        "every day at noon": ("0 12 * * *", "noon"),
        "daily at noon": ("0 12 * * *", "noon"),
        "中午": ("0 12 * * *", "noon"),
        "每天中午": ("0 12 * * *", "noon"),
        "每日中午": ("0 12 * * *", "noon"),
        "每天中午12点": ("0 12 * * *", "noon"),
        "every weekday": ("0 0 * * 1-5", "weekdays"),
        "weekdays": ("0 0 * * 1-5", "weekdays"),
        "每个工作日": ("0 0 * * 1-5", "weekdays"),
        "工作日": ("0 0 * * 1-5", "weekdays"),
    }
    key = s.replace(" ", "") if re.search(r"[\u4e00-\u9fff]", s) else s
    if key in shortcuts:
        cron, pat = shortcuts[key]
        return ok(cron, 0.9 if pat in ("daily", "weekly", "monthly", "yearly", "weekdays") else 0.95, pat)

    # ---- every N minutes -------------------------------------------------
    m = re.fullmatch(r"(?:every|each) " + _NUM + r" ?(?:minutes?|mins?)", s) or \
        re.fullmatch(r"每 ?(?:隔 ?)?" + _NUM + r" ?分钟(?:一次)?", key)
    if m:
        n = _num(m.group(1))
        if n is None or not (1 <= n <= 59):
            raise FromTextError(f"minute interval must be between 1 and 59: {orig!r}")
        cron = "* * * * *" if n == 1 else f"*/{n} * * * *"
        return ok(cron, 0.95, "every_n_minutes")

    # ---- minute M past every hour ----------------------------------------
    m = re.fullmatch(r"(?:every|each) hour at (?:minute )?" + _NUM + r"(?: minutes?)?(?: past)?", s) or \
        re.fullmatch(r"at (?:minute )?" + _NUM + r"(?: minutes?)? past (?:every|each|the) hour", s) or \
        re.fullmatch(r"每小时的?第 ?(\d+|[零一两二三四五六七八九十]+) ?分(?:钟)?", key)
    if m:
        n = _num(m.group(1))
        if n is None or not (0 <= n <= 59):
            raise FromTextError(f"minute must be between 0 and 59: {orig!r}")
        return ok(f"{n} * * * *", 0.9, "hourly_at_minute")

    # ---- every N hours ---------------------------------------------------
    m = re.fullmatch(r"(?:every|each) " + _NUM + r" ?hours?(?: at (?:minute )?" + _NUM + r")?", s) or \
        re.fullmatch(r"每 ?(?:隔 ?)?" + _NUM + r" ?(?:个)?小时(?:一次)?(?:的?第 ?(\d+) ?分(?:钟)?)?", key)
    if m:
        n = _num(m.group(1))
        minute = _num(m.group(2)) if m.lastindex and m.lastindex >= 2 and m.group(2) else 0
        if n is None or not (1 <= n <= 23):
            raise FromTextError(f"hour interval must be between 1 and 23: {orig!r}")
        if minute is None or not (0 <= minute <= 59):
            raise FromTextError(f"minute must be between 0 and 59: {orig!r}")
        hour = "*" if n == 1 else f"*/{n}"
        return ok(f"{minute} {hour} * * *", 0.9, "every_n_hours")

    # ---- yearly ----------------------------------------------------------
    m = re.fullmatch(
        r"(?:every year|yearly|annually) on (?P<mon>[a-z]+) (?P<d>\d{1,2})(?:st|nd|rd|th)?"
        r"(?: at (?P<t>.+))?", s) or re.fullmatch(
        r"(?:every year|yearly|annually) on (?P<d>\d{1,2})(?:st|nd|rd|th)? (?:of )?(?P<mon>[a-z]+)"
        r"(?: at (?P<t>.+))?", s)
    if m and m.group("mon") in _MONTHS_EN:
        t = parse_time(m.group("t")) if m.group("t") else (0, 0)
        if t is None:
            raise FromTextError(f"could not understand time in {orig!r}")
        return ok(f"{t[1]} {t[0]} {int(m.group('d'))} {_MONTHS_EN[m.group('mon')]} *", 0.9, "yearly_at")
    m = re.fullmatch(
        r"每年 ?(?P<mon>\d{1,2}|[一二三四五六七八九十]{1,2}) ?月 ?(?P<d>\d{1,2}|[一二三四五六七八九十]{1,3}) ?[日号]?"
        r" ?(?:的)? ?(?P<t>.*)", key)
    if m:
        t = parse_time(m.group("t")) if m.group("t") else (0, 0)
        if t is None:
            raise FromTextError(f"could not understand time in {orig!r}")
        mon, d = _zh_num(m.group("mon")), _zh_num(m.group("d"))
        if mon is None or d is None or not (1 <= mon <= 12 and 1 <= d <= 31):
            raise FromTextError(f"invalid month/day in {orig!r}")
        return ok(f"{t[1]} {t[0]} {d} {mon} *", 0.9, "yearly_at")

    # ---- monthly ---------------------------------------------------------
    m = re.fullmatch(
        r"(?:on the )?(?P<d>first|\d{1,2}(?:st|nd|rd|th)?)(?: day)? of (?:every|each|the) month(?: at (?P<t>.+))?", s) or \
        re.fullmatch(
        r"(?:every month|monthly) on (?:the )?(?P<d>first|\d{1,2}(?:st|nd|rd|th)?)(?: day)?(?: at (?P<t>.+))?", s)
    if m:
        ds = m.group("d")
        d = 1 if ds == "first" else int(re.sub(r"(st|nd|rd|th)$", "", ds))
        t = parse_time(m.group("t")) if m.group("t") else (0, 0)
        if t is None:
            raise FromTextError(f"could not understand time in {orig!r}")
        if not 1 <= d <= 31:
            raise FromTextError(f"invalid day of month in {orig!r}")
        return ok(f"{t[1]} {t[0]} {d} * *", 0.9, "monthly_at")
    m = re.fullmatch(
        r"每月 ?(?P<d>\d{1,2}|[一二三四五六七八九十]{1,3}) ?[日号] ?(?:的)? ?(?P<t>.*)", key)
    if m:
        d = _zh_num(m.group("d"))
        t = parse_time(m.group("t")) if m.group("t") else (0, 0)
        if t is None:
            raise FromTextError(f"could not understand time in {orig!r}")
        if d is None or not 1 <= d <= 31:
            raise FromTextError(f"invalid day of month in {orig!r}")
        return ok(f"{t[1]} {t[0]} {d} * *", 0.9, "monthly_at")

    # ---- weekdays / weekends / specific days (English) -------------------
    m = re.fullmatch(
        r"(?:every |on |each )?(?P<days>weekdays?|weekends?|business days?|"
        r"(?:(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)s?"
        r"(?:\s*(?:,|and|&|-|to|through)\s*)?)+)"
        r"(?: at (?P<t>.+)| (?P<t2>midnight|noon))?", s)
    if m:
        days_s = m.group("days").strip()
        if re.fullmatch(r"weekdays?|business days?", days_s):
            dow = "1-5"
        elif re.fullmatch(r"weekends?", days_s):
            dow = "0,6"
        else:
            days = _parse_days_en(days_s)
            if days is None:
                raise FromTextError(f"could not understand days in {orig!r}")
            dow = _dow_field(days)
        ts = m.group("t") or m.group("t2")
        t = parse_time(ts) if ts else (0, 0)
        if t is None:
            raise FromTextError(f"could not understand time in {orig!r}")
        return ok(f"{t[1]} {t[0]} * * {dow}", 0.9, "days_of_week_at")

    # ---- weekdays / weekends / specific days (Chinese) -------------------
    m = re.fullmatch(
        r"(?P<days>(?:每个?|每)?(?:工作日|周末)|(?:每个?)?(?:周[日天一二三四五六](?:(?:至|到|-)周?[日天一二三四五六])?[,和及与]?)+)"
        r"(?:每天|每日)?(?P<t>.*)", key)
    if m:
        days_s = m.group("days")
        if "工作日" in days_s:
            dow = "1-5"
        elif "周末" in days_s:
            dow = "0,6"
        else:
            days = _parse_days_zh(days_s)
            if days is None:
                raise FromTextError(f"could not understand days in {orig!r}")
            dow = _dow_field(days)
        ts = m.group("t")
        t = parse_time(ts) if ts else (0, 0)
        if t is None:
            raise FromTextError(f"could not understand time {ts!r} in {orig!r}")
        return ok(f"{t[1]} {t[0]} * * {dow}", 0.9, "days_of_week_at")

    # ---- daily at time ---------------------------------------------------
    m = re.fullmatch(r"(?:every day|daily|each day|every night|every morning|every evening)(?: at)? (?P<t>.+)", s)
    if m:
        ts = m.group("t")
        t = parse_time(ts)
        if t is None:
            raise FromTextError(f"could not understand time {ts!r} in {orig!r}")
        if "evening" in s or "night" in s:
            if t[0] < 12 and not re.search(r"am", ts):
                t = (t[0] + 12, t[1])
        return ok(f"{t[1]} {t[0]} * * *", 0.95, "daily_at")
    m = re.fullmatch(r"(?:每天|每日|天天)(?P<t>.+)", key)
    if m:
        ts = m.group("t")
        t = parse_time(ts)
        if t is None:
            raise FromTextError(f"could not understand time {ts!r} in {orig!r}")
        return ok(f"{t[1]} {t[0]} * * *", 0.95, "daily_at")

    # ---- bare time: "at 9am", "9:30" -------------------------------------
    m = re.fullmatch(r"(?:at )?(?P<t>.+)", s)
    if m:
        t = parse_time(m.group("t"))
        if t is not None and (s.startswith("at ") or re.search(r"[:点时]|am|pm|midnight|noon", s)):
            return ok(f"{t[1]} {t[0]} * * *", 0.7, "time_only_daily")

    raise FromTextError(
        f"could not understand schedule description {orig!r}; "
        "try e.g. 'every 5 minutes', 'every day at 9am', 'weekdays at 08:30', "
        "'every Monday at 9am', '每月1号0点', '每天早上9点'"
    )
