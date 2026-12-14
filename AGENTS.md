Test command: `uv run --no-project --python 3.12 --with-requirements tests/requirements-unit.txt -- sh -c 'ruff check tests && pytest'`
E2E command: `tests/e2e/run.sh`

The Test command is the push tier: `.github/workflows/test.yml` runs it on a push or pull request, unless only `*.md` or `docs/**` changed.
The E2E command is the delivery tier: `.github/workflows/e2e.yml` runs it from a release or `workflow_dispatch` only, never on a push.
