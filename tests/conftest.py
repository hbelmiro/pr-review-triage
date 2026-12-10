"""Shared fixtures: respx-mocked GitHub API and fixture loader."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

FIXTURES = Path(__file__).parent / "fixtures"

REPO = "example/repo"
BASE = "https://api.github.com"


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.fixture
def api_mock(monkeypatch):
    """Mock gh token + GitHub REST endpoints from fixtures."""
    from pr_review_triage import api

    monkeypatch.setattr(api, "_gh_token", lambda: "test-token")

    statuses = load("commit_statuses")
    details = load("pull_details")
    reviews = load("reviews")
    check_runs = load("check_runs_by_sha")
    run_1005 = load("actions_run")
    # Only run 1005 (eee555's red badge) is ever fetched: the green-badge and
    # queued PRs never reach run_lookup, and PR 1806 short-circuits as
    # changes_requested first. Other ids fall through to the in_progress
    # default below — fixture entries here would be dead.
    runs = {"1005": run_1005}

    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        mock.get("/user").respond(json=load("user_login"))
        mock.get(path__regex=r"/search/issues").respond(json=load("search_prs"))

        def pull_route(request: httpx.Request) -> httpx.Response:
            num = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=details[num])

        mock.get(path__regex=r"/pulls/\d+$").mock(side_effect=pull_route)

        def reviews_route(request: httpx.Request) -> httpx.Response:
            num = request.url.path.split("/")[-2]
            return httpx.Response(200, json=reviews[num])

        mock.get(path__regex=r"/pulls/\d+/reviews$").mock(side_effect=reviews_route)

        def status_route(request: httpx.Request) -> httpx.Response:
            sha = request.url.path.split("/")[-2]
            return httpx.Response(200, json=statuses.get(sha, {"state": "pending", "statuses": []}))

        mock.get(path__regex=r"/commits/[0-9a-f]+/status$").mock(side_effect=status_route)

        def check_runs_route(request: httpx.Request) -> httpx.Response:
            sha = request.url.path.split("/")[-2]
            return httpx.Response(
                200, json={"total_count": 0, "check_runs": check_runs.get(sha, [])}
            )

        mock.get(path__regex=r"/commits/[0-9a-f]+/check-runs$").mock(side_effect=check_runs_route)

        def run_route(request: httpx.Request) -> httpx.Response:
            rid = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(
                200, json=runs.get(rid, {"conclusion": None, "status": "in_progress"})
            )

        mock.get(path__regex=r"/actions/runs/\d+$").mock(side_effect=run_route)

        def jobs_route(request: httpx.Request) -> httpx.Response:
            rid = request.url.path.split("/")[-2]
            if rid == "1005":
                return httpx.Response(200, json=load("actions_jobs"))
            return httpx.Response(200, json={"total_count": 0, "jobs": []})

        mock.get(path__regex=r"/actions/runs/\d+/jobs$").mock(side_effect=jobs_route)
        yield mock
