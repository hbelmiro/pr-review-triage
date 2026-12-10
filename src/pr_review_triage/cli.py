"""CLI entrypoint. Triage PRs requesting a reviewer's review on one repo."""

from __future__ import annotations

import re
import sys

import httpx
import typer

from pr_review_triage.api import GitHubAPI, GitHubError
from pr_review_triage.classify import PR, Triage, classify
from pr_review_triage.render import render_json, render_markdown

app = typer.Typer(add_completion=False)

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REVIEWER_RE = re.compile(r"^[A-Za-z0-9-]+$")


def _fail(msg: str) -> None:
    typer.secho(msg, fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


def _triage_item(api: GitHubAPI, repo: str, item: dict, requester: str) -> tuple[PR, Triage]:
    """Fetch data for one PR and classify it. Per-PR errors degrade to verify."""
    number = item.get("number", 0)
    pr = PR(
        number=number,
        title=item.get("title", f"PR {number}"),
        author=(item.get("user") or {}).get("login", "?"),
        url=item.get("html_url", ""),
        is_draft=item.get("draft", False),
        review_decision=None,
        labels={
            lbl["name"]
            for lbl in (item.get("labels") or [])
            if isinstance(lbl, dict) and "name" in lbl
        },
        status_check_rollup=[],
    )
    try:
        detail = api.pull_detail(repo, number)
        sha = detail["head"]["sha"]
        pr.is_draft = detail.get("draft", False)
        requested_by = api.changes_requested_by(repo, number)
        if requested_by is not None:
            pr.review_decision = "CHANGES_REQUESTED"
        pr.status_check_rollup = list(api.commit_statuses(repo, sha)) + list(
            api.check_runs(repo, sha)
        )
        triage = classify(
            pr,
            run_lookup=lambda rid: api.actions_run(repo, rid),
            jobs_lookup=lambda rid: api.actions_jobs(repo, rid),
        )
        if pr.review_decision == "CHANGES_REQUESTED":
            assert requested_by is not None
            if requested_by == requester:
                note = "your changes requested"
            else:
                note = f"changes requested by {requested_by}"
            triage.notes = [note if n == "your changes requested" else n for n in triage.notes]
        return pr, triage
    except (GitHubError, httpx.HTTPError, KeyError, TypeError) as exc:
        return pr, Triage("verify", "Unknown", notes=[f"lookup failed: {exc}"])


@app.command()
def main(
    repo: str = typer.Option(..., help="Repository as OWNER/REPO. Required, no default."),
    reviewer: str | None = typer.Option(None, help="Reviewer login. Defaults to current gh user."),
    as_json: bool = typer.Option(False, "--json", help="Emit classification as JSON."),
) -> None:
    """Triage open PRs requesting a review on one repo and print the table."""
    if not repo or not REPO_RE.match(repo):
        typer.secho(
            f"Invalid repo: {repo!r}. Expected OWNER/REPO.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(2)
    if reviewer is not None and not REVIEWER_RE.match(reviewer):
        typer.secho(
            f"Invalid reviewer login: {reviewer!r}.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(2)

    try:
        api = GitHubAPI()
    except GitHubError as exc:
        _fail(str(exc))

    who: str = ""
    rows: list = []
    try:
        who = reviewer or api.current_user()
        items = api.search_prs(repo, who)
        for item in items:
            rows.append(_triage_item(api, repo, item, who))
    except GitHubError as exc:
        _fail(str(exc))
    except httpx.HTTPError as exc:
        _fail(f"GitHub request failed: {exc}")
    finally:
        api.close()

    if as_json:
        typer.echo(render_json(rows))
    else:
        typer.echo(render_markdown(repo, who, rows))


if __name__ == "__main__":
    sys.exit(app())
