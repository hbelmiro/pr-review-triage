"""Red-phase CLI tests: argument validation, reviewer default, API plumbing, exit codes."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from pr_review_triage.cli import app

runner = CliRunner()


def test_repo_missing_exits_2():
    result = runner.invoke(app, [])
    assert result.exit_code == 2


@pytest.mark.parametrize("bad", ["foo", "a/b/c", "", "/repo", "owner/"])
def test_repo_malformed_exits_2(bad):
    result = runner.invoke(app, ["--repo", bad])
    assert result.exit_code == 2
    assert f"Invalid repo: {bad!r}" in (result.stderr or result.output)


def test_default_reviewer_uses_current_user(api_mock):
    result = runner.invoke(app, ["--repo", "example/repo"])
    assert result.exit_code == 0, result.output
    assert "(reviewer: hbelmiro" in result.output


def test_flag_reviewer_skips_user_lookup(api_mock):
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "someone"])
    assert result.exit_code == 0, result.output
    assert "(reviewer: someone" in result.output
    # A reviewer flag must bypass the /user lookup entirely.
    user_route = api_mock.get("/user")
    assert not user_route.called


def test_end_to_end_classification(api_mock):
    """Fixture repo classifies to the expected categories."""
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code == 0, result.output
    out = result.output

    def row(number):
        return next(ln for ln in out.splitlines() if ln.startswith(f"| [{number}]("))

    assert "| Ready |" in row(1801)
    assert "| Queued" in row(1802)
    assert "| Draft |" in row(1803)
    assert "Your changes requested" in row(1804)
    assert "| Failing |" in row(1805)
    # 1806 blocked by another reviewer: note names them, not "your"
    assert "changes requested by someone-else" in out
    assert "changes requested by hbelmiro" not in out


def test_ci_cell_matches_json_ci_state(api_mock):
    md = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"]).output
    js = json.loads(
        runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro", "--json"]).output
    )
    for row in js:
        cell = next(ln for ln in md.splitlines() if ln.startswith(f"| [{row['number']}]("))
        assert row["ci_state"] in cell


def test_check_runs_are_per_sha(api_mock):
    """Per-SHA check runs must not leak across head SHAs.

    PR 1801 has failing check runs behind a green badge (override note);
    PR 1802's sha has none.
    """
    out = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"]).output
    assert "1801: ci-passed overrides other failing checks" in out
    assert "- 1802: already queued/approved" in out
    assert out.count("1802:") == 1  # queued note only — no failing checks from 1801's sha
    assert out.count("sdk-unit-tests (3.10)") == 1  # 1801's sha only


def test_json_output_schema(api_mock):
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro", "--json"])
    assert result.exit_code == 0, result.output
    rows = json.loads(result.output)
    assert isinstance(rows, list) and len(rows) == 6
    row = rows[0]
    assert set(row) == {
        "number",
        "title",
        "author",
        "url",
        "category",
        "ci_state",
        "failing_checks",
        "overflow",
        "notes",
    }


def test_zero_prs_exit_0_with_message(api_mock, monkeypatch):
    from pr_review_triage import api

    monkeypatch.setattr(api.GitHubAPI, "search_prs", lambda _self, _repo, _reviewer: [])
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code == 0
    assert "No open PRs" in result.output


def test_repo_not_found_exits_nonzero(api_mock, monkeypatch):
    from pr_review_triage import api

    def boom(_self, _repo, _reviewer):
        raise api.GitHubError("Not found: /search/issues")

    monkeypatch.setattr(api.GitHubAPI, "search_prs", boom)
    result = runner.invoke(app, ["--repo", "ghost/nothing", "--reviewer", "hbelmiro"])
    assert result.exit_code != 0


def test_auth_failure_exits_nonzero(api_mock, monkeypatch):
    from pr_review_triage import api

    monkeypatch.setattr(api, "_gh_token", lambda: "")
    result = runner.invoke(app, ["--repo", "example/repo"])
    assert result.exit_code != 0
    assert "gh" in result.output.lower() or "auth" in result.output.lower()


@pytest.mark.parametrize("bad", ["x is:closed", "a b", "user/å", ""])
def test_malformed_reviewer_exits_2(bad):
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", bad])
    assert result.exit_code == 2
    assert f"Invalid reviewer login: {bad!r}" in (result.stderr or result.output)


def test_minimal_search_item_degrades_to_verify(api_mock, monkeypatch):
    """A search item missing title/user/html_url still yields a row, not a crash."""
    from pr_review_triage import api

    monkeypatch.setattr(
        api.GitHubAPI, "search_prs", lambda _self, _repo, _reviewer: [{"number": 99}]
    )
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code == 0, result.output
    assert "PR 99" in result.output  # synthesized title
    assert "lookup failed" in result.output  # pull_detail 404 degraded the row


def test_null_user_and_plain_string_labels_degrade(api_mock, monkeypatch):
    """user: null and string-shaped labels must not crash the whole run."""
    from pr_review_triage import api

    monkeypatch.setattr(
        api.GitHubAPI,
        "search_prs",
        lambda _self, _repo, _reviewer: [
            {"number": 42, "user": None, "labels": ["lgtm", "name-in-string"]}
        ],
    )
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code == 0, result.output
    assert "42" in result.output  # row present
    assert "lookup failed" in result.output  # detail lookup degraded, run survived


def test_json_with_zero_prs_emits_empty_list(api_mock, monkeypatch):
    from pr_review_triage import api

    monkeypatch.setattr(api.GitHubAPI, "search_prs", lambda _self, _repo, _reviewer: [])
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output) == []


def test_pr_lookup_failure_degrades_to_verify(api_mock, monkeypatch):
    """A 404 on one PR's detail must not abort the whole run."""
    from pr_review_triage import api

    boom = api.GitHubError("Not found: /pulls/1801")
    real_detail = api.GitHubAPI.pull_detail

    def detail(self, repo, number):
        if number == 1801:
            raise boom
        return real_detail(self, repo, number)

    monkeypatch.setattr(api.GitHubAPI, "pull_detail", detail)
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code == 0, result.output
    assert "1801" in result.output  # row still present
    assert "lookup failed" in result.output
    # other PRs still classified
    assert "1802" in result.output


