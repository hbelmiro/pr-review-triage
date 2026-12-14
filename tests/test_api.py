"""Direct API-layer tests: pagination, error paths, token fallback, filtering."""

from __future__ import annotations

import subprocess

import httpx
import pytest
import respx

from pr_review_triage import api as api_mod
from pr_review_triage.api import GitHubAPI, GitHubError, NotFoundError, RateLimitedError

BASE = "https://api.github.com"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api_mod, "_gh_token", lambda: "test-token")
    api = GitHubAPI()
    yield api
    api.close()


def with_respx(**kw):
    return respx.mock(base_url=BASE, assert_all_called=False, **kw)


def test_token_fallback_on_missing_gh(monkeypatch):
    def boom(*_a, **_kw):
        raise OSError("no gh")

    monkeypatch.setattr(subprocess, "run", boom)
    assert api_mod._gh_token() == ""


def test_token_fallback_on_gh_failure(monkeypatch):
    def boom(*_a, **_kw):
        raise subprocess.CalledProcessError(1, "gh")

    monkeypatch.setattr(subprocess, "run", boom)
    assert api_mod._gh_token() == ""


def test_empty_token_rejected(monkeypatch):
    monkeypatch.setattr(api_mod, "_gh_token", lambda: "")
    with pytest.raises(GitHubError, match="gh auth login"):
        GitHubAPI()


def test_404_raises_typed_not_found(client):
    with with_respx() as mock:
        mock.get("/repos/o/r/pulls/1").respond(status_code=404, json={})
        with pytest.raises(NotFoundError):
            client.pull_detail("o/r", 1)


def test_actions_run_404_returns_none(client):
    with with_respx() as mock:
        mock.get("/repos/o/r/actions/runs/9").respond(status_code=404, json={})
        assert client.actions_run("o/r", 9) is None


def test_401_raises_auth_error(client):
    with with_respx() as mock:
        mock.get("/user").respond(status_code=401, json={})
        with pytest.raises(GitHubError, match="401"):
            client.current_user()


def test_invalid_json_200_raises_typed(client):
    """A 200 with a non-JSON body must degrade, not crash the run."""
    with with_respx() as mock:
        mock.get("/user").respond(status_code=200, content=b"<html>proxy page</html>")
        with pytest.raises(GitHubError, match="Unexpected response"):
            client.current_user()


def test_non_dict_200_raises_typed(client):
    """A 200 with a non-dict body must degrade, not raise TypeError later."""
    with with_respx() as mock:
        mock.get("/user").respond(json=[])
        with pytest.raises(GitHubError, match="Unexpected response shape"):
            client.current_user()


def test_list_endpoint_dict_body_raises_typed(client):
    """pull_reviews given a dict body (error-shaped 200) must not extend keys."""
    with with_respx() as mock:
        mock.get(path__regex=r"/pulls/1/reviews$").respond(json={"message": "nope"})
        with pytest.raises(GitHubError, match="Unexpected response shape"):
            client.pull_reviews("o/r", 1)


def test_actions_job_missing_name_falls_back(client):
    with with_respx() as mock:
        mock.get(path__regex=r"/actions/runs/1/jobs$").respond(
            json={"jobs": [{"conclusion": "failure"}, {"name": "bad", "conclusion": "FAILURE"}]}
        )
        assert client.actions_jobs("o/r", 1) == ["?", "bad"]


def test_actions_jobs_conclusion_case_insensitive(client):
    with with_respx() as mock:
        mock.get(path__regex=r"/actions/runs/1/jobs$").respond(
            json={"jobs": [{"name": "lower-job", "conclusion": "failure"}]}
        )
        assert client.actions_jobs("o/r", 1) == ["lower-job"]


def test_auth_header_carries_token(client):
    with with_respx() as mock:
        mock.get("/user").respond(json={"login": "x"})
        client.current_user()
        token_route = mock.get("/user")
        assert token_route.calls[0].request.headers["Authorization"] == "Bearer test-token"


def test_changes_requested_by_per_reviewer_semantics(client):
    """Per-reviewer latest: B approving later does not clear A's changes request."""
    with with_respx() as mock:
        mock.get(path__regex=r"/pulls/1/reviews$").respond(
            json=[
                {"user": {"login": "a"}, "state": "CHANGES_REQUESTED"},
                {"user": {"login": "b"}, "state": "APPROVED"},
            ]
        )
        assert client.changes_requested_by("o/r", 1) == "a"


def test_403_rate_limited_raises_typed(client):
    with with_respx() as mock:
        mock.get("/user").respond(status_code=403, headers={"X-RateLimit-Remaining": "0"}, json={})
        with pytest.raises(RateLimitedError, match="rate limit"):
            client.current_user()


def test_other_403_passes_through(client):
    with with_respx() as mock:
        mock.get("/user").respond(status_code=403, json={})
        with pytest.raises(httpx.HTTPStatusError):
            client.current_user()


