"""Red-phase tests for pure classification logic (triage contract items 3-16)."""

from __future__ import annotations

import typing

from pr_review_triage.classify import (
    MAX_CHECKS_LISTED,
    PR,
    classify,
    failing_check_names,
    find_ci_passed,
    is_queued,
    parse_run_id,
)


def make_pr(**over: object) -> PR:
    defaults: dict[str, object] = {
        "number": 1,
        "title": "t",
        "author": "a",
        "url": "u",
        "is_draft": False,
        "review_decision": None,
        "labels": set(),
        "status_check_rollup": [],
    }
    defaults.update(over)
    return PR(**typing.cast(dict[str, typing.Any], defaults))


def status(context, state, url=""):
    return {"context": context, "state": state, "target_url": url}


def check(name, conclusion):
    return {"name": name, "conclusion": conclusion}


def no_lookup(_run_id):
    return None


def test_draft_is_draft():
    t = classify(make_pr(is_draft=True), no_lookup)
    assert t.category == "draft"


def test_merge_queue_admission_success_is_queued():
    pr = make_pr(status_check_rollup=[status("merge-queue-admission", "success")])
    assert is_queued(pr)
    assert classify(pr, no_lookup).category == "queued"


def test_lgtm_and_approved_labels_with_admission_is_queued():
    pr = make_pr(
        labels={"lgtm", "approved"},
        status_check_rollup=[status("merge-queue-admission", "pending")],
    )
    assert is_queued(pr)
    assert classify(pr, no_lookup).category == "queued"


def test_admission_pending_alone_is_not_queued():
    pr = make_pr(status_check_rollup=[status("merge-queue-admission", "pending")])
    assert not is_queued(pr)


def test_lgtm_without_approved_label_is_not_queued():
    pr = make_pr(
        labels={"lgtm"},
        status_check_rollup=[status("merge-queue-admission", "pending")],
    )
    assert not is_queued(pr)


def test_changes_requested_category():
    t = classify(make_pr(review_decision="CHANGES_REQUESTED"), no_lookup)
    assert t.category == "changes_requested"
    assert "your changes requested" in t.notes


def test_ci_passed_success_is_ready():
    """SUCCESS badge → ready, case-insensitively, skips harmless extras."""
    for state in ("success", "SUCCESS"):
        pr = make_pr(
            status_check_rollup=[
                status("ci-passed", state),
                status("tide", "pending"),
                check("x", "CANCELLED"),
            ]
        )
        t = classify(pr, no_lookup)
        assert t.category == "ready"
        assert t.ci_state == "Ready"


def test_ci_passed_label_without_context_is_ready():
    t = classify(make_pr(labels={"ci-passed"}), no_lookup)
    assert t.category == "ready"


def test_ci_passed_pending_is_verify():
    t = classify(make_pr(status_check_rollup=[status("ci-passed", "pending")]), no_lookup)
    assert t.category == "verify"
    assert t.ci_state == "Pending"


def test_stale_badge_run_success_is_ready_with_note():
    pr = make_pr(
        status_check_rollup=[status("ci-passed", "failure", "https://x/actions/runs/1003")]
    )
    t = classify(pr, lambda _rid: {"conclusion": "success"})
    assert t.category == "ready"
    assert t.ci_state == "Ready (stale badge)"
    assert any("stale" in n for n in t.notes)


def test_stale_badge_run_failure_is_failing_with_jobs():
    pr = make_pr(
        status_check_rollup=[status("ci-passed", "failure", "https://x/actions/runs/1005")]
    )
    t = classify(
        pr,
        lambda _rid: {"conclusion": "failure"},
        jobs_lookup=lambda _rid: ["sdk-unit-tests (3.10)"],
    )
    assert t.category == "failing"
    assert t.failing_checks == ["sdk-unit-tests (3.10)"]


def test_failing_run_without_failed_jobs_notes_it():
    pr = make_pr(status_check_rollup=[status("ci-passed", "failure", "https://x/actions/runs/7")])
    t = classify(pr, lambda _rid: {"conclusion": "failure"}, jobs_lookup=lambda _rid: [])
    assert t.category == "failing"
    assert any("no failed jobs" in n for n in t.notes)


