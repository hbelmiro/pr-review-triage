"""GitHub REST access via httpx. Auth token from gh CLI."""

from __future__ import annotations

import subprocess

import httpx

BASE_URL = "https://api.github.com"
PER_PAGE = 100
MAX_PAGES = 10


class GitHubError(RuntimeError):
    """Base error for GitHub API and authentication failures."""


class NotFoundError(GitHubError):
    """Resource does not exist (HTTP 404)."""


class RateLimitedError(GitHubError):
    """GitHub API rate limit exhausted (HTTP 403 with no remaining quota)."""


def _gh_token() -> str:
    """Return the gh CLI auth token. Empty string when unavailable."""
    try:
        out = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=True,
        )
    except OSError, subprocess.CalledProcessError:
        return ""
    return out.stdout.strip()


class GitHubAPI:
    """Thin GitHub REST client over httpx, authenticated by the gh CLI token."""

    def __init__(self, token: str | None = None) -> None:
        """Build the client; token defaults to the gh CLI token."""
        token = _gh_token() if token is None else token
        if not token:
            raise GitHubError("gh is not installed or not authenticated; run `gh auth login`")
        self._client = httpx.Client(
            base_url=BASE_URL,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            },
            timeout=30,
        )

    def _fetch(self, path: str, params: dict | None = None, expect: str = "dict") -> dict | list:
        """GET one path, raising typed errors for 401/404/rate limiting.

        Malformed 200 bodies (non-JSON, wrong shape) also raise GitHubError
        so every caller can degrade instead of leaking TypeError/ValueError.
        ``expect`` picks the shape: "dict" for object bodies, "list" for
        endpoints that return a bare array (pull reviews).
        """
        resp = self._client.get(path, params=params)
        if resp.status_code == 401:
            raise GitHubError("GitHub API returned 401; token rejected. Run `gh auth login`.")
        if resp.status_code == 404:
            raise NotFoundError(f"Not found: {path}")
        if resp.status_code == 429 or (
            resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0"
        ):
            raise RateLimitedError("GitHub API rate limit exhausted; wait and retry.")
        resp.raise_for_status()
        try:
            data = resp.json()
        except ValueError as exc:
            raise GitHubError(f"Unexpected response from {path}: body is not JSON") from exc
        if expect == "dict" and not isinstance(data, dict):
            raise GitHubError(f"Unexpected response shape from {path}: expected an object")
        if expect == "list" and not isinstance(data, list):
            raise GitHubError(f"Unexpected response shape from {path}: expected a list")
        return data

    def _get(self, path: str, params: dict | None = None) -> dict:
        """GET one path expecting an object body."""
        data = self._fetch(path, params=params, expect="dict")
        assert isinstance(data, dict)  # _fetch already validated the shape
        return data

    def _get_all(self, path: str, params: dict | None = None, list_key: str | None = None) -> list:
        """GET all pages (loops while a page is full, capped at MAX_PAGES)."""
        params = dict(params or {})
        params["per_page"] = PER_PAGE
        items: list = []
        for page in range(1, MAX_PAGES + 1):
            params["page"] = page
            data = self._fetch(path, params=params, expect="list" if list_key is None else "dict")
            if list_key is None:
                assert isinstance(data, list)
                batch = data
            else:
                assert isinstance(data, dict)
                if list_key not in data:
                    raise GitHubError(f"Unexpected response shape from {path}: no {list_key!r}")
                batch = data.get(list_key, [])
            items.extend(batch)
            if len(batch) < PER_PAGE:
                return items
        raise GitHubError(f"Pagination exceeded {MAX_PAGES} pages: {path}")

    def current_user(self) -> str:
        """Return the authenticated user login."""
        return self._get("/user")["login"]

    def search_prs(self, repo: str, reviewer: str) -> list[dict]:
        """Return open PRs requesting the reviewer, across all pages."""
        query = f"review-requested:{reviewer} is:pr is:open repo:{repo}"
        return self._get_all(
            "/search/issues",
            params={"q": query, "per_page": PER_PAGE},
            list_key="items",
        )

    def pull_detail(self, repo: str, number: int) -> dict:
        """Return the pull request detail for number."""
        return self._get(f"/repos/{repo}/pulls/{number}")

    def pull_reviews(self, repo: str, number: int) -> list[dict]:
        """Return all reviews for a PR, across all pages."""
        return self._get_all(f"/repos/{repo}/pulls/{number}/reviews")

    def changes_requested_by(self, repo: str, number: int) -> str | None:
        """Login of the reviewer whose latest non-COMMENT review is CHANGES_REQUESTED, else None."""
        last: dict[str, str] = {}
        for review in self.pull_reviews(repo, number):
            state = review.get("state", "").upper()
            if state == "COMMENTED":
                continue
            last[review.get("user", {}).get("login", "?")] = state
        for login, state in last.items():
            if state == "CHANGES_REQUESTED":
                return login
        return None

    def commit_statuses(self, repo: str, sha: str) -> list[dict]:
        """Return commit statuses reported on a head SHA."""
        return self._get(f"/repos/{repo}/commits/{sha}/status").get("statuses", [])

    def check_runs(self, repo: str, sha: str) -> list[dict]:
        """Return check runs reported on a head SHA, across all pages."""
        return self._get_all(
            f"/repos/{repo}/commits/{sha}/check-runs",
            params={"per_page": PER_PAGE},
            list_key="check_runs",
        )

    def actions_run(self, repo: str, run_id: int) -> dict | None:
        """Return the Actions run, or None when it was deleted."""
        try:
            return self._get(f"/repos/{repo}/actions/runs/{run_id}")
        except NotFoundError:
            return None

    def actions_jobs(self, repo: str, run_id: int) -> list[str]:
        """Return names of the run's failed jobs (case-insensitive conclusion)."""
        jobs = self._get_all(f"/repos/{repo}/actions/runs/{run_id}/jobs", list_key="jobs")
        return [
            j.get("name") or "?" for j in jobs if (j.get("conclusion") or "").upper() == "FAILURE"
        ]

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()