def test_classify_time_lookup_failure_degrades_to_verify(api_mock, monkeypatch):
    """actions_jobs failing mid-classification must degrade, not abort the run."""
    from pr_review_triage import api

    monkeypatch.setattr(
        api.GitHubAPI,
        "actions_jobs",
        lambda _self, _repo, _run_id: (_ for _ in ()).throw(api.NotFoundError("Not found")),
    )
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code == 0, result.output
    # PR 1805 (badge failure, run 1005 failure) degrades to verify
    assert "1805" in result.output
    assert "lookup failed" in result.output
    # other PRs still classified
    assert "1801" in result.output


def test_httpx_error_branch_exits_nonzero(api_mock, monkeypatch):
    import httpx

    def boom(_self, _repo, _reviewer):
        raise httpx.ConnectError("no network")

    from pr_review_triage import api

    monkeypatch.setattr(api.GitHubAPI, "search_prs", boom)
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code != 0
    assert "GitHub request failed" in result.output


def test_json_notes_reflect_attribution_rewrite(api_mock):
    """JSON output must carry the rewritten attribution note, not the pre-rewrite one."""
    rows = json.loads(
        runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro", "--json"]).output
    )
    by_number = {r["number"]: r for r in rows}
    assert "your changes requested" in by_number[1804]["notes"]
    assert "changes requested by someone-else" in by_number[1806]["notes"]
    assert "changes requested by someone-else" not in by_number[1804]["notes"]


def test_per_pr_httpx_error_degrades_to_verify(api_mock, monkeypatch):
    import httpx

    from pr_review_triage import api

    monkeypatch.setattr(
        api.GitHubAPI,
        "pull_detail",
        lambda _self, _repo, _number: (_ for _ in ()).throw(httpx.ConnectError("boom")),
    )
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code == 0, result.output
    assert "lookup failed" in result.output


def test_per_pr_malformed_detail_degrades_to_verify(api_mock, monkeypatch):
    """Missing head.sha (KeyError) and non-dict detail (TypeError) per PR."""
    from pr_review_triage import api

    monkeypatch.setattr(api.GitHubAPI, "pull_detail", lambda _self, _repo, _number: {})
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code == 0, result.output
    assert "lookup failed" in result.output

    monkeypatch.setattr(api.GitHubAPI, "pull_detail", lambda _self, _repo, _number: None)
    result = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"])
    assert result.exit_code == 0, result.output
    assert "lookup failed" in result.output


def test_changes_requested_status_label_by_attribution(api_mock):
    out = runner.invoke(app, ["--repo", "example/repo", "--reviewer", "hbelmiro"]).output
    row_1804 = next(ln for ln in out.splitlines() if ln.startswith("| [1804]("))
    row_1806 = next(ln for ln in out.splitlines() if ln.startswith("| [1806]("))
    assert "Your changes requested" in row_1804
    assert "Your changes requested" not in row_1806
    assert "Changes requested" in row_1806
