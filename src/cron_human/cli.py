"""Command-line interface for cron-human."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__
from .audit import audit_paths, format_report
from .explain import _check_lang, explain
from .from_text import FromTextError, from_text
from .parser import (
    CronError,
    looks_like_workflow,
    parse_crontab_text,
    parse_workflow_text,
)
from .schedule import NeverFiresError, ScheduleError, get_tz, next_runs, parse_iso


def _json_parent() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                   help="output machine-readable JSON")
    return p


def build_parser() -> argparse.ArgumentParser:
    common = _json_parent()
    parser = argparse.ArgumentParser(
        prog="cron-human",
        description="Explain, translate and audit cron, crontab and GitHub Actions schedules.",
        parents=[common],
    )
    parser.add_argument("--version", action="version", version=f"cron-human {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p = sub.add_parser("explain", parents=[common],
                       help="explain a cron expression, crontab or workflow file in plain language")
    p.add_argument("target", help="cron expression or path to a crontab / workflow file")
    p.add_argument("--lang", default="en", help="output language: en (default) or zh")

    p = sub.add_parser("next", parents=[common], help="show the next N trigger times")
    p.add_argument("expression", help="cron expression (5 fields or macro)")
    p.add_argument("-n", "--count", type=int, default=5, help="number of runs to show (default 5)")
    p.add_argument("--tz", default=None, help="display timezone, e.g. Asia/Shanghai (default: source tz)")
    p.add_argument("--source-tz", "--from-tz", dest="source_tz", default="UTC",
                   help="timezone the cron expression is evaluated in (default UTC)")
    p.add_argument("--after", "--now", dest="after", default=None,
                   help="ISO timestamp to start from (default: current time)")

    p = sub.add_parser("from-text", parents=[common],
                       help="convert an English or Chinese schedule description to cron")
    p.add_argument("text", nargs="+", help="schedule description, e.g. 'every weekday at 9am'")
    p.add_argument("--lang", default="en", help="language of the explanation: en or zh")

    p = sub.add_parser("audit", parents=[common],
                       help="scan crontabs and GitHub Actions workflows for problems")
    p.add_argument("paths", nargs="+", help="files or directories to scan")
    p.add_argument("--min-interval", type=int, default=5,
                   help="warn when a job runs every N minutes or more often (default 5)")
    p.add_argument("--window-hours", type=int, default=24,
                   help="time window used to detect same-minute overlaps (default 24)")
    p.add_argument("--after", default=None, help="ISO timestamp for the start of the analysis window")
    p.add_argument("--strict", action="store_true", help="also exit non-zero when warnings are found")
    return parser


def _emit_json(data: dict) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _error(msg: str, as_json: bool, code: int = 2) -> int:
    if as_json:
        print(json.dumps({"error": msg}, ensure_ascii=False, indent=2))
    else:
        print(f"cron-human: error: {msg}", file=sys.stderr)
    return code


def _explain_file(path: Path, lang: str) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    if looks_like_workflow(str(path), text):
        entries = parse_workflow_text(text, str(path))
        kind = "github-actions"
    else:
        entries = parse_crontab_text(text, str(path))
        kind = "crontab"
    items = []
    for e in entries:
        item = {"line": e.line, "expression": e.expression, "command": e.command}
        if e.error:
            item["error"] = e.error
        else:
            item["explanation"] = explain(e.schedule, lang)
            if e.schedule is not None and e.schedule.macro:
                item["normalized"] = e.schedule.expression
        if kind == "github-actions":
            item["timezone"] = "UTC"
        items.append(item)
    return {"file": str(path), "kind": kind, "lang": lang, "entries": items}


def cmd_explain(args, as_json: bool) -> int:
    lang = _check_lang(args.lang)
    target = args.target
    path = Path(target)
    if path.is_file():
        data = _explain_file(path, lang)
        if as_json:
            _emit_json(data)
        else:
            print(f"{data['file']} ({data['kind']})")
            if not data["entries"]:
                print("  (no schedules found)")
            for it in data["entries"]:
                cmd = f"  -> {it['command']}" if it.get("command") else ""
                if "error" in it:
                    print(f"  line {it['line']}: {it['expression']}: ERROR: {it['error']}")
                else:
                    note = " [UTC]" if data["kind"] == "github-actions" else ""
                    print(f"  line {it['line']}: {it['expression']}{note}: {it['explanation']}{cmd}")
        return 1 if any("error" in it for it in data["entries"]) else 0
    sched_text = target
    from .parser import parse_cron
    s = parse_cron(sched_text, allow_command=True)
    text = explain(s, lang)
    if as_json:
        _emit_json({
            "expression": s.source,
            "normalized": s.expression,
            "macro": s.macro,
            "lang": lang,
            "explanation": text,
        })
    else:
        print(text)
    return 0


def cmd_next(args, as_json: bool) -> int:
    runs = next_runs(args.expression, count=args.count, tz=args.tz,
                     source_tz=args.source_tz, after=args.after)
    src = get_tz(args.source_tz)
    disp_name = args.tz or args.source_tz
    from .parser import parse_cron
    s = parse_cron(args.expression, allow_command=True)
    if as_json:
        _emit_json({
            "expression": args.expression,
            "normalized": s.expression,
            "explanation": explain(s, "en"),
            "source_timezone": args.source_tz,
            "timezone": disp_name,
            "after": args.after,
            "count": len(runs),
            "next": [
                {
                    "time": r.isoformat(),
                    "source_time": r.astimezone(src).isoformat(),
                    "utc": r.astimezone(__import__("datetime").timezone.utc).isoformat(),
                    "weekday": r.strftime("%A"),
                }
                for r in runs
            ],
        })
    else:
        print(f"Expression: {args.expression}  ({explain(s, 'en')})")
        print(f"Evaluated in: {args.source_tz}; shown in: {disp_name}")
        for i, r in enumerate(runs, 1):
            extra = ""
            if args.tz and args.tz != args.source_tz:
                extra = f"  (source: {r.astimezone(src).strftime('%Y-%m-%d %H:%M %Z')})"
            print(f"{i:>2}. {r.strftime('%Y-%m-%d %H:%M:%S %Z%z')} {r.strftime('%A')}{extra}")
    return 0


def cmd_from_text(args, as_json: bool) -> int:
    lang = _check_lang(args.lang)
    conv = from_text(" ".join(args.text))
    if as_json:
        _emit_json(conv.to_dict(lang))
    else:
        print(conv.cron)
        expl = conv.explanation_zh if lang == "zh" else conv.explanation_en
        print(f"# {expl}")
        print(f"# pattern: {conv.pattern}, confidence: {conv.confidence:.2f}")
    return 0


def cmd_audit(args, as_json: bool) -> int:
    report = audit_paths(args.paths, min_interval=args.min_interval,
                         window_hours=args.window_hours, after=args.after)
    if as_json:
        _emit_json(report.to_dict())
    else:
        print(format_report(report))
    if report.count("error"):
        return 1
    if args.strict and report.count("warning"):
        return 1
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # --help / --version
        return int(exc.code or 0)
    as_json = bool(getattr(args, "json", False))
    if not args.command:
        parser.print_help()
        return 2
    try:
        if args.command == "explain":
            return cmd_explain(args, as_json)
        if args.command == "next":
            return cmd_next(args, as_json)
        if args.command == "from-text":
            return cmd_from_text(args, as_json)
        if args.command == "audit":
            return cmd_audit(args, as_json)
    except (CronError, FromTextError, ScheduleError, ValueError) as exc:
        return _error(str(exc), as_json, 2)
    except OSError as exc:
        return _error(str(exc), as_json, 2)
    except BrokenPipeError:  # pragma: no cover
        return 0
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
