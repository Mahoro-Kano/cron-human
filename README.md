# cron-human

[简体中文](README_ZH.md)

**cron-human** is a small command-line tool for developers and operators that
translates schedule definitions into plain language, computes upcoming trigger
times across time zones, turns natural-language descriptions into cron
expressions, and audits crontabs and GitHub Actions workflows.

- Pure Python 3.9+ standard library, **zero runtime dependencies** (no PyYAML needed).
- Standard 5-field cron: `*`, `*/n`, ranges, `a-b/n`, lists, month names (`JAN`-`DEC`),
  weekday names (`SUN`-`SAT`), `0`/`7` = Sunday.
- Macros: `@yearly`, `@annually`, `@monthly`, `@weekly`, `@daily`, `@midnight`, `@hourly`, `@reboot`.
- Standard Vixie cron semantics: if both day-of-month and day-of-week are restricted, the job
  runs when **either** matches.
- English and Simplified Chinese output (`--lang en|zh`).
- Time zone conversion with `zoneinfo`, including DST transitions and leap days.
- `--json` output for every command.

## Installation

```bash
pip install cron-human          # once published on PyPI
# or from a checkout:
pip install .
```

Without installing:

```bash
PYTHONPATH=src python3 -m cron_human --help
```

## Quick start

```bash
cron-human explain "0 9 * * 1-5"
# At 09:00, Monday through Friday

cron-human next "0 9 * * 1-5" --tz Asia/Shanghai -n 3
cron-human from-text "every weekday at 9am"
cron-human audit examples/
```

## Commands

### `explain`

```text
cron-human explain <expr_or_file> [--lang en|zh] [--json]
```

```bash
$ cron-human explain "0 9 * * 1-5"
At 09:00, Monday through Friday

$ cron-human explain "0 9 * * 1-5" --lang zh
每周一至周五 09:00 执行

$ cron-human explain "@daily" --json
$ cron-human explain examples/sample.crontab --lang zh
$ cron-human explain examples/github-workflow.yml
```

GitHub Actions schedules are always evaluated in UTC; file output marks them with `[UTC]`.

### `next`

```text
cron-human next <expr> [-n/--count 5] [--tz TZ] [--source-tz TZ] [--after ISO] [--json]
```

- `--source-tz` (alias `--from-tz`): time zone in which the cron expression is evaluated
  (default `UTC`, which matches GitHub Actions).
- `--tz`: time zone used to display the results (default: the source time zone).
- `--after` (alias `--now`): ISO-8601 start time for deterministic results. Naive values are
  interpreted in the source time zone.
- Local times skipped by a DST spring-forward are skipped; ambiguous times during a
  fall-back are listed twice (once for each occurrence).

```bash
$ cron-human next "0 9 * * 1-5" -n 3 --tz Asia/Shanghai --after 2026-12-17T00:00:00Z
Expression: 0 9 * * 1-5  (At 09:00, Monday through Friday)
Evaluated in: UTC; shown in: Asia/Shanghai
 1. 2026-12-17 17:00:00 CST+0800 Thursday  (source: 2026-12-17 09:00 UTC)
 2. 2026-12-18 17:00:00 CST+0800 Friday  (source: 2026-12-18 09:00 UTC)
 3. 2026-12-21 17:00:00 CST+0800 Monday  (source: 2026-12-21 09:00 UTC)

$ cron-human next "0 0 29 2 *" -n 3 --after 2026-01-01 --json
```

### `from-text`

```text
cron-human from-text <text> [--lang en|zh] [--json]
```

```bash
$ cron-human from-text "every weekday at 9am"
0 9 * * 1-5

$ cron-human from-text 每周一和周五下午6点 --lang zh
0 18 * * 1,5

$ cron-human from-text "every 15 minutes" --json
```

Supported patterns include every N minutes/hours, hourly at minute M, daily at a time
(with am/pm or 早上/下午/晚上/凌晨), weekdays, weekends, specific weekdays and lists,
monthly on day D, yearly on a date, and shortcuts such as midnight, noon, daily,
weekly and monthly.

The JSON output contains `cron`, `explanation`, `explanation_en`, `explanation_zh`,
`confidence` and the matched `pattern`.

### `audit`

```text
cron-human audit <paths...> [--min-interval 5] [--window-hours 24] [--after ISO] [--strict] [--json]
```

Paths may be crontab files, workflow files, a `.github/workflows` directory or a project
directory (crontabs and `.github/workflows/*.yml|yaml` are discovered automatically).

Checks:

| Code | Severity | Meaning |
| --- | --- | --- |
| `syntax-error` | error | wrong field count, out-of-range values, bad steps/ranges, unknown macros |
| `never-fires` | error | impossible dates such as `0 0 30 2 *` (Feb 30) |
| `path-not-found` | error | a given path does not exist |
| `high-frequency` | warning | runs every minute or every `--min-interval` minutes or less (GitHub Actions runs schedules at most every 5 minutes) |
| `overlap` | warning | two jobs fire in the same minute within the simulation window |
| `unquoted-cron` | warning | workflow `cron:` value is not quoted |
| `dom-dow-or`, `reboot`, `no-schedule` | info | semantic notes |

Exit codes: `0` no errors, `1` errors found (or warnings with `--strict`), `2` usage/input error.

```bash
cron-human audit examples/sample.crontab
cron-human audit .github/workflows --window-hours 168
cron-human audit examples --json
```

Note: overlap detection compares jobs as if all of them were evaluated in the same time
zone (UTC). Frequent jobs (already reported as high-frequency) are only compared with
other frequent jobs, to keep the report readable.

### Global options

- `--version` prints the version.
- `--json` may be placed before or after the subcommand.

## Examples

See [`examples/`](examples/): `sample.crontab`, `github-workflow.yml` and `release.yml`.

## Development

```bash
python3 -m unittest discover -s tests -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE) © 2026 cron-human contributors
