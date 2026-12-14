"""Output rendering: markdown table and JSON."""

from __future__ import annotations

import json
from urllib.parse import quote

from pr_review_triage.classify import PR, Triage

CATEGORY_ORDER = {
    "ready": 0,
    "verify": 1,
    "failing": 2,
    "queued": 3,
    "changes_requested": 4,
    "draft": 5,
}

STATUS_LABEL = {
    "ready": "Ready",
    "verify": "Verify",
    "failing": "Failing",
    "queued": "Queued — no review needed",
    "changes_requested": "Changes requested",
    "draft": "Draft",
}

NEED_REVIEW = {"ready", "verify"}


def _esc(text: str) -> str:
    """Make untrusted PR text safe inside a markdown table cell.

    PR titles are external content: escape pipes and newlines (table
    structure) plus brackets, backticks and angle brackets so they cannot
    render as links, code spans or raw HTML downstream.
    """
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\n", " ")
        .replace("`", "&#96;")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _esc_url(url: str) -> str:
    """Make an untrusted ``html_url`` safe inside a markdown link.

    Allowlist-encode everything outside RFC 3986 URI characters (a hostile
    ")" would end the link early, "`" / brackets inject markdown, "|" breaks
    the table cell; existing %xx escapes are preserved). Non-http(s) schemes
    (e.g. ``javascript:``) drop the link target entirely.
    """
    if not url.lower().startswith(("http://", "https://")):
        return ""
    return quote(url, safe=":/?#@!$&'*,;=~-._%")


def sorted_rows(rows: list[tuple[PR, Triage]]) -> list[tuple[PR, Triage]]:
    """Sort rows into the canonical category order, by PR number within ties."""
    return sorted(rows, key=lambda r: (CATEGORY_ORDER.get(r[1].category, 9), r[0].number))


def _status_label(t: Triage) -> str:
    label = STATUS_LABEL.get(t.category, t.category)
    if t.category == "changes_requested" and "your changes requested" in t.notes:
        return "Your changes requested"
    return label


def _table_line(pr: PR, t: Triage) -> str:
    need = "yes" if t.category in NEED_REVIEW else "no"
    return (
        f"| [{pr.number}]({_esc_url(pr.url)}) | {_esc(pr.title)} | {_esc(pr.author)} |"
        f" {t.ci_state} | {_status_label(t)} | {need} |"
    )


def _footnote_lines(rows: list[tuple[PR, Triage]]) -> list[str]:
    notes: list[str] = []
    for pr, t in rows:
        if t.failing_checks or t.overflow:
            names = ", ".join(_esc(n) for n in t.failing_checks)
            if t.overflow:
                names += f" (+{t.overflow} more)"
            notes.append(f"- {pr.number}: {names}")
        for note in t.notes:
            notes.append(f"- {pr.number}: {_esc(note)}")
    return notes


def render_markdown(repo: str, reviewer: str, rows: list[tuple[PR, Triage]]) -> str:
    """Render the triage table as markdown, ready to relay verbatim."""
    rows = sorted_rows(rows)
    header = f"# PR triage for {repo} (reviewer: {reviewer}, {len(rows)} PRs)\n"
    if not rows:
        return header + "\nNo open PRs requesting review.\n"
    lines = [
        header,
        "| PR | Title | Author | CI | Status | Need review |",
        "|---|---|---|---|---|---|",
    ]
    lines.extend(_table_line(pr, t) for pr, t in rows)
    footnotes = _footnote_lines(rows)
    if footnotes:
        lines.append("")
        lines.append("**Notes:**")
        lines.extend(footnotes)
    return "\n".join(lines) + "\n"


def render_json(rows: list[tuple[PR, Triage]]) -> str:
    """Render the triage as machine-readable JSON, same order as markdown."""
    payload = [
        {
            "number": pr.number,
            "title": pr.title,
            "author": pr.author,
            "url": pr.url,
            "category": t.category,
            "ci_state": t.ci_state,
            "failing_checks": t.failing_checks,
            "overflow": t.overflow,
            "notes": t.notes,
        }
        for pr, t in sorted_rows(rows)
    ]
    return json.dumps(payload, indent=2)
