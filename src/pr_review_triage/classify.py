"""Pure triage classification logic. No I/O."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

FAILED_CHECK_CONCLUSIONS = {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT"}
MAX_CHECKS_LISTED = 15

CI_PASSED = "ci-passed"
MERGE_QUEUE_ADMISSION = "merge-queue-admission"

_RUN_ID_RE = re.compile(r"/runs/(\d+)")


@dataclass
class PR:
    """A pull request with the fields classification needs."""

    number: int
    title: str
    author: str
    url: str
    is_draft: bool
    review_decision: str | None
    labels: set[str]
    status_check_rollup: list[dict]


@dataclass
class Triage:
    """Classification verdict for one PR."""

    category: str  # draft | queued | changes_requested | ready | verify | failing
    ci_state: str  # Ready | Ready (stale badge) | Failing | Pending | Unknown
    failing_checks: list[str] = field(default_factory=list)
    overflow: int = 0
    notes: list[str] = field(default_factory=list)


def _norm(value: str | None) -> str:
    return (value or "").upper()


def find_ci_passed(pr: PR) -> dict | None:
    """Return the ci-passed commit status entry, if present."""
    for c in pr.status_check_rollup:
        if c.get("context") == CI_PASSED:
            return c
    return None


def parse_run_id(target_url: str | None) -> int | None:
    """Extract the Actions run id from a status target URL."""
    if not target_url:
        return None
    m = _RUN_ID_RE.search(target_url)
    return int(m.group(1)) if m else None


def _check_name(entry: dict) -> str:
    return entry.get("name") or entry.get("context") or "?"


def _conclusion_as_state(entry: dict) -> str | None:
    """Map a check run conclusion to an equivalent status state."""
    conclusion = _norm(entry.get("conclusion"))
    if conclusion in ("SUCCESS", "FAILURE", "NEUTRAL"):
        return conclusion
    if conclusion in ("ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED"):
        return "FAILURE"
    return conclusion


def _dedupe_cap(names: list[str]) -> tuple[list[str], int]:
    """Dedup preserving order, cap at MAX_CHECKS_LISTED, return overflow count."""
    seen: dict[str, None] = {}
    for n in names:
        seen.setdefault(n, None)
    unique = list(seen)
    return unique[:MAX_CHECKS_LISTED], max(0, len(unique) - MAX_CHECKS_LISTED)


def failing_check_names(pr: PR, exclude: set[str] | None = None) -> tuple[list[str], int]:
    """Dedup failing check names, cap at MAX_CHECKS_LISTED, return overflow count."""
    exclude = exclude or set()
    names = [
        _check_name(entry)
        for entry in pr.status_check_rollup
        if _norm(entry.get("conclusion") if "conclusion" in entry else entry.get("state"))
        in FAILED_CHECK_CONCLUSIONS
        and _check_name(entry) not in exclude
    ]
    return _dedupe_cap(names)


def is_queued(pr: PR) -> bool:
    """merge-queue-admission SUCCESS, or lgtm+approved labels with admission present.

    Admission is a commit status (context/state) on custom merge queues and can
    appear as a check run (name/conclusion) on GitHub-native merge queues.
    """
    admission = None
    for c in pr.status_check_rollup:
        if c.get("context") == MERGE_QUEUE_ADMISSION or c.get("name") == MERGE_QUEUE_ADMISSION:
            admission = c
            break
    if admission is None:
        return False
    state = admission.get("state")
    if state is None:
        state = _conclusion_as_state(admission)
    if _norm(state) == "SUCCESS":
        return True
    return {"lgtm", "approved"} <= {lbl.lower() for lbl in pr.labels}


def _all_checks_succeed(pr: PR) -> bool:
    return bool(pr.status_check_rollup) and all(
        _norm(c.get("conclusion") if "conclusion" in c else c.get("state")) == "SUCCESS"
        for c in pr.status_check_rollup
    )


def _run_resolution(run: dict | None) -> str:
    """Map a resolved Actions run to a named outcome.

    'unresolved' covers a missing/deleted run and any conclusion that is
    neither SUCCESS, null (in progress), nor FAILURE.
    """
    if run is None:
        return "unresolved"
    conclusion = _norm(run.get("conclusion")) or None
    if conclusion is None:
        return "in-progress"
    if conclusion == "SUCCESS":
        return "stale-success"
    if conclusion == "FAILURE":
        return "failed"
    return "unresolved"


def _triage_known_failed_run(
    rid: int,
    jobs_lookup: Callable[[int], list[str]],
    other_failing: list[str],
    other_overflow: int,
) -> Triage:
    """Run failed: report its failed jobs, else any rollup failures, else a note."""
    jobs, job_overflow = _dedupe_cap(jobs_lookup(rid))
    if jobs:
        # Jobs win, so every rollup failure stays hidden: count them into
        # the overflow alongside the dropped jobs.
        return Triage(
            "failing",
            "Failing",
            jobs,
            other_overflow + job_overflow + len(other_failing),
        )
    if other_failing:
        return Triage("failing", "Failing", other_failing, other_overflow)
    return Triage("failing", "Failing", notes=["failing run with no failed jobs"])


def _triage_failing_badge(
    badge: dict,
    pr: PR,
    run_lookup: Callable[[int], dict | None],
    jobs_lookup: Callable[[int], list[str]] | None,
) -> Triage:
    """Badge is FAILURE: resolve the linked Actions run to a verdict."""
    rid = parse_run_id(badge.get("target_url", ""))
    run = run_lookup(rid) if rid is not None else None
    # Rollup minus the badge itself, capped and counted independently.
    other_failing, other_overflow = failing_check_names(pr, exclude={CI_PASSED})

    resolution = _run_resolution(run)
    if resolution == "stale-success":
        return Triage(
            "ready",
            "Ready (stale badge)",
            notes=["stale ci-passed badge: latest run succeeded"],
        )
    if resolution == "in-progress":
        # Run still in progress; the badge predates it.
        return Triage("verify", "Pending", notes=["latest CI run still running"])
    # Conclusion is neither SUCCESS, null, nor FAILURE (deleted run, no id,
    # cancelled): fall back to the rollup. Run failed → job names.
    if resolution != "failed" or jobs_lookup is None:
        return Triage("failing", "Failing", other_failing, other_overflow)
    assert rid is not None
    return _triage_known_failed_run(rid, jobs_lookup, other_failing, other_overflow)


def _triage_with_badge(
    pr: PR,
    badge: dict,
    run_lookup: Callable[[int], dict | None],
    jobs_lookup: Callable[[int], list[str]] | None,
) -> Triage:
    state = _norm(badge.get("state"))
    if state == "SUCCESS":
        failing, _ = failing_check_names(pr)
        notes = ["ci-passed overrides other failing checks"] if failing else []
        return Triage("ready", "Ready", notes=notes)
    if state == "FAILURE":
        return _triage_failing_badge(badge, pr, run_lookup, jobs_lookup)
    if state == "PENDING":
        return Triage("verify", "Pending", notes=["CI still running"])
    return Triage("verify", "Pending", notes=["ci-passed state: " + state])


def _triage_without_badge(pr: PR) -> Triage:
    failing, overflow = failing_check_names(pr)
    if CI_PASSED in pr.labels:
        notes = ["ci-passed label overrides other failing checks"] if failing else []
        return Triage("ready", "Ready", notes=notes)
    if failing:
        return Triage("failing", "Failing", failing, overflow)
    if _all_checks_succeed(pr):
        return Triage("ready", "Ready")
    return Triage("verify", "Unknown", notes=["no ci-passed signal"])


def classify(
    pr: PR,
    run_lookup: Callable[[int], dict | None],
    jobs_lookup: Callable[[int], list[str]] | None = None,
) -> Triage:
    """Classify one PR per docs/triage-rules.md, first match wins."""
    if pr.is_draft:
        return Triage("draft", "Unknown", notes=["draft PR"])
    if is_queued(pr):
        return Triage("queued", "Unknown", notes=["already queued/approved"])
    if pr.review_decision == "CHANGES_REQUESTED":
        return Triage("changes_requested", "Unknown", notes=["your changes requested"])
    badge = find_ci_passed(pr)
    if badge is not None:
        return _triage_with_badge(pr, badge, run_lookup, jobs_lookup)
    return _triage_without_badge(pr)