def test_no_ci_passed_failing_checks_are_failing():
    pr = make_pr(status_check_rollup=[check("backend-tests", "failure"), check("ok", "success")])
    t = classify(pr, no_lookup)
    assert t.category == "failing"
    assert t.failing_checks == ["backend-tests"]


def test_no_ci_passed_all_success_is_ready():
    pr = make_pr(status_check_rollup=[check("backend-tests", "success")])
    t = classify(pr, no_lookup)
    assert t.category == "ready"


def test_no_ci_passed_empty_rollup_is_verify():
    t = classify(make_pr(), no_lookup)
    assert t.category == "verify"
    assert t.ci_state == "Unknown"


def test_skipped_checkrun_is_not_failure():
    pr = make_pr(status_check_rollup=[check("queue-dispatch-guard", "skipped")])
    names, _ = failing_check_names(pr)
    assert names == []
    assert classify(pr, no_lookup).category == "verify"


def test_cancelled_checkrun_is_failure():
    pr = make_pr(status_check_rollup=[check("sdk-tests (3.13)", "cancelled")])
    names, _ = failing_check_names(pr)
    assert names == ["sdk-tests (3.13)"]
    assert classify(pr, no_lookup).category == "failing"


def test_failing_checks_capped_at_15_with_overflow():
    rollup = [check(f"check-{i}", "failure") for i in range(20)]
    names, overflow = failing_check_names(make_pr(status_check_rollup=rollup))
    assert len(names) == MAX_CHECKS_LISTED
    assert overflow == 5


def test_failing_checks_at_cap_plus_one():
    rollup = [check(f"check-{i}", "failure") for i in range(16)]
    names, overflow = failing_check_names(make_pr(status_check_rollup=rollup))
    assert len(names) == MAX_CHECKS_LISTED
    assert overflow == 1


def test_queued_labels_case_insensitive():
    pr = make_pr(
        labels={"LGTM", "Approved"},
        status_check_rollup=[status("merge-queue-admission", "pending")],
    )
    assert is_queued(pr)


def test_queued_admission_without_state_or_conclusion_with_labels():
    """Admission marker with no state/conclusion still honors lgtm+approved."""
    pr = make_pr(
        labels={"lgtm", "approved"},
        status_check_rollup=[status("merge-queue-admission", None)],
    )
    assert is_queued(pr)


def test_combined_overflow_sums_jobs_and_rollup():
    def jobs(_rid):
        return [f"job-{i}" for i in range(20)]

    pr = make_pr(
        status_check_rollup=[
            status("ci-passed", "failure", "https://x/actions/runs/9"),
            check("rollup-a", "failure"),
            check("rollup-b", "failure"),
            check("rollup-c", "failure"),
        ]
    )
    t = classify(pr, lambda _rid: {"conclusion": "failure"}, jobs_lookup=jobs)
    assert len(t.failing_checks) == MAX_CHECKS_LISTED
    # 20 unique jobs + 3 rollup names: 23 total, 15 shown, 8 over.
    assert t.overflow == 8


def test_failing_checks_deduped():
    pr = make_pr(status_check_rollup=[check("dup", "failure"), check("dup", "failure")])
    names, overflow = failing_check_names(pr)
    assert names == ["dup"]
    assert overflow == 0


def test_parse_run_id_variants():
    assert parse_run_id("https://github.com/o/r/actions/runs/123") == 123
    assert parse_run_id("https://github.com/o/r/actions/runs/123/attempts/1") == 123
    assert parse_run_id("https://github.com/o/r/actions/runs/123#queue-attempts=abc") == 123
    assert parse_run_id("no-run-here") is None


def test_find_ci_passed_locates_context():
    pr = make_pr(
        status_check_rollup=[
            status("tide", "pending"),
            status("ci-passed", "success", "u"),
        ]
    )
    found = find_ci_passed(pr)
    assert found is not None and found["context"] == "ci-passed"


