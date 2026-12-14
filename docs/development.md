# Development

## Setup

```sh
uv sync --dev
```

Requires Python 3.14 (uv downloads the toolchain per `.python-version`).

## Commands

```sh
uv run pytest            # test suite (offline; GitHub API mocked with respx)
uv run pr-review-triage --repo OWNER/REPO   # real run
uv run ty check src      # type check (also enforced by MegaLinter as PYTHON_TY)
uv run ruff format .     # formatting (also enforced as PYTHON_RUFF_FORMAT)
uv lock --upgrade        # refresh all locked deps
```

## Testing approach

- `pytest` is the only test framework; `respx` mocks the `httpx` transport.
- All tests are offline: API responses come from `tests/fixtures/*.json` wired
  up in `tests/conftest.py`.
- Classification logic (`classify.py`) is pure: tests inject `run_lookup` /
  `jobs_lookup` callables — no HTTP at all.

### Refreshing fixtures

Fixtures mirror real GitHub REST shapes (lowercase states/conclusions):

| Fixture                                  | REST endpoint                                                            |
|------------------------------------------|--------------------------------------------------------------------------|
| `search_prs.json`                        | `GET /search/issues?q=review-requested:<user> is:pr is:open repo:<repo>` |
| `pull_details.json`, `reviews.json`      | `GET /repos/{o}/{r}/pulls/{n}`, `.../reviews`                            |
| `commit_statuses.json`                   | `GET /repos/{o}/{r}/commits/{sha}/status`                                |
| `check_runs_by_sha.json`                 | `GET /repos/{o}/{r}/commits/{sha}/check-runs` (per head SHA)             |
| `actions_run*.json`, `actions_jobs.json` | `GET /repos/{o}/{r}/actions/runs/{id}[/jobs]`                            |

Capture with `gh api <path>`, trim to the fields the code reads, and keep one
entry per scenario (green, stale badge, failing run, pending, queued).

## CI (Dagger)

All CI logic lives in the Dagger module at `.dagger/modules/ci` (Go SDK) —
`.github/workflows/ci.yml` is a thin `dagger/dagger-for-github` wrapper.
CI functions, runnable locally (needs `brew install dagger/tap/dagger`):

```sh
dagger call ci test   # uv sync --dev + pytest (uv container)
dagger call ci lint   # MegaLinter full flavor, diff vs main (amd64 image)
```

After editing the module's `main.go`, regenerate with `dagger generate -y`
(`dagger check --generated=true` fails CI on stale codegen).

Notes:
- Lint uses `oxsecurity/megalinter:beta` (full flavor) — it is the only
  stock image carrying both the Python linters and `GO_GOLANGCI_LINT` for
  the module's .go files. Beta is required because `PYTHON_TY` ships
  upstream on `main` only, no release tag carries it yet.
- The `beta` image is amd64-only; the module pins `linux/amd64`, so local
  arm64 runs go through emulation.
- **arm64 caveat:** `GO_GOLANGCI_LINT` inside the emulated container crashes
  (the Go runtime is unreliable under qemu: GC/modindex fatals). On local
  arm64 runs expect the GO linter to fail; lint the module Go code locally
  via the native pre-commit hook instead (golangci-lint runs natively). CI
  runners are native amd64 and unaffected.
- MegaLinter config still lives in `.mega-linter.yml`; the container reads
  it from the mounted workspace. Diff mode needs `.git`, which the module
  deliberately keeps in the source.
- The module replaces the image's go 1.26 (`/usr/lib/go`) with the
  checksum-verified toolchain `go.work` pins (dagger.io/dagger needs 1.27)
  and redirects `GOCACHE`/`GOMODCACHE`/`GOPATH` to fresh dirs — the image's
  go-1.26 caches panic the newer toolchain.
- golangci-lint runs on `.dagger/modules/ci` via the `./.dagger/...`
  pattern through the root `go.work` workspace; rules come from
  `.golangci.yml`.
- Hand-written module files are linted; only generated code
  (`cmd/`, `internal/`, `dagger.gen.go`) is excluded.

## Linting (pre-commit native mode)

MegaLinter config lives in `.mega-linter.yml` — `PYTHON_TY`, `PYTHON_RUFF`,
`PYTHON_RUFF_FORMAT`, `PYTHON_PYLINT`, `GO_GOLANGCI_LINT`, `SPELL_CSPELL`,
`COPYPASTE_JSCPD`, `JSON_JSONLINT`, `YAML_PRETTIER`. Native mode runs the same
set locally without Docker.

## Pre-commit

`.pre-commit-config.yaml` runs MegaLinter native mode on changed files at each
commit. One-time setup:

```sh
npx mega-linter-runner@beta --install-linters --release beta  # install native linter tools
uvx pre-commit install                                       # activate the hook
```

The hook passes `--trust-repo-commands` so `PYTHON_TY_PRE_COMMANDS` from
`.mega-linter.yml` can install project dependencies into ty's isolated venv;
without them ty cannot resolve third-party imports. CI needs no trust flag —
Docker mode installs deps itself.

Upstream has not yet tagged a release shipping the `megalinter-native-*`
hooks (they exist on `main`/beta only), so the config defines a local hook
mirroring the official one. When a tag includes them, switch to
`repo: https://github.com/oxsecurity/megalinter`.

## Dependency updates

Dependabot with the `uv` ecosystem: daily schedule, grouped updates, all
dependency types (`.github/dependabot.yml`). The uv ecosystem reads
`pyproject.toml` and refreshes `uv.lock` alongside each bump.
