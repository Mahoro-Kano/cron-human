"""Parser for standard 5-field cron expressions, macros and GitHub Actions schedules.

Pure standard library. Supports `*`, `*/n`, `a-b`, `a-b/n`, `a/n`,
comma lists, month names (JAN-DEC) and weekday names (SUN-SAT).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Tuple

MONTH_NAMES: Dict[str, int] = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
DOW_NAMES: Dict[str, int] = {
    "SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6,
}

MACROS: Dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

FIELD_NAMES = ("minute", "hour", "day-of-month", "month", "day-of-week")


class CronError(ValueError):
    """Raised when a cron expression cannot be parsed."""


@dataclass(frozen=True)
class FieldSpec:
    name: str
    minimum: int
    maximum: int
    names: Dict[str, int] = field(default_factory=dict)


SPECS: Tuple[FieldSpec, ...] = (
    FieldSpec("minute", 0, 59),
    FieldSpec("hour", 0, 23),
    FieldSpec("day-of-month", 1, 31),
    FieldSpec("month", 1, 12, MONTH_NAMES),
    FieldSpec("day-of-week", 0, 7, DOW_NAMES),
)

_ITEM_RE = re.compile(r"^(?P<base>[^/]+)(?:/(?P<step>[^/]+))?$")


@dataclass
class Field:
    """A parsed cron field."""

    raw: str
    values: FrozenSet[int]
    spec: FieldSpec

    @property
    def unrestricted(self) -> bool:
        """True if the field is `*` or starts with `*` (Vixie star flag)."""
        return self.raw.startswith("*")

    @property
    def full(self) -> bool:
        lo, hi = self.spec.minimum, self.spec.maximum
        allv = set(range(lo, hi + 1))
        if self.spec.name == "day-of-week":
            allv.discard(7)
        return set(self.values) >= allv

    def __contains__(self, v: int) -> bool:
        return v in self.values


def _to_int(token: str, spec: FieldSpec) -> int:
    t = token.strip().upper()
    if t in spec.names:
        return spec.names[t]
    if not re.fullmatch(r"\d+", t):
        hint = ""
        if spec.names:
            hint = " or a name like " + ", ".join(sorted(spec.names)[:3])
        raise CronError(
            f"invalid value {token!r} in {spec.name} field: expected a number{hint}"
        )
    value = int(t)
    if not (spec.minimum <= value <= spec.maximum):
        raise CronError(
            f"value {value} out of range in {spec.name} field "
            f"(allowed {spec.minimum}-{spec.maximum})"
        )
    return value


def parse_field(text: str, spec: FieldSpec) -> Field:
    if not text:
        raise CronError(f"empty {spec.name} field")
    if "?" in text:
        raise CronError(
            f"'?' in {spec.name} field is not supported by standard cron "
            "(it is a Quartz extension); use '*'"
        )
    values = set()
    for item in text.split(","):
        if item == "":
            raise CronError(f"empty list item in {spec.name} field {text!r}")
        m = _ITEM_RE.match(item)
        if not m:
            raise CronError(f"invalid item {item!r} in {spec.name} field")
        base = m.group("base")
        step_s = m.group("step")
        step = 1
        if step_s is not None:
            if not re.fullmatch(r"\d+", step_s) or int(step_s) == 0:
                raise CronError(
                    f"invalid step {step_s!r} in {spec.name} field (must be a positive integer)"
                )
            step = int(step_s)
        if base == "*":
            start, end = spec.minimum, spec.maximum
        elif "-" in base:
            a, b = base.split("-", 1)
            if a == "" or b == "" or "-" in b:
                raise CronError(f"invalid range {base!r} in {spec.name} field")
            start, end = _to_int(a, spec), _to_int(b, spec)
            if start > end:
                raise CronError(
                    f"invalid range {base!r} in {spec.name} field: start {start} > end {end}"
                )
        else:
            start = _to_int(base, spec)
            end = spec.maximum if step_s is not None else start
        values.update(range(start, end + 1, step))
    if spec.name == "day-of-week" and 7 in values:
        values.discard(7)
        values.add(0)
    return Field(raw=text, values=frozenset(values), spec=spec)


_DAYS_IN_MONTH = {1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30,
                  7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}


@dataclass
class CronSchedule:
    """A parsed cron schedule."""

    source: str
    expression: str
    minute: Field
    hour: Field
    dom: Field
    month: Field
    dow: Field
    macro: Optional[str] = None
    reboot: bool = False

    @property
    def fields(self) -> List[Field]:
        return [self.minute, self.hour, self.dom, self.month, self.dow]

    @property
    def dom_dow_or(self) -> bool:
        """Vixie semantics: OR when neither DOM nor DOW starts with '*'."""
        return not (self.dom.raw.startswith("*") or self.dow.raw.startswith("*"))

    def day_matches(self, day: int, weekday_sun0: int, month: int) -> bool:
        if month not in self.month.values:
            return False
        dom_ok = day in self.dom.values
        dow_ok = weekday_sun0 in self.dow.values
        if self.dom_dow_or:
            return dom_ok or dow_ok
        return dom_ok and dow_ok

    def never_fires_reason(self) -> Optional[str]:
        """Return a reason if the schedule can never trigger, else None."""
        if self.reboot:
            return None
        dom_possible = any(
            d <= _DAYS_IN_MONTH[m] for d in self.dom.values for m in self.month.values
        )
        if self.dom_dow_or or dom_possible:
            return None
        bad = sorted(self.dom.values)
        months = sorted(self.month.values)
        return (
            "day-of-month " + ",".join(map(str, bad)) + " never occurs in "
            "month(s) " + ",".join(map(str, months))
        )

    def normalized(self) -> str:
        return self.expression


def _split_macro(expr: str) -> Tuple[Optional[str], str]:
    s = expr.strip()
    if s.startswith("@"):
        parts = s.split(None, 1)
        macro = parts[0].lower()
        rest = parts[1] if len(parts) > 1 else ""
        if macro == "@reboot":
            return macro, rest
        if macro in MACROS:
            return macro, MACROS[macro]
        if macro.startswith("@every"):
            raise CronError(
                f"{parts[0]!r} is not supported (non-standard extension); use a 5-field expression"
            )
        raise CronError(
            f"unknown macro {parts[0]!r}; supported: "
            + ", ".join(sorted(MACROS)) + ", @reboot"
        )
    return None, s


def parse_cron(expr: str, allow_command: bool = False) -> CronSchedule:
    """Parse a cron expression.

    `expr` may be a 5-field expression or a macro. If `allow_command` is
    true, trailing command text after the schedule is ignored.
    """
    if expr is None:
        raise CronError("empty cron expression")
    original = expr.strip()
    if not original:
        raise CronError("empty cron expression")
    macro, body = _split_macro(original)
    if macro == "@reboot":
        dummy = [parse_field("*", s) for s in SPECS]
        return CronSchedule(original, "@reboot", *dummy, macro="@reboot", reboot=True)
    tokens = body.split()
    if len(tokens) < 5:
        raise CronError(
            f"expected 5 fields (minute hour day-of-month month day-of-week) but got "
            f"{len(tokens)}: {original!r}"
        )
    if len(tokens) > 5 and not allow_command:
        if len(tokens) == 6:
            raise CronError(
                f"expected 5 fields but got 6: {original!r} "
                "(seconds fields / 6-field cron and years are not supported)"
            )
        raise CronError(f"expected 5 fields but got {len(tokens)}: {original!r}")
    parsed = [parse_field(tok, spec) for tok, spec in zip(tokens[:5], SPECS)]
    expression = " ".join(tokens[:5])
    return CronSchedule(original, expression, *parsed, macro=macro)


# --------------------------------------------------------------------------
# File helpers: crontab lines and GitHub Actions workflows
# --------------------------------------------------------------------------

_CRONISH_RE = re.compile(r"^[\d*/,-]+$|^(?:\*/\d+)$")


def _looks_like_command(tok: str) -> bool:
    return "/" in tok and not tok.startswith("*/")


_ENV_RE = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_]*\s*=")


@dataclass
class Entry:
    """A schedule found in a file."""

    path: str
    line: int
    expression: str
    command: str = ""
    kind: str = "crontab"
    quoted: Optional[bool] = None
    schedule: Optional[CronSchedule] = None
    error: Optional[str] = None


def parse_crontab_line(line: str) -> Optional[Tuple[str, str]]:
    """Return (expression, command) for a crontab job line, or None if not a job."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if _ENV_RE.match(line) and not stripped.startswith("@"):
        return None
    if stripped.startswith("@"):
        parts = stripped.split(None, 1)
        return parts[0], (parts[1] if len(parts) > 1 else "")
    parts = stripped.split(None, 6)
    if len(parts) <= 5:
        return stripped, ""
    # Quartz-style seconds or year field, e.g. "0 0 0 * * * cmd" or "0 0 * * * 2026 cmd"
    if len(parts) >= 7 and _CRONISH_RE.match(parts[5]) and not _looks_like_command(parts[5]):
        return " ".join(parts[:6]), " ".join(parts[6:])
    return " ".join(parts[:5]), " ".join(parts[5:])


