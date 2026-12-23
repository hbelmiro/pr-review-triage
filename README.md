# pr-review-triage

A striatum-compatible agent skill that triages open pull requests on a GitHub
repository where you are a requested reviewer, classifying each PR as ready for
review or not — with CI state, stale-badge resolution, and failing-check
summaries.

## What it does

Given `--repo OWNER/REPO`, it lists every open PR with you as a requested
reviewer and classifies it:

| Category | Meaning | Need review |
|---|---|---|
| Ready | CI green on the head SHA | yes |
| Ready (stale badge) | `ci-passed` badge is FAILURE but the linked Actions run succeeded | yes |
| Verify | CI pending, no signal, or ambiguous | yes |
| Failing | CI red, with deduped failing-check names | investigate first |
| Queued — no review needed | merge-queue admission succeeded, or `lgtm` + `approved` labels with a queue candidate | no |
| Your changes requested | your CHANGES_REQUESTED review is the blocker | no (waiting on author) |
| Changes requested | another reviewer's CHANGES_REQUESTED review is the blocker (footnote names them) | no (waiting on author) |
| Draft | draft PR | no |

Output is a markdown table in category order; the agent then re-sorts it by
importance first, then size, and adds a Size column before relaying it in
chat (with `--json`, output is relayed as-is).

## Install

Install the striatum CLI first: [github.com/hbelmiro/striatum](https://github.com/hbelmiro/striatum)
(`brew install hbelmiro/striatum/striatum`).

```sh
striatum install --target <cursor|claude|codex> git:https://github.com/hbelmiro/pr-review-triage.git@main
```

The `--target` value selects which agent's skill directory the skill is
installed into. An `artifact.json` manifest is committed at the skill root, so
`striatum pack`, OCI, and local-path installs work out of the box.

Prerequisites (one-time):

- [uv](https://docs.astral.sh/uv/) installed
- `gh` installed and authenticated (`gh auth login`) — the CLI reads its token

## Usage

Ask your agent: *"triage the PRs requesting my review on kubeflow/pipelines"*.
The agent runs:

```sh
uv run --project <skill-dir> pr-review-triage --repo kubeflow/pipelines
```

Options:

```sh
uv run --project <skill-dir> pr-review-triage --repo OWNER/REPO [--reviewer USER] [--json]
```

- `--repo` — required, `OWNER/REPO`, no default
- `--reviewer` — defaults to the current `gh` user
- `--json` — machine-readable classification instead of markdown

Dependency handling is invisible: `uv run` bootstraps the project venv from the
committed lockfile on first invocation.

## Development

See [docs/development.md](docs/development.md). Tests: `uv run pytest`.
Classification contract: [docs/triage-rules.md](docs/triage-rules.md).
Agent conventions: [AGENTS.md](AGENTS.md).
