# AGENTS.md

Guidance for AI agents working in this repository.

## Commands

```sh
uv sync --dev                            # setup
uv run pytest                            # tests (offline, respx-mocked)
uv run ty check src                      # type check
uv run ruff format .                     # format
uv run pr-review-triage --repo OWNER/REPO  # real smoke run
```

Linting: MegaLinter native mode via pre-commit (`.pre-commit-config.yaml`),
same linter set as CI. Full native run:

```sh
npx mega-linter-runner@beta --native --fix --filesonly --trust-repo-commands --path .
```

`--trust-repo-commands` is required: it runs `PYTHON_TY_PRE_COMMANDS` from
`.mega-linter.yml` so ty sees project deps. See `docs/development.md`.

## Conventions

- Python 3.14. Runtime deps: typer, httpx. Dev: pytest, respx.
- `src/pr_review_triage/classify.py` is **pure logic — no I/O**. GitHub access
  lives only in `api.py`. Never import `api` from `classify`.
- All GitHub state comparisons are case-insensitive (REST returns lowercase).
- New behavior: add the failing test first (`tests/`), then implement. Tests
  stay offline — API responses go in `tests/fixtures/`, wired in `conftest.py`.
- Fixtures use real GitHub REST shapes; see `docs/development.md` for the
  endpoint each fixture mirrors.
- Classification contract is `docs/triage-rules.md`. Change the contract →
  update that doc and the tests together.

## Skill packaging

- This repo is a striatum skill: `SKILL.md` is the entrypoint.
- `artifact.json` is committed and lists **runtime files only**:
  `SKILL.md`, `README.md`, `pyproject.toml`, `uv.lock`, `.python-version`,
  and `src/**`. CI (`.dagger/`, `.github/`, `dagger.*`, `go.work`,
  `.golangci.yml`), dev tooling (`.mega-linter.yml`, `.pre-commit-config.yaml`,
  `.gitignore`, `cspell.json`), `AGENTS.md`, `docs/`, and `tests/` are
  deliberately excluded. After changing tracked files, update `spec.files`
  accordingly and run `striatum validate`.
- Consequence: OCI/local-path packed installs carry no `tests/` or `docs/`.
  Development happens from a git checkout, which has everything.
- Users run the CLI via `uv run --project <skill-dir> pr-review-triage ...`;
  never document bare `pip`/`python` invocations.
- `.venv/` is never committed.

## Scope

- `--repo` has no default and never will. Do not add one.
- One repo per invocation.
- Reviewer defaults to the current `gh` user; `--reviewer` overrides.
