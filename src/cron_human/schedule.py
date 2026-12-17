"""Computation of upcoming trigger times for cron schedules."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo
from typing import List, Optional, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .parser import CronError, CronSchedule, parse_cron

MAX_SEARCH_DAYS = 366 * 12  # covers Feb 29 gaps across non-leap centuries


class ScheduleError(ValueError):
    """Raised for timezone or time parsing problems."""


class NeverFiresError(CronError):
    """Raised when a schedule has no upcoming trigger (e.g. Feb 30)."""


def get_tz(name: Optional[str]) -> tzinfo:
    if name is None or name == "":
        return timezone.utc
    low = name.lower()
    if low in ("utc", "etc/utc", "gmt", "z", "uct"):
        return timezone.utc
    if low == "local":
        local = datetime.now().astimezone().tzinfo
        return local if local is not None else timezone.utc
    m = re.fullmatch(r"(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?", name.upper())
    if m:
        sign = 1 if m.group(1) == "+" else -1
        off = timedelta(hours=int(m.group(2)), minutes=int(m.group(3) or 0))
        return timezone(sign * off, name)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError(f"unknown timezone {name!r}") from exc


def parse_iso(value: str, default_tz: tzinfo) -> datetime:
    """Parse an ISO-8601 timestamp; naive values are interpreted in default_tz."""
    s = value.strip()
    if s.lower() == "now":
        return datetime.now(timezone.utc)
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise ScheduleError(
            f"invalid ISO timestamp {value!r}; expected e.g. 2026-01-01T00:00:00 or 2026-01-01 08:00"
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=default_tz)
    return dt


def _valid_local(naive: datetime, tz: tzinfo, fold: int) -> Optional[datetime]:
    aware = naive.replace(tzinfo=tz, fold=fold)
    back = aware.astimezone(timezone.utc).astimezone(tz)
    if back.replace(tzinfo=None) != naive:
        return None
    return aware


def local_instants(naive: datetime, tz: tzinfo) -> List[datetime]:
    """Return the real instant(s) for a wall-clock time.

    Empty if the time does not exist (DST spring-forward gap); two entries if it
    is ambiguous (DST fall-back), in chronological order.
    """
    first = _valid_local(naive, tz, 0)
    second = _valid_local(naive, tz, 1)
    if first is None:
        return []
    out = [first]
    if second is not None and second.utcoffset() != first.utcoffset():
        out.append(second)
    out.sort(key=lambda d: d.astimezone(timezone.utc))
    return out


def iter_runs(sched: CronSchedule, after: datetime, source_tz: tzinfo,
              limit: Optional[int] = None):
    """Yield aware datetimes (wall clock in source_tz) strictly after the given instant."""
    if sched.reboot:
        return
    start_local = after.astimezone(source_tz)
    after_utc = after.astimezone(timezone.utc)
    day = start_local.date()
    minutes = sorted(sched.minute.values)
    hours = sorted(sched.hour.values)
    produced = 0
    for _ in range(MAX_SEARCH_DAYS):
        weekday = (day.weekday() + 1) % 7
        if sched.day_matches(day.day, weekday, day.month):
            for h in hours:
                for m in minutes:
                    naive = datetime(day.year, day.month, day.day, h, m)
                    for inst in local_instants(naive, source_tz):
                        if inst.astimezone(timezone.utc) > after_utc:
                            yield inst
                            produced += 1
                            if limit is not None and produced >= limit:
                                return
        day = day + timedelta(days=1)


def next_runs(
    expr: Union[str, CronSchedule],
    count: int = 5,
    tz: Optional[str] = None,
    source_tz: Optional[str] = "UTC",
    after: Optional[Union[str, datetime]] = None,
) -> List[datetime]:
    """Return the next count trigger times, expressed in timezone tz.

    The cron expression is evaluated in source_tz (default UTC).
    """
    if count < 1:
        raise ScheduleError("count must be >= 1")
    sched = expr if isinstance(expr, CronSchedule) else parse_cron(expr, allow_command=True)
    if sched.reboot:
        raise CronError("@reboot runs at startup and has no scheduled trigger times")
    src = get_tz(source_tz or "UTC")
    dst = get_tz(tz) if tz else src
    if after is None:
        start = datetime.now(timezone.utc)
    elif isinstance(after, datetime):
        start = after if after.tzinfo else after.replace(tzinfo=src)
    else:
        start = parse_iso(after, src)
    reason = sched.never_fires_reason()
    if reason:
        raise NeverFiresError(f"schedule never fires: {reason}")
    runs = [r.astimezone(dst) for r in iter_runs(sched, start, src, limit=count)]
    if len(runs) < count:
        raise NeverFiresError("schedule has no upcoming trigger within the search horizon")
    return runs
