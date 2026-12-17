"""Unit tests for cron-human."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cron_human import __version__  # noqa: E402
from cron_human.audit import audit_paths  # noqa: E402
from cron_human.cli import main  # noqa: E402
from cron_human.explain import explain  # noqa: E402
from cron_human.from_text import FromTextError, from_text  # noqa: E402
from cron_human.parser import (  # noqa: E402
    CronError,
    extract_workflow_crons,
    parse_cron,
    parse_crontab_text,
    parse_workflow_text,
)
from cron_human.schedule import NeverFiresError, ScheduleError, next_runs  # noqa: E402

EXAMPLES = ROOT / "examples"


def run_cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class ParserTests(unittest.TestCase):
    def test_wildcard(self):
        s = parse_cron("* * * * *")
        self.assertEqual(len(s.minute.values), 60)
        self.assertEqual(len(s.hour.values), 24)
        self.assertEqual(len(s.dom.values), 31)
        self.assertEqual(len(s.month.values), 12)
        self.assertEqual(s.dow.values, frozenset(range(7)))

    def test_step(self):
        self.assertEqual(sorted(parse_cron("*/15 * * * *").minute.values), [0, 15, 30, 45])

    def test_range(self):
        self.assertEqual(sorted(parse_cron("0 9-11 * * *").hour.values), [9, 10, 11])

    def test_range_step(self):
        self.assertEqual(sorted(parse_cron("1-10/3 * * * *").minute.values), [1, 4, 7, 10])

    def test_value_step(self):
        self.assertEqual(sorted(parse_cron("10/20 * * * *").minute.values), [10, 30, 50])

    def test_list(self):
        self.assertEqual(sorted(parse_cron("1,5,9 * * * *").minute.values), [1, 5, 9])

    def test_mixed_list(self):
        self.assertEqual(sorted(parse_cron("1-3,10,*/30 * * * *").minute.values), [0, 1, 2, 3, 10, 30])

    def test_month_names(self):
        self.assertEqual(sorted(parse_cron("0 0 1 jan-mar *").month.values), [1, 2, 3])
        self.assertEqual(sorted(parse_cron("0 0 1 DEC *").month.values), [12])

    def test_dow_names(self):
        self.assertEqual(sorted(parse_cron("0 0 * * mon-fri").dow.values), [1, 2, 3, 4, 5])
        self.assertEqual(parse_cron("0 0 * * Sun").dow.values, frozenset({0}))

    def test_dow_seven_is_sunday(self):
        self.assertEqual(parse_cron("0 0 * * 7").dow.values, frozenset({0}))
        self.assertEqual(parse_cron("0 0 * * 0,7").dow.values, frozenset({0}))

    def test_macros(self):
        expected = {
            "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *",
            "@weekly": "0 0 * * 0", "@daily": "0 0 * * *", "@midnight": "0 0 * * *",
            "@hourly": "0 * * * *",
        }
        for macro, expr in expected.items():
            s = parse_cron(macro)
            self.assertEqual(s.expression, expr)
            self.assertEqual(s.macro, macro)
        self.assertEqual(parse_cron("@DAILY").expression, "0 0 * * *")

    def test_reboot(self):
        s = parse_cron("@reboot")
        self.assertTrue(s.reboot)

    def test_dom_dow_or_flag(self):
        self.assertTrue(parse_cron("0 0 1 * 1").dom_dow_or)
        self.assertFalse(parse_cron("0 0 1 * *").dom_dow_or)
        self.assertFalse(parse_cron("0 0 */2 * 1").dom_dow_or)
        self.assertFalse(parse_cron("0 0 * * 1").dom_dow_or)

    def _bad(self, expr):
        with self.assertRaises(CronError):
            parse_cron(expr)

    def test_invalid_minute(self):
        self._bad("60 * * * *")

    def test_invalid_hour(self):
        self._bad("0 24 * * *")

    def test_invalid_dom(self):
        self._bad("0 0 0 * *")
        self._bad("0 0 32 * *")

    def test_invalid_month(self):
        self._bad("0 0 1 13 *")

    def test_invalid_dow(self):
        self._bad("0 0 * * 8")

    def test_field_count(self):
        self._bad("* * * *")
        self._bad("* * * * * *")
        self._bad("")

    def test_bad_step(self):
        self._bad("*/0 * * * *")
        self._bad("*/x * * * *")

    def test_bad_range(self):
        self._bad("5-1 * * * *")
        self._bad("1- * * * *")

    def test_bad_macro(self):
        self._bad("@fortnightly")
        self._bad("@every 5m")

    def test_bad_token(self):
        self._bad("a * * * *")
        self._bad("1,,2 * * * *")
        self._bad("? * * * *")

    def test_allow_command(self):
        s = parse_cron("0 9 * * 1-5 /usr/bin/backup --now", allow_command=True)
        self.assertEqual(s.expression, "0 9 * * 1-5")

    def test_never_fires(self):
        self.assertIsNotNone(parse_cron("0 0 30 2 *").never_fires_reason())
        self.assertIsNotNone(parse_cron("0 0 31 4 *").never_fires_reason())
        self.assertIsNone(parse_cron("0 0 29 2 *").never_fires_reason())
        self.assertIsNone(parse_cron("0 0 30 2 1").never_fires_reason())


class FileParsingTests(unittest.TestCase):
    def test_crontab(self):
        text = "SHELL=/bin/bash\n# comment\n\n0 9 * * 1-5 /bin/a\n@daily /bin/b\n@reboot /bin/c\n"
        entries = parse_crontab_text(text, "cron")
        self.assertEqual([e.expression for e in entries], ["0 9 * * 1-5", "@daily", "@reboot"])
        self.assertEqual(entries[0].command, "/bin/a")
        self.assertEqual(entries[0].line, 4)

    def test_workflow_extraction(self):
        text = (
            "name: x\n"
            "on:\n"
            "  schedule:\n"
            "    - cron: '0 3 * * *'\n"
            '    - cron: "30 1 * * 1-5" # comment\n'
            "    - cron: 15 2 * * *\n"
            "  push:\n"
            "    branches: [main]\n"
            "jobs:\n"
            "  a:\n"
            "    steps:\n"
            "      - cron: not-a-schedule\n"
        )
        crons = extract_workflow_crons(text)
        self.assertEqual([c.expression for c in crons], ["0 3 * * *", "30 1 * * 1-5", "15 2 * * *"])
        self.assertEqual([c.quoted for c in crons], [True, True, False])
        self.assertEqual([c.line for c in crons], [4, 5, 6])

    def test_workflow_flow_style(self):
        text = "on:\n  schedule: [{cron: '0 0 * * *'}, {cron: '5 4 * * *'}]\n"
        self.assertEqual([c.expression for c in extract_workflow_crons(text)],
                         ["0 0 * * *", "5 4 * * *"])

    def test_workflow_entries_errors(self):
        entries = parse_workflow_text("on:\n  schedule:\n    - cron: '99 0 * * *'\n", "w.yml")
        self.assertIsNotNone(entries[0].error)
        self.assertEqual(entries[0].kind, "github-actions")


class ExplainTests(unittest.TestCase):
    def test_english(self):
        cases = {
            "0 9 * * 1-5": "At 09:00, Monday through Friday",
            "* * * * *": "Every minute",
            "*/5 * * * *": "Every 5 minutes",
            "30 14 * * *": "At 14:30, every day",
            "0 0 1 * *": "At 00:00, on day 1 of the month",
            "0 0 1 1 *": "At 00:00, on January 1",
            "0 * * * *": "Every hour, on the hour",
            "30 * * * *": "Every hour, at minute 30",
            "0 22 * * 1,3,5": "At 22:00, on Monday, Wednesday and Friday",
        }
        for expr, want in cases.items():
            self.assertEqual(explain(expr, "en"), want, expr)

    def test_chinese(self):
        cases = {
            "0 9 * * 1-5": "每周一至周五 09:00 执行",
            "* * * * *": "每分钟执行",
            "*/5 * * * *": "每 5 分钟执行",
            "30 14 * * *": "每天 14:30 执行",
            "0 0 1 * *": "每月 1 日 00:00 执行",
            "0 0 1 1 *": "每年 1 月 1 日 00:00 执行",
            "0 0 * * 0": "每周日 00:00 执行",
        }
        for expr, want in cases.items():
            self.assertEqual(explain(expr, "zh"), want, expr)

    def test_macros(self):
        self.assertEqual(explain("@daily"), "At 00:00, every day (@daily)")
        self.assertIn("每小时整点", explain("@hourly", "zh"))
        self.assertIn("startup", explain("@reboot"))
        self.assertIn("启动", explain("@reboot", "zh"))
        self.assertIn("Sunday", explain("@weekly"))

    def test_dom_dow_or(self):
        self.assertIn("or on Friday", explain("0 0 1,15 * 5"))
        self.assertIn("或每周五", explain("0 0 1,15 * 5", "zh"))

    def test_names_and_lists(self):
        self.assertEqual(explain("5 4 * * sun"), "At 04:05, on Sunday")
        self.assertIn("weekends", explain("0 0 * * 6,7"))

    def test_bad_lang(self):
        with self.assertRaises(ValueError):
            explain("* * * * *", "fr")

    def test_invalid(self):
        with self.assertRaises(CronError):
            explain("61 * * * *")

    def test_cli_file_and_workflow(self):
        code, out, _ = run_cli("explain", str(EXAMPLES / "github-workflow.yml"), "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["kind"], "github-actions")
        self.assertEqual(data["entries"][0]["explanation"], "At 03:00, every day")
        code, out, _ = run_cli("explain", str(EXAMPLES / "sample.crontab"), "--lang", "zh")
        self.assertIn("每周一至周五 09:00 执行", out)


def iso(runs):
    return [r.isoformat() for r in runs]


class NextTests(unittest.TestCase):
    def test_basic(self):
        runs = next_runs("*/15 * * * *", 3, after="2026-01-01T00:00:00Z")
        self.assertEqual(iso(runs), ["2026-01-01T00:15:00+00:00", "2026-01-01T00:30:00+00:00",
                                     "2026-01-01T00:45:00+00:00"])

    def test_strictly_after(self):
        runs = next_runs("0 0 * * *", 1, after="2026-01-01T00:00:00Z")
        self.assertEqual(iso(runs), ["2026-01-02T00:00:00+00:00"])

    def test_utc_to_shanghai(self):
        runs = next_runs("0 9 * * 1-5", 2, tz="Asia/Shanghai", after="2026-12-17T00:00:00Z")
        self.assertEqual(iso(runs), ["2026-12-17T17:00:00+08:00", "2026-12-18T17:00:00+08:00"])

    def test_source_tz(self):
        # 09:00 in Shanghai == 01:00 UTC
        runs = next_runs("0 9 * * *", 1, source_tz="Asia/Shanghai", tz="UTC",
                         after="2026-12-17T00:00:00Z")
        self.assertEqual(iso(runs), ["2026-12-17T01:00:00+00:00"])

    def test_default_display_is_source(self):
        runs = next_runs("0 9 * * *", 1, source_tz="Asia/Shanghai", after="2026-12-17T00:00:00Z")
        self.assertEqual(iso(runs), ["2026-12-17T09:00:00+08:00"])

    def test_weekdays(self):
        runs = next_runs("0 9 * * 1-5", 5, after="2026-12-17T00:00:00Z")
        self.assertEqual([r.strftime("%a") for r in runs], ["Thu", "Fri", "Mon", "Tue", "Wed"])

    def test_sunday_7(self):
        a = next_runs("0 0 * * 7", 3, after="2026-12-01")
        b = next_runs("0 0 * * 0", 3, after="2026-12-01")
        self.assertEqual(a, b)
        self.assertTrue(all(r.weekday() == 6 for r in a))

    def test_dom_dow_or(self):
        runs = next_runs("0 0 1,15 * 5", 6, after="2026-12-01T00:00:00Z")
        days = [r.day for r in runs]
        self.assertEqual(days, [4, 11, 15, 18, 25, 1])

    def test_dom_dow_and(self):
        # DOM is '*'-prefixed so AND semantics: Fridays that are also every day -> Fridays
        runs = next_runs("0 0 */1 * 5", 2, after="2026-12-01T00:00:00Z")
        self.assertTrue(all(r.weekday() == 4 for r in runs))
        runs = next_runs("0 0 13 * *", 2, after="2026-12-01T00:00:00Z")
        self.assertEqual([r.day for r in runs], [13, 13])

    def test_leap_year(self):
        runs = next_runs("0 0 29 2 *", 3, after="2026-01-01")
        self.assertEqual(iso(runs), ["2028-02-29T00:00:00+00:00", "2032-02-29T00:00:00+00:00",
                                     "2036-02-29T00:00:00+00:00"])

    def test_leap_day_in_leap_year(self):
        runs = next_runs("0 12 29 2 *", 1, after="2028-02-28T00:00:00Z")
        self.assertEqual(iso(runs), ["2028-02-29T12:00:00+00:00"])

    def test_century_gap(self):
        runs = next_runs("0 0 29 2 *", 1, after="2096-03-01")
        self.assertEqual(runs[0].year, 2104)

    def test_dst_spring_forward_skipped(self):
        runs = next_runs("30 2 * * *", 2, source_tz="America/New_York", tz="UTC",
                         after="2026-03-07T12:00:00-05:00")
        # 02:30 does not exist on 2026-03-08
        self.assertEqual(iso(runs), ["2026-03-09T06:30:00+00:00", "2026-03-10T06:30:00+00:00"])

    def test_dst_spring_forward_from_previous_day(self):
        runs = next_runs("30 2 * * *", 2, source_tz="America/New_York", tz="UTC",
                         after="2026-03-07T00:00:00-05:00")
        self.assertEqual(iso(runs), ["2026-03-07T07:30:00+00:00", "2026-03-09T06:30:00+00:00"])

    def test_dst_fall_back_twice(self):
        runs = next_runs("30 1 * * *", 3, source_tz="America/New_York", tz="UTC",
                         after="2026-10-31T12:00:00-04:00")
        self.assertEqual(iso(runs), ["2026-11-01T05:30:00+00:00", "2026-11-01T06:30:00+00:00",
                                     "2026-11-02T06:30:00+00:00"])

    def test_after_with_offset(self):
        runs = next_runs("0 * * * *", 1, after="2026-01-01T08:30:00+08:00")
        self.assertEqual(iso(runs), ["2026-01-01T01:00:00+00:00"])

    def test_naive_after_in_source_tz(self):
        runs = next_runs("0 * * * *", 1, source_tz="Asia/Shanghai", after="2026-01-01 08:30")
        self.assertEqual(iso(runs), ["2026-01-01T09:00:00+08:00"])

    def test_macro(self):
        runs = next_runs("@hourly", 2, after="2026-01-01T00:10:00Z")
        self.assertEqual(iso(runs), ["2026-01-01T01:00:00+00:00", "2026-01-01T02:00:00+00:00"])

    def test_never_fires(self):
        with self.assertRaises(NeverFiresError):
            next_runs("0 0 30 2 *", 1, after="2026-01-01")

    def test_reboot(self):
        with self.assertRaises(CronError):
            next_runs("@reboot", 1)

    def test_bad_tz(self):
        with self.assertRaises(ScheduleError):
            next_runs("* * * * *", 1, tz="Mars/Olympus")

    def test_bad_after(self):
        with self.assertRaises(ScheduleError):
            next_runs("* * * * *", 1, after="yesterday")

    def test_bad_count(self):
        with self.assertRaises(ScheduleError):
            next_runs("* * * * *", 0)

    def test_fixed_offset_tz(self):
        runs = next_runs("0 0 * * *", 1, tz="+08:00", after="2026-01-01T00:00:00Z")
        self.assertEqual(iso(runs), ["2026-01-02T08:00:00+08:00"])


class FromTextTests(unittest.TestCase):
    CASES = {
        "every minute": "* * * * *",
        "every 5 minutes": "*/5 * * * *",
        "每5分钟": "*/5 * * * *",
        "每 15 分钟": "*/15 * * * *",
        "每隔10分钟": "*/10 * * * *",
        "every hour": "0 * * * *",
        "every 2 hours": "0 */2 * * *",
        "每小时": "0 * * * *",
        "每2小时": "0 */2 * * *",
        "每两小时": "0 */2 * * *",
        "每小时的第30分": "30 * * * *",
        "every hour at minute 15": "15 * * * *",
        "every day at 9am": "0 9 * * *",
        "daily at 14:30": "30 14 * * *",
        "every day at 08:30": "30 8 * * *",
        "每天早上9点": "0 9 * * *",
        "每天 9:30": "30 9 * * *",
        "每天下午3点": "0 15 * * *",
        "每天凌晨2点": "0 2 * * *",
        "每天晚上8点半": "30 20 * * *",
        "每日 23:00": "0 23 * * *",
        "every weekday at 9am": "0 9 * * 1-5",
        "weekdays at 08:30": "30 8 * * 1-5",
        "every weekend at 10am": "0 10 * * 0,6",
        "工作日每天9点": "0 9 * * 1-5",
        "每个工作日 8:30": "30 8 * * 1-5",
        "周末10点": "0 10 * * 0,6",
        "every Monday at 9am": "0 9 * * 1",
        "every Monday and Friday at 18:00": "0 18 * * 1,5",
        "每周一 9:00": "0 9 * * 1",
        "每周一和周五下午6点": "0 18 * * 1,5",
        "每周日凌晨3点": "0 3 * * 0",
        "每周一至周五 9点": "0 9 * * 1-5",
        "星期日 10:00": "0 10 * * 0",
        "first day of every month at midnight": "0 0 1 * *",
        "monthly on the 1st at 00:00": "0 0 1 * *",
        "monthly on the 15th at 8am": "0 8 15 * *",
        "每月1号0点": "0 0 1 * *",
        "每月15日早上8点": "0 8 15 * *",
        "每年1月1日0点": "0 0 1 1 *",
        "every year on January 1 at midnight": "0 0 1 1 *",
        "at midnight": "0 0 * * *",
        "at noon": "0 12 * * *",
        "每天午夜": "0 0 * * *",
        "每天中午": "0 12 * * *",
        "hourly": "0 * * * *",
        "daily": "0 0 * * *",
        "weekly": "0 0 * * 0",
        "monthly": "0 0 1 * *",
    }

    def test_cases(self):
        for text, want in self.CASES.items():
            with self.subTest(text=text):
                self.assertEqual(from_text(text).cron, want)

    def test_result_fields(self):
        c = from_text("every weekday at 9am")
        self.assertEqual(c.explanation_en, "At 09:00, Monday through Friday")
        self.assertEqual(c.explanation_zh, "每周一至周五 09:00 执行")
        self.assertGreater(c.confidence, 0.5)
        self.assertEqual(c.pattern, "days_of_week_at")
        self.assertEqual(c.to_dict("zh")["explanation"], c.explanation_zh)

    def test_fullwidth(self):
        self.assertEqual(from_text("每天９:３０").cron, "30 9 * * *")

    def test_unknown(self):
        with self.assertRaises(FromTextError):
            from_text("whenever the moon is full")
        with self.assertRaises(FromTextError):
            from_text("   ")

    def test_bad_interval(self):
        with self.assertRaises(FromTextError):
            from_text("every 90 minutes")


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, content):
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def codes(self, report):
        return [f.code for f in report.findings]

    def test_crontab_syntax_errors(self):
        p = self.write("crontab", "60 3 * * * /bin/a\n0 0 * * * * /bin/b\n* * *\n0 0 30 2 * /bin/c\n")
        rep = audit_paths([str(p)], after="2026-01-01T00:00:00Z")
        errs = [f for f in rep.findings if f.severity == "error"]
        self.assertEqual(len(errs), 4)
        self.assertIn("never-fires", self.codes(rep))
        self.assertEqual(errs[0].line, 1)
        self.assertTrue(all(f.suggestion for f in errs))

    def test_bad_macro_and_range(self):
        p = self.write("x.crontab", "@sometimes /bin/a\n5-1 * * * * /bin/b\n*/0 * * * * /bin/c\n")
        rep = audit_paths([str(p)], after="2026-01-01T00:00:00Z")
        self.assertEqual(rep.count("error"), 3)

    def test_high_frequency(self):
        p = self.write("crontab", "* * * * * /bin/a\n*/5 * * * * /bin/b\n*/10 * * * * /bin/c\n")
        rep = audit_paths([str(p)], after="2026-01-01T00:00:00Z")
        hf = [f for f in rep.findings if f.code == "high-frequency"]
        self.assertEqual(sorted(f.line for f in hf), [1, 2])
        self.assertIn("every minute", [f.message for f in hf if f.line == 1][0])
        rep2 = audit_paths([str(p)], min_interval=10, after="2026-01-01T00:00:00Z")
        self.assertEqual(len([f for f in rep2.findings if f.code == "high-frequency"]), 3)
        rep3 = audit_paths([str(p)], min_interval=0, after="2026-01-01T00:00:00Z")
        self.assertEqual(len([f for f in rep3.findings if f.code == "high-frequency"]), 0)

    def test_overlap_same_crontab(self):
        p = self.write("crontab", "0 0 * * * /bin/a\n0 0 * * * /bin/b\n30 4 * * * /bin/c\n")
        rep = audit_paths([str(p)], after="2026-01-01T00:00:00Z")
        ov = [f for f in rep.findings if f.code == "overlap"]
        self.assertEqual(len(ov), 1)
        self.assertEqual([j["line"] for j in ov[0].details["jobs"]], [1, 2])
        self.assertIn("/bin/a", ov[0].message)

    def test_overlap_across_files(self):
        a = self.write("a.crontab", "0 3 * * * /bin/a\n")
        b = self.write("wf/.github/workflows/b.yml",
                       "on:\n  schedule:\n    - cron: '0 3 * * 1'\n")
        rep = audit_paths([str(a), str(b.parent)], window_hours=168, after="2026-01-01T00:00:00Z")
        ov = [f for f in rep.findings if f.code == "overlap"]
        self.assertEqual(len(ov), 1)
        self.assertEqual(ov[0].details["times"][0], "2026-01-05T03:00:00+00:00")

    def test_no_overlap_outside_window(self):
        a = self.write("a.crontab", "0 3 * * 1 /bin/a\n0 3 * * 1 /bin/b\n")
        rep = audit_paths([str(a)], window_hours=24, after="2026-01-06T00:00:00Z")  # Tuesday
        self.assertNotIn("overlap", self.codes(rep))

    def test_workflow_unquoted_and_github_caveat(self):
        p = self.write(".github/workflows/w.yml",
                       "on:\n  schedule:\n    - cron: 0 3 * * *\n    - cron: '*/2 * * * *'\n    - cron: 'bad'\n")
        rep = audit_paths([str(p)], after="2026-01-01T00:00:00Z")
        codes = self.codes(rep)
        self.assertIn("unquoted-cron", codes)
        self.assertIn("syntax-error", codes)
        hf = [f for f in rep.findings if f.code == "high-frequency"]
        self.assertEqual(len(hf), 1)
        self.assertIn("GitHub Actions", hf[0].message)

    def test_directory_discovery(self):
        self.write("proj/crontab", "0 1 * * * /bin/a\n")
        self.write("proj/.github/workflows/ci.yml", "on:\n  schedule:\n    - cron: '0 2 * * *'\n")
        self.write("proj/.github/workflows/lint.yaml", "on: [push]\n")
        self.write("proj/README.md", "0 0 * * *\n")
        rep = audit_paths([str(self.dir / "proj")], after="2026-01-01T00:00:00Z")
        self.assertEqual(len(rep.files), 3)
        self.assertEqual(len(rep.jobs), 2)
        self.assertIn("no-schedule", self.codes(rep))

    def test_missing_path(self):
        rep = audit_paths([str(self.dir / "nope")])
        self.assertIn("path-not-found", self.codes(rep))

    def test_reboot_and_or_info(self):
        p = self.write("crontab", "@reboot /bin/a\n0 0 1 * 1 /bin/b\n")
        rep = audit_paths([str(p)], after="2026-01-01T00:00:00Z")
        self.assertIn("reboot", self.codes(rep))
        self.assertIn("dom-dow-or", self.codes(rep))
        self.assertEqual(rep.count("error"), 0)

    def test_examples(self):
        rep = audit_paths([str(EXAMPLES)], after="2026-12-17T00:00:00Z")
        self.assertEqual(rep.count("error"), 2)
        self.assertIn("overlap", self.codes(rep))

    def test_report_dict(self):
        rep = audit_paths([str(EXAMPLES)], after="2026-12-17T00:00:00Z")
        d = rep.to_dict()
        json.dumps(d)
        self.assertIn("summary", d)
        self.assertEqual(d["summary"]["errors"], 2)


class CliTests(unittest.TestCase):
    def test_version(self):
        code, out, _ = run_cli("--version")
        self.assertEqual(code, 0)
        self.assertIn(__version__, out)

    def test_no_command(self):
        code, out, _ = run_cli()
        self.assertEqual(code, 2)

    def test_explain(self):
        code, out, _ = run_cli("explain", "0 9 * * 1-5")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "At 09:00, Monday through Friday")
        code, out, _ = run_cli("explain", "0 9 * * 1-5", "--lang", "zh")
        self.assertEqual(out.strip(), "每周一至周五 09:00 执行")

    def test_explain_json_before_and_after(self):
        for args in (["--json", "explain", "@daily"], ["explain", "@daily", "--json"]):
            code, out, _ = run_cli(*args)
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data["normalized"], "0 0 * * *")

    def test_explain_error(self):
        code, out, err = run_cli("explain", "61 * * * *")
        self.assertEqual(code, 2)
        self.assertIn("out of range", err)
        code, out, err = run_cli("--json", "explain", "61 * * * *")
        self.assertEqual(code, 2)
        self.assertIn("error", json.loads(out))

    def test_next(self):
        code, out, _ = run_cli("next", "0 9 * * 1-5", "--tz", "Asia/Shanghai",
                               "--after", "2026-12-17T00:00:00Z", "-n", "2")
        self.assertEqual(code, 0)
        self.assertIn("2026-12-17 17:00:00", out)
        code, out, _ = run_cli("--json", "next", "0 9 * * 1-5", "--tz", "Asia/Shanghai",
                               "--after", "2026-12-17T00:00:00Z", "--count", "3")
        data = json.loads(out)
        self.assertEqual(len(data["next"]), 3)
        self.assertEqual(data["next"][0]["time"], "2026-12-17T17:00:00+08:00")
        self.assertEqual(data["next"][0]["utc"], "2026-12-17T09:00:00+00:00")

    def test_next_from_tz_alias(self):
        code, out, _ = run_cli("next", "0 9 * * *", "--from-tz", "Asia/Shanghai", "--tz", "UTC",
                               "--after", "2026-12-17T00:00:00Z", "--json")
        self.assertEqual(json.loads(out)["next"][0]["time"], "2026-12-17T01:00:00+00:00")

    def test_next_now_alias(self):
        code, out, _ = run_cli("next", "@daily", "--now", "2026-01-01T05:00:00Z", "-n", "1", "--json")
        self.assertEqual(json.loads(out)["next"][0]["time"], "2026-01-02T00:00:00+00:00")

    def test_next_errors(self):
        self.assertEqual(run_cli("next", "0 0 30 2 *")[0], 2)
        self.assertEqual(run_cli("next", "* * * * *", "--tz", "Nowhere/Land")[0], 2)

    def test_from_text(self):
        code, out, _ = run_cli("from-text", "every", "weekday", "at", "9am")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], "0 9 * * 1-5")
        code, out, _ = run_cli("from-text", "每周一和周五下午6点", "--lang", "zh", "--json")
        data = json.loads(out)
        self.assertEqual(data["cron"], "0 18 * * 1,5")
        self.assertEqual(data["explanation"], data["explanation_zh"])
        self.assertEqual(run_cli("from-text", "gibberish here")[0], 2)

    def test_audit_exit_codes(self):
        code, out, _ = run_cli("audit", str(EXAMPLES))
        self.assertEqual(code, 1)
        self.assertIn("syntax-error", out)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "crontab"
            p.write_text("0 3 * * * /bin/a\n")
            self.assertEqual(run_cli("audit", str(p))[0], 0)
            p.write_text("*/2 * * * * /bin/a\n")
            self.assertEqual(run_cli("audit", str(p))[0], 0)
            self.assertEqual(run_cli("audit", str(p), "--strict")[0], 1)

    def test_audit_json(self):
        code, out, _ = run_cli("--json", "audit", str(EXAMPLES), "--after", "2026-12-17T00:00:00Z")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["summary"]["errors"], 2)
        self.assertTrue(all({"severity", "path", "line", "expression", "suggestion"} <= set(f)
                            for f in data["findings"]))

    def test_subprocess_module(self):
        env = dict(os.environ, PYTHONPATH=str(SRC))
        proc = subprocess.run([sys.executable, "-m", "cron_human", "explain", "@hourly", "--json"],
                              capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("explanation", json.loads(proc.stdout))
        proc = subprocess.run([sys.executable, "-m", "cron_human", "--version"],
                              capture_output=True, text=True, env=env)
        self.assertIn("cron-human", proc.stdout)


if __name__ == "__main__":
    unittest.main()
