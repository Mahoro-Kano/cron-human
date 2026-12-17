# Contributing to cron-human

Thanks for your interest in contributing!

## Development setup

```bash
git clone https://github.com/Mahoro-Kano/cron-human.git
cd cron-human
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

You can also run the CLI without installing:

```bash
PYTHONPATH=src python3 -m cron_human --help
```

## Running tests

```bash
python3 -m unittest discover -s tests -v
```

## Guidelines

- **Zero runtime dependencies.** Only the Python 3.9+ standard library may be used
  (including `zoneinfo`). Do not add third-party YAML parsers.
- Keep compatibility with Python 3.9 (use `from __future__ import annotations`
  when using newer typing syntax).
- Add or update tests for every behavior change, including English and Chinese
  output where relevant.
- Update `README.md`, `README_ZH.md` and `CHANGELOG.md` for user-facing changes.
- Follow standard (Vixie) cron semantics and document any deliberate deviation.

## Reporting issues

Please include the cron expression or file, the command you ran, the output you
got and the output you expected.

## License

By contributing, you agree that your contributions will be licensed under the MIT License.