def test_failed_conclusions_case_insensitive():
    """Lowercase REST conclusions count as failures."""
    pr = make_pr(
        status_check_rollup=[
            check("backend-tests", "failure"),
            check("flaky-test", "timed_out"),
        ]
    )
    names, overflow = failing_check_names(pr)
    assert names == ["backend-tests", "flaky-test"]
    assert overflow == 0


def test_ci_passed_success_with_other_failures_notes_override():
    pr = make_pr(status_check_rollup=[status("ci-passed", "success"), check("x", "failure")])
    t = classify(pr, no_lookup)
    assert t.category == "ready"
    assert "ci-passed overrides other failing checks" in t.notes


def test_ci_passed_label_with_other_failures_notes_override():
    t = classify(
        make_pr(labels={"ci-passed"}, status_check_rollup=[check("x", "failure")]),
        no_lookup,
    )
    assert t.category == "ready"
    assert "ci-passed label overrides other failing checks" in t.notes


def test_badge_failure_deleted_run_falls_back_to_rollup():
    pr = make_pr(
        status_check_rollup=[
            status("ci-passed", "failure", "https://x/actions/runs/9"),
            check("known-bad", "failure"),
        ]
    )
    t = classify(pr, lambda _rid: None)
    assert t.category == "failing"
    assert t.failing_checks == ["known-bad"]


def test_badge_failure_run_in_progress_is_verify():
    pr = make_pr(status_check_rollup=[status("ci-passed", "failure", "https://x/actions/runs/9")])
    t = classify(pr, lambda _rid: {"conclusion": None, "status": "in_progress"})
    assert t.category == "verify"
    assert t.ci_state == "Pending"


def test_badge_failure_without_target_url_falls_back_to_rollup():
    calls = []

    def lookup(rid):
        calls.append(rid)
        return {"conclusion": "success"}

    pr = make_pr(
        status_check_rollup=[
            status("ci-passed", "failure"),
            check("known-bad", "failure"),
        ]
    )
    t = classify(pr, lookup)
    assert calls == []  # never resolved the run
    assert t.category == "failing"
    assert t.failing_checks == ["known-bad"]


def test_jobs_win_over_rollup_names():
    pr = make_pr(
        status_check_rollup=[
            status("ci-passed", "failure", "https://x/actions/runs/9"),
            check("rollup-bad", "failure"),
        ]
    )
    t = classify(pr, lambda _rid: {"conclusion": "failure"}, jobs_lookup=lambda _rid: ["job-bad"])
    assert t.category == "failing"
    assert t.failing_checks == ["job-bad"]


def test_job_names_deduped_and_capped():
    pr = make_pr(status_check_rollup=[status("ci-passed", "failure", "https://x/actions/runs/9")])
    jobs = [f"job-{i % 10}" for i in range(40)]
    t = classify(pr, lambda _rid: {"conclusion": "failure"}, jobs_lookup=lambda _rid: jobs)
    assert len(t.failing_checks) == 10
    assert t.overflow == 0


def test_unknown_badge_state_is_verify_with_note():
    t = classify(make_pr(status_check_rollup=[status("ci-passed", "error")]), no_lookup)
    assert t.category == "verify"
    assert any("ci-passed state" in n for n in t.notes)


def test_queued_admission_as_check_run_shape():
    pr = make_pr(status_check_rollup=[check("merge-queue-admission", "success")])
    assert is_queued(pr)
    assert classify(pr, no_lookup).category == "queued"


def test_draft_beats_queued():
    pr = make_pr(
        is_draft=True,
        status_check_rollup=[status("merge-queue-admission", "success")],
    )
    assert classify(pr, no_lookup).category == "draft"


def test_changes_requested_beats_failing_ci():
    pr = make_pr(
        review_decision="CHANGES_REQUESTED",
        status_check_rollup=[check("everything", "failure")],
    )
    assert classify(pr, no_lookup).category == "changes_requested"


def test_jobs_empty_falls_back_to_other_failing():
    pr = make_pr(
        status_check_rollup=[
            status("ci-passed", "failure", "https://x/actions/runs/9"),
            check("rollup-bad", "failure"),
        ]
    )
    t = classify(pr, lambda _rid: {"conclusion": "failure"}, jobs_lookup=lambda _rid: [])
    assert t.category == "failing"
    assert t.failing_checks == ["rollup-bad"]
    assert t.notes == []  # note only when there is nothing to report


