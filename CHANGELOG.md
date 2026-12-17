# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-17

### Added
- `explain`: translate 5-field cron expressions, macros (`@daily`, `@hourly`, ...),
  crontabs and GitHub Actions workflow schedules into English or Simplified Chinese.
- `next`: compute the next N trigger times with Vixie cron day-of-month/day-of-week
  semantics, source/display time zones (`--source-tz`, `--tz`), `--after`/`--now`,
  DST-aware handling and leap-year support.
- `from-text`: convert common English and Chinese schedule descriptions into cron.
- `audit`: scan crontabs and GitHub Actions workflows for syntax errors,
  never-firing schedules, high-frequency jobs and same-minute overlaps.
- `--json` output for every subcommand.
- Pure standard-library implementation, unit tests, CI and examples.