def parse_crontab_text(text: str, path: str = "<crontab>") -> List[Entry]:
    entries: List[Entry] = []
    for i, line in enumerate(text.splitlines(), 1):
        parsed = parse_crontab_line(line)
        if parsed is None:
            continue
        expr, cmd = parsed
        e = Entry(path=path, line=i, expression=expr, command=cmd, kind="crontab")
        try:
            e.schedule = parse_cron(expr)
        except CronError as exc:
            e.error = str(exc)
        entries.append(e)
    return entries


def _strip_yaml_comment(value: str) -> str:
    out: List[str] = []
    quote = None
    for idx, ch in enumerate(value):
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"" and not "".join(out).strip():
            quote = ch
            out.append(ch)
        elif ch == "#" and (idx == 0 or value[idx - 1] in " \t"):
            break
        else:
            out.append(ch)
    return "".join(out).strip()


@dataclass
class WorkflowCron:
    line: int
    expression: str
    quoted: bool
    raw_value: str


def _decode_yaml_scalar(value: str) -> Tuple[str, bool]:
    quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in "'\""
    if not quoted:
        return value.strip(), False
    inner = value[1:-1]
    if value[0] == "'":
        inner = inner.replace("''", "'")
    return inner.strip(), True


def extract_workflow_crons(text: str) -> List[WorkflowCron]:
    """Extract `cron:` entries under `schedule:` blocks of a workflow YAML.

    Minimal indentation-aware scanner; no third-party YAML parser needed.
    """
    results: List[WorkflowCron] = []
    sched_indent: Optional[int] = None
    for i, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()
        if sched_indent is not None:
            if indent > sched_indent or (indent == sched_indent and stripped.startswith("-")):
                m = re.match(r"^(?:-\s*)?(?:-\s+)?cron\s*:\s*(.*)$", stripped)
                if m:
                    value = _strip_yaml_comment(m.group(1))
                    expr, quoted = _decode_yaml_scalar(value)
                    results.append(WorkflowCron(i, expr, quoted, value))
                continue
            sched_indent = None
        m = re.match(r"^(?:-\s*)?['\"]?schedule['\"]?\s*:\s*(.*)$", stripped)
        if m:
            rest = _strip_yaml_comment(m.group(1))
            if rest.startswith("["):
                for cm in re.finditer(r"cron\s*:\s*('[^']*'|\"[^\"]*\"|[^,}\]]+)", rest):
                    value = cm.group(1).strip()
                    expr, quoted = _decode_yaml_scalar(value)
                    results.append(WorkflowCron(i, expr, quoted, value))
            elif rest:
                # schedule: '0 0 * * *'  (malformed but recoverable)
                expr, quoted = _decode_yaml_scalar(rest)
                results.append(WorkflowCron(i, expr, quoted, rest))
            else:
                sched_indent = indent
    return results


def parse_workflow_text(text: str, path: str = "<workflow>") -> List[Entry]:
    entries: List[Entry] = []
    for wc in extract_workflow_crons(text):
        e = Entry(path=path, line=wc.line, expression=wc.expression,
                  kind="github-actions", quoted=wc.quoted)
        if wc.expression == "":
            e.error = "empty cron value in workflow schedule"
        else:
            try:
                e.schedule = parse_cron(wc.expression)
            except CronError as exc:
                e.error = str(exc)
        entries.append(e)
    return entries


def looks_like_workflow(path: str, text: str) -> bool:
    p = str(path).lower()
    if p.endswith((".yml", ".yaml")):
        return True
    return bool(re.search(r"^\s*['\"]?on['\"]?\s*:", text, re.M)) and "cron" in text
