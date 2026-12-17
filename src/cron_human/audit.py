"""Audit crontab and GitHub Actions workflow files for schedule problems."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .parser import (
    Entry,
    looks_like_workflow,
    parse_crontab_text,
    parse_workflow_text,
)
from .schedule import get_tz, iter_runs, parse_iso

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache"}
GITHUB_MIN_INTERVAL = 5


@dataclass
class Finding:
    severity: str
    code: str
    path: str
    line: int
    expression: str
    message: str
    suggestion: str = ""
    details: Dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {
            "severity": self.severity,
            "code": self.code,
            "path": self.path,
            "line": self.line,
            "expression": self.expression,
            "message": self.message,
            "suggestion": self.suggestion,
        }
        if self.details:
            d["details"] = self.details
        return d


@dataclass
class Job:
    entry: Entry

    @property
    def label(self) -> str:
        cmd = self.entry.command.strip()
        if len(cmd) > 60:
            cmd = cmd[:57] + "..."
        base = f"{self.entry.path}:{self.entry.line}"
        return f"{base} ({cmd})" if cmd else base


@dataclass
class AuditReport:
    files: List[str]
    jobs: List[Job]
    findings: List[Finding]
    min_interval: int
    window_hours: int
    window_start: str

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)

    def to_dict(self) -> dict:
        return {
            "files": self.files,
            "jobs": [
                {
                    "path": j.entry.path,
                    "line": j.entry.line,
                    "expression": j.entry.expression,
                    "command": j.entry.command,
                    "kind": j.entry.kind,
                    "valid": j.entry.error is None,
                }
                for j in self.jobs
            ],
            "summary": {
                "files": len(self.files),
                "jobs": len(self.jobs),
                "errors": self.count("error"),
                "warnings": self.count("warning"),
                "info": self.count("info"),
            },
            "min_interval": self.min_interval,
            "window_hours": self.window_hours,
            "window_start": self.window_start,
            "findings": [f.to_dict() for f in self.findings],
        }


def discover_files(paths: Iterable[str]) -> Tuple[List[Path], List[Finding]]:
    files: List[Path] = []
    problems: List[Finding] = []
    seen = set()

    def add(p: Path) -> None:
        rp = str(p)
        if rp not in seen:
            seen.add(rp)
            files.append(p)

    for raw in paths:
        p = Path(raw)
        if not p.exists():
            problems.append(Finding("error", "path-not-found", str(p), 0, "",
                                    f"path not found: {p}", "check the path"))
            continue
        if p.is_file():
            add(p)
            continue
        for root, dirs, names in os.walk(p):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
            for name in sorted(names):
                fp = Path(root) / name
                low = name.lower()
                in_workflows = ".github" in fp.parts and "workflows" in fp.parts
                if low.endswith((".yml", ".yaml")):
                    if in_workflows or p.name == "workflows" or _contains_schedule(fp):
                        add(fp)
                elif (low.endswith((".crontab", ".cron", ".tab")) or "crontab" in low
                      or fp.parent.name == "cron.d" or low == "cron"):
                    add(fp)
        if not files and p.is_dir():
            # fall back: treat plain files in the directory as crontabs
            for fp in sorted(p.iterdir()):
                if fp.is_file() and not fp.name.startswith("."):
                    add(fp)
    return files, problems


def _contains_schedule(fp: Path) -> bool:
    try:
        text = fp.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return "schedule" in text and "cron" in text


def _read_entries(fp: Path) -> Tuple[List[Entry], str]:
    text = fp.read_text(encoding="utf-8", errors="replace")
    if looks_like_workflow(str(fp), text):
        return parse_workflow_text(text, str(fp)), "github-actions"
    return parse_crontab_text(text, str(fp)), "crontab"


def _runs_between(entry: Entry, start: datetime, end: datetime, cap: int = 20000) -> List[datetime]:
    assert entry.schedule is not None
    out: List[datetime] = []
    utc = timezone.utc
    for r in iter_runs(entry.schedule, start - timedelta(minutes=1), utc):
        ru = r.astimezone(utc).replace(second=0, microsecond=0)
        if ru < start:
            continue
        if ru >= end:
            break
        out.append(ru)
        if len(out) >= cap:
            break
    return out


def _min_gap_minutes(runs: List[datetime]) -> Optional[float]:
    if len(runs) < 2:
        return None
    return min((b - a).total_seconds() / 60.0 for a, b in zip(runs, runs[1:]))


def _suggest_syntax(err: str) -> str:
    e = err.lower()
    if "out of range" in e:
        return "use values within the allowed range for that field (minute 0-59, hour 0-23, day 1-31, month 1-12, weekday 0-7)"
    if "5 fields" in e:
        return "standard cron uses exactly 5 fields: minute hour day-of-month month day-of-week"
    if "macro" in e:
        return "use one of @yearly @annually @monthly @weekly @daily @midnight @hourly @reboot"
    if "step" in e:
        return "steps must be positive integers, e.g. */5"
    if "range" in e:
        return "ranges must be ascending, e.g. 1-5"
    if "?" in e:
        return "replace '?' with '*'"
    return "fix the cron syntax"


def audit_paths(
    paths: Iterable[str],
    min_interval: int = 5,
    window_hours: int = 24,
    after: Optional[str] = None,
) -> AuditReport:
    if min_interval < 0:
        raise ValueError("--min-interval must be >= 0")
    if window_hours < 1:
        raise ValueError("--window-hours must be >= 1")
    files, findings = discover_files(paths)
    jobs: List[Job] = []
    for fp in files:
        try:
            entries, kind = _read_entries(fp)
        except OSError as exc:
            findings.append(Finding("error", "read-error", str(fp), 0, "",
                                    f"cannot read file: {exc}", "check file permissions"))
            continue
        if kind == "github-actions" and not entries:
            findings.append(Finding("info", "no-schedule", str(fp), 0, "",
                                    "no schedule cron entries found in workflow", ""))
        for e in entries:
            jobs.append(Job(e))

    # 1. syntax errors and unquoted workflow crons
    for j in jobs:
        e = j.entry
        if e.error:
            findings.append(Finding("error", "syntax-error", e.path, e.line, e.expression,
                                    e.error, _suggest_syntax(e.error)))
            continue
        if e.kind == "github-actions" and e.quoted is False:
            findings.append(Finding("warning", "unquoted-cron", e.path, e.line, e.expression,
                                    "cron value in workflow is not quoted",
                                    "quote the cron expression, e.g. - cron: '0 3 * * *'"))
        assert e.schedule is not None
        if e.schedule.reboot:
            findings.append(Finding("info", "reboot", e.path, e.line, e.expression,
                                    "@reboot runs once at startup; not analyzed for timing", ""))
            continue
        reason = e.schedule.never_fires_reason()
        if reason:
            findings.append(Finding("error", "never-fires", e.path, e.line, e.expression,
                                    f"schedule never fires: {reason}",
                                    "use a day that exists in the selected month(s)"))
        if e.schedule.dom_dow_or:
            findings.append(Finding("info", "dom-dow-or", e.path, e.line, e.expression,
                                    "both day-of-month and day-of-week are restricted: standard cron "
                                    "runs when EITHER matches (OR semantics)",
                                    "if you meant AND, restrict only one of the two fields"))

    if after:
        start = parse_iso(after, timezone.utc).astimezone(timezone.utc)
    else:
        start = datetime.now(timezone.utc)
    start = start.replace(second=0, microsecond=0)
    win_end = start + timedelta(hours=window_hours)
    freq_end = start + timedelta(days=8)

    valid = [j for j in jobs if j.entry.error is None and j.entry.schedule is not None
             and not j.entry.schedule.reboot and not j.entry.schedule.never_fires_reason()]

    # 2. high frequency
    runs_window: Dict[int, List[datetime]] = {}
    for idx, j in enumerate(valid):
        e = j.entry
        runs_window[idx] = _runs_between(e, start, win_end)
        freq_runs = _runs_between(e, start, freq_end, cap=20000)
        gap = _min_gap_minutes(freq_runs)
        if gap is None:
            continue
        if gap <= min_interval:
            sev = "warning"
            if gap <= 1:
                msg = "job runs every minute" if gap == 1 else f"job runs every {gap:g} minutes"
            else:
                msg = f"job runs as frequently as every {gap:g} minutes (threshold {min_interval})"
            sug = "make sure the job finishes before the next run and consider a lower frequency"
            if e.kind == "github-actions":
                msg += "; GitHub Actions scheduled workflows run at most every 5 minutes and may be delayed"
                if gap < GITHUB_MIN_INTERVAL:
                    sug = "GitHub Actions ignores intervals shorter than 5 minutes; use '*/5' or slower"
            findings.append(Finding(sev, "high-frequency", e.path, e.line, e.expression, msg, sug,
                                    {"min_gap_minutes": gap}))

    slots: Dict[datetime, List[int]] = {}
    for idx, runs in runs_window.items():
        for r in runs:
            slots.setdefault(r, []).append(idx)
    frequent = set()
    for f in findings:
        if f.code == "high-frequency":
            frequent.add((f.path, f.line))

    # 3. overlaps: report each pair of jobs that share at least one minute
    pair_hits: Dict[Tuple[int, int], List[datetime]] = {}
    for t in sorted(slots):
        ids = sorted(set(slots[t]))
        for a_i in range(len(ids)):
            for b_i in range(a_i + 1, len(ids)):
                pair_hits.setdefault((ids[a_i], ids[b_i]), []).append(t)
    for (ia, ib), times in sorted(
        pair_hits.items(),
        key=lambda kv: (valid[kv[0][0]].entry.path, valid[kv[0][0]].entry.line,
                        valid[kv[0][1]].entry.path, valid[kv[0][1]].entry.line),
    ):
        members = [valid[ia], valid[ib]]
        # A frequent job (already flagged) inevitably coincides with infrequent jobs;
        # only report overlaps between jobs of the same class.
        fa = (members[0].entry.path, members[0].entry.line) in frequent
        fb = (members[1].entry.path, members[1].entry.line) in frequent
        if fa != fb:
            continue
        first = members[0].entry
        shown = [t.strftime("%Y-%m-%d %H:%M UTC") for t in times[:3]]
        more = f" (+{len(times) - 3} more)" if len(times) > 3 else ""
        findings.append(Finding(
            "warning", "overlap", first.path, first.line,
            " | ".join(m.entry.expression for m in members),
            f"jobs overlap on the same minute {len(times)} time(s) within {window_hours}h: "
            + members[0].label + " <-> " + members[1].label + "; at " + ", ".join(shown) + more,
            "stagger start minutes to avoid resource contention",
            {"jobs": [{"path": m.entry.path, "line": m.entry.line,
                       "expression": m.entry.expression, "command": m.entry.command}
                      for m in members],
             "collisions": len(times),
             "times": [t.isoformat() for t in times[:20]]},
        ))

    findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.path, f.line, f.code))
    return AuditReport([str(f) for f in files], jobs, findings, min_interval, window_hours,
                       start.isoformat())


def format_report(report: AuditReport) -> str:
    lines = [f"Audited {len(report.files)} file(s), {len(report.jobs)} scheduled job(s); "
             f"overlap window {report.window_hours}h from {report.window_start}"]
    for f in report.files:
        lines.append(f"  - {f}")
    if not report.findings:
        lines.append("No problems found.")
        return "\n".join(lines)
    for f in report.findings:
        loc = f"{f.path}:{f.line}" if f.line else f.path
        expr = f" [{f.expression}]" if f.expression else ""
        lines.append(f"{f.severity.upper():7} {loc}{expr} {f.code}: {f.message}")
        if f.suggestion:
            lines.append(f"        suggestion: {f.suggestion}")
    lines.append(
        f"Summary: {report.count('error')} error(s), {report.count('warning')} warning(s), "
        f"{report.count('info')} info"
    )
    return "\n".join(lines)
