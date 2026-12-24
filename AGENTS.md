# AGENTS.md

Guidance for coding agents and people working in this repository.

## What this is

Shared Django and DRF base layer (`netix_backend`, plus the `prospector_profile_netix` lint
profile): scoped viewsets, soft-delete models, the error envelope, ASGI wrappers, HTTP retry
clients, Sentry and OpenTelemetry setup, and a pytest plugin. Services pin a git tag, so a changed
default or model field reaches all of them on their next bump.

## Before you change anything

Read `REVIEWER.md`: it holds the rules a reviewer applies here. Treat every `INV-n` as a
constraint.
`README.md` documents each module and its opt-in settings.

## Commands

- `uv sync --locked --all-groups --all-extras` installs the locked dependencies.
- `uv run pytest --no-cov tests/test_views.py` one focused file; `uv run pytest -q` runs everything
  and fails below 100% line and branch coverage.
- `uv run ruff check . && uv run ruff format --check .` lints and checks formatting.
- `uv run mypy netix_backend --config-file pyproject.toml` type checks.
- `uv run prospector --without-tool pylint --max-line-length 120` runs the remaining linters.
- `uv build` proves the package builds.

## Delivery workflow

- Read `REVIEWER.md` before changing anything: it holds the rules a reviewer applies here.
- Every pull request body has three sections: Summary (what changed and why), Evidence (output
  from running something, not reasoning) and Merge danger (can it be undone by reverting, and
  who is affected if it is wrong).
- This repository is public. Put no customer name, host name, internal repository name or
  internal reasoning in code, commits, issues or pull requests.
- Automated agents never merge, enable auto-merge, push to the default branch or create
  release tags.

## Traps

- A focused test run needs `--no-cov`; without it the coverage gate fails the run.
- A plain DRF `queryset = ...` on a viewset is returned unscoped. Only `model_queryset` is scoped to
  the caller's organization.
- View, mixin and Excel viewset classes carry no docstring: it would be published as the API
  description of every consumer. Use a `#` comment; `tests/test_schema.py` checks this.
- `BaseManager` does not hide soft-deleted rows, on purpose.
- The ruff target stays `py313` although the package needs Python 3.14; see the comment in
  `pyproject.toml`.