def test_pagination_loops_until_short_page(client):
    with with_respx() as mock:
        full = [{"id": i} for i in range(api_mod.PER_PAGE)]
        short = [{"id": api_mod.PER_PAGE}]

        def route(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params["page"])
            assert request.url.params["per_page"] == str(api_mod.PER_PAGE)
            return httpx.Response(200, json={"items": full if page == 1 else short})

        mock.get(path__regex=r"/search/issues").mock(side_effect=route)
        items = client.search_prs("o/r", "someone")
        assert len(items) == api_mod.PER_PAGE + 1


def test_check_runs_paginated_with_list_key(client):
    with with_respx() as mock:
        page1 = [{"name": f"check-{i}"} for i in range(api_mod.PER_PAGE)]
        page2 = [{"name": "check-final"}]

        def route(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params["page"])
            return httpx.Response(200, json={"check_runs": page1 if page == 1 else page2})

        mock.get(path__regex=r"/commits/x/check-runs$").mock(side_effect=route)
        runs = client.check_runs("o/r", "x")
        assert len(runs) == api_mod.PER_PAGE + 1


def test_actions_jobs_filters_failures(client):
    with with_respx() as mock:
        mock.get(path__regex=r"/actions/runs/1/jobs$").respond(
            json={
                "jobs": [
                    {"name": "ok-job", "conclusion": "success"},
                    {"name": "bad-job", "conclusion": "failure"},
                ]
            }
        )
        assert client.actions_jobs("o/r", 1) == ["bad-job"]


def test_changes_requested_by_latest_review_wins(client):
    with with_respx() as mock:
        mock.get(path__regex=r"/pulls/1/reviews$").respond(
            json=[
                {"user": {"login": "x"}, "state": "CHANGES_REQUESTED"},
                {"user": {"login": "x"}, "state": "APPROVED"},
                {"user": {"login": "y"}, "state": "COMMENTED"},
            ]
        )
        assert client.changes_requested_by("o/r", 1) is None


def test_changes_requested_by_ignores_commented(client):
    with with_respx() as mock:
        mock.get(path__regex=r"/pulls/1/reviews$").respond(
            json=[
                {"user": {"login": "x"}, "state": "APPROVED"},
                {"user": {"login": "y"}, "state": "COMMENTED"},
            ]
        )
        assert client.changes_requested_by("o/r", 1) is None


def test_pagination_stops_on_exact_per_page_total(client):
    with with_respx() as mock:
        state = {"page": 0}

        def route(request: httpx.Request) -> httpx.Response:
            state["page"] += 1
            assert request.url.params["page"] == str(state["page"])
            batch = [{"id": i} for i in range(api_mod.PER_PAGE)] if state["page"] == 1 else []
            return httpx.Response(200, json={"items": batch})

        mock.get(path__regex=r"/search/issues").mock(side_effect=route)
        assert len(client.search_prs("o/r", "x")) == api_mod.PER_PAGE


def test_pagination_cap_aborts(client):
    with with_respx() as mock:
        full = [{"id": i} for i in range(api_mod.PER_PAGE)]

        def route(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"items": full})  # ignores page

        mock.get(path__regex=r"/search/issues").mock(side_effect=route)
        with pytest.raises(api_mod.GitHubError, match="Pagination"):
            client.search_prs("o/r", "x")


def test_429_raises_rate_limited(client):
    with with_respx() as mock:
        mock.get("/user").respond(status_code=429, json={})
        with pytest.raises(RateLimitedError):
            client.current_user()


def test_gh_token_happy_path_strips(monkeypatch):
    class FakeRun:
        stdout = "ghp_token\n"

    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: FakeRun(), raising=True)
    assert api_mod._gh_token() == "ghp_token"


def test_changes_requested_by_returns_login(client):
    with with_respx() as mock:
        mock.get(path__regex=r"/pulls/1/reviews$").respond(
            json=[
                {"user": {"login": "a"}, "state": "APPROVED"},
                {"user": {"login": "b"}, "state": "CHANGES_REQUESTED"},
            ]
        )
        assert client.changes_requested_by("o/r", 1) == "b"


def test_changes_requested_by_none_when_no_blocker(client):
    with with_respx() as mock:
        mock.get(path__regex=r"/pulls/1/reviews$").respond(
            json=[{"user": {"login": "a"}, "state": "APPROVED"}]
        )
        assert client.changes_requested_by("o/r", 1) is None


def test_changes_requested_by_case_insensitive_states(client):
    with with_respx() as mock:
        mock.get(path__regex=r"/pulls/1/reviews$").respond(
            json=[
                {"user": {"login": "x"}, "state": "commented"},
                {"user": {"login": "y"}, "state": "changes_requested"},
            ]
        )
        assert client.changes_requested_by("o/r", 1) == "y"


def test_missing_list_key_raises_shape_error(client):
    with with_respx() as mock:
        mock.get(path__regex=r"/search/issues").respond(json={"unexpected": []})
        with pytest.raises(api_mod.GitHubError, match="no 'items'"):
            client.search_prs("o/r", "x")


def test_5xx_propagates_httpx_error(client):
    with with_respx() as mock:
        mock.get("/user").respond(status_code=500, json={})
        with pytest.raises(httpx.HTTPStatusError):
            client.current_user()