def test_conclusion_as_state_mappings():
    from pr_review_triage.classify import _conclusion_as_state

    assert _conclusion_as_state({"conclusion": "error"}) == "FAILURE"
    assert _conclusion_as_state({"conclusion": "cancelled"}) == "FAILURE"
    assert _conclusion_as_state({"conclusion": "timed_out"}) == "FAILURE"
    assert _conclusion_as_state({"conclusion": "action_required"}) == "FAILURE"
    assert _conclusion_as_state({"conclusion": "neutral"}) == "NEUTRAL"
    assert _conclusion_as_state({"conclusion": "startup_failure"}) == "STARTUP_FAILURE"


def test_queued_admission_check_run_failure_conclusion_reads_state():
    """Check-run-shaped admission with a failing-equivalent conclusion is 'present'."""
    pr = make_pr(
        labels={"lgtm", "approved"},
        status_check_rollup=[check("merge-queue-admission", "cancelled")],
    )
    # admission present (not success), but lgtm+approved labels → queued
    assert is_queued(pr)
    assert classify(pr, no_lookup).category == "queued"


def test_badge_branch_cap_excludes_ci_passed_from_overflow():
    """15 other failing checks + ci-passed badge: all 15 shown, no phantom overflow."""
    rollup = [status("ci-passed", "failure", "https://x/actions/runs/9")] + [
        check(f"check-{i}", "failure") for i in range(15)
    ]
    pr = make_pr(status_check_rollup=rollup)
    t = classify(pr, lambda _rid: None)  # unresolvable run → rollup minus badge
    assert len(t.failing_checks) == 15
    assert t.overflow == 0
    assert all(n != "ci-passed" for n in t.failing_checks)


def test_badge_branch_overflow_counts_only_other_checks():
    rollup = [status("ci-passed", "failure", "https://x/actions/runs/9")] + [
        check(f"check-{i}", "failure") for i in range(20)
    ]
    pr = make_pr(status_check_rollup=rollup)
    t = classify(pr, lambda _rid: None)
    assert len(t.failing_checks) == 15
    assert t.overflow == 5


def test_badge_failure_run_failure_without_jobs_lookup_uses_rollup():
    """jobs_lookup omitted (public-seam use): rollup minus badge, capped."""
    pr = make_pr(
        status_check_rollup=[
            status("ci-passed", "failure", "https://x/actions/runs/9"),
            check("rollup-bad", "failure"),
        ]
    )
    t = classify(pr, lambda _rid: {"conclusion": "failure"})  # no jobs_lookup
    assert t.category == "failing"
    assert t.failing_checks == ["rollup-bad"]


def test_conclusion_as_state_plain_failure_passthrough():
    from pr_review_triage.classify import _conclusion_as_state

    assert _conclusion_as_state({"conclusion": "failure"}) == "FAILURE"


def test_failing_check_names_exclude_direct():
    pr = make_pr(
        status_check_rollup=[
            status("ci-passed", "failure", "url"),
            check("kept-bad", "failure"),
        ]
    )
    names, overflow = failing_check_names(pr, exclude={"ci-passed"})
    assert names == ["kept-bad"]
    assert overflow == 0


def test_ci_passed_success_clean_has_no_notes():
    """SUCCESS badge with zero other failures: no override note."""
    t = classify(make_pr(status_check_rollup=[status("ci-passed", "success")]), no_lookup)
    assert t.category == "ready"
    assert t.notes == []


def test_badge_failure_cancelled_run_falls_back_to_rollup():
    """A run ending outside success/failure must not trigger job resolution.

    Rollup minus badge wins instead.
    """
    pr = make_pr(
        status_check_rollup=[
            status("ci-passed", "failure", "https://x/actions/runs/9"),
            check("rollup-bad", "failure"),
        ]
    )
    t = classify(
        pr,
        lambda _rid: {"conclusion": "cancelled"},
        jobs_lookup=lambda _rid: ["never-used"],
    )
    assert t.category == "failing"
    assert t.failing_checks == ["rollup-bad"]
