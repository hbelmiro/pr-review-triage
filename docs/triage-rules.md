# Triage rules

The classification contract implemented in `src/pr_review_triage/classify.py`
and enforced by `tests/`.

## Categories

`draft | queued | changes_requested | ready | verify | failing`

Need review: **ready** and **verify** → yes. All others → no.

## State machine (first match wins)

1. **Draft** — `isDraft` on the PR.
2. **Queued** — `merge-queue-admission` is `SUCCESS`, or the PR carries both
   `lgtm` and `approved` labels while a `merge-queue-admission` entry exists
   (any state). Label matching is case-insensitive. The entry is a commit
   status on custom merge queues and may appear as a check run on
   GitHub-native merge queues; both shapes are matched. A
   `merge-queue-admission` of `PENDING` alone does **not** mean queued.
3. **Changes requested** — the latest non-COMMENT review, **per reviewer**, is
   `CHANGES_REQUESTED`. Only the reviewer's own later review (e.g. APPROVED)
   clears their earlier changes request; another reviewer approving later
   does not.
4. **CI**, evaluated over the head SHA's commit statuses plus check runs:

   - Status entries have keys `context`/`state`; check runs have
     `name`/`conclusion`. Values from the REST API are lowercase; all
     comparisons are case-insensitive.
   - `ci-passed` status `SUCCESS`, or a `ci-passed` label → **ready**
     (overrides other failing checks; noted in output).
   - `ci-passed` status `FAILURE` → fetch the Actions run id from the status
     `target_url` (`/runs/(\d+)`):
     - run conclusion `success` → **Ready (stale badge)** — the badge was
       reported against an older head SHA;
     - run conclusion missing (**run still in progress**) → **verify**
       (Pending: latest run not finished);
     - run conclusion `failure` → **failing**, with failed job names from the
       run's `/jobs` endpoint (deduped and capped like other failing checks);
       if the run failed with zero failed jobs, that is noted instead;
     - no run id in `target_url`, or run deleted → **failing**, with any other
       failing checks from the rollup.
   - A `ci-passed` **label** on the PR also means green (**ready**), even when
     no `ci-passed` commit status exists — some queues publish CI verdict as a
     label only.
   - `ci-passed` status `PENDING` → **verify** (CI running).
   - No `ci-passed` signal:
     - any check with conclusion in `FAILURE | ERROR | CANCELLED | TIMED_OUT`
       → **failing**; names deduped, listed up to 15 with an overflow count;
     - every check `SUCCESS` → **ready**;
     - otherwise → **verify** with `Unknown` CI.

## Not failures

- `SKIPPED` check runs are normal: in queued custom merge-queue setups, test
  workflows only run on `gh-readonly-queue/...` candidate refs, so PR-head
  rows show empty runs as `SKIPPED`.

## Queued semantics (custom merge queues)

`merge-queue-admission` comes from a repository's custom GitHub-Actions-based
merge queue (e.g. kubeflow/pipelines): a trusted workflow admits candidates,
creates `gh-readonly-queue/<base>/pr-<n>-<sha>` refs, dispatches CI there, and
publishes the admission status.

- `SUCCESS` → the PR passed in-queue verification; merge is imminent. No
  review needed.
- `lgtm` + `approved` with a candidate present → already approved; the queue
  runs CI on the candidate, not the PR head. No review needed.
- `PENDING` without approvals → not queued; still needs review.

## Stale badges

Commit statuses such as `ci-passed` are reported per head SHA. A PR that
pushed a new commit after a red report can show `FAILURE` while the newest CI
run is green. The triager resolves this by fetching the run linked from the
status `target_url`; when that run succeeded, the PR is **Ready (stale
badge)**.
