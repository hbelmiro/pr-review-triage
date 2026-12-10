"""Red-phase render tests: markdown table structure, ordering, links, footnotes."""

from __future__ import annotations

from pr_review_triage.classify import PR, Triage
from pr_review_triage.render import render_markdown


def pr(n, title="t", author="a", url=None):
    url = url or f"https://github.com/o/r/pull/{n}"
    return PR(
        number=n,
        title=title,
        author=author,
        url=url,
        is_draft=n == 5,
        review_decision=None,
        labels=set(),
        status_check_rollup=[],
    )


def triage(cat):
    return Triage(
        category=cat,
        ci_state="Ready" if cat == "ready" else "Failing" if cat == "failing" else "Unknown",
        failing_checks=["backend-tests"] if cat == "failing" else [],
        overflow=2 if cat == "failing" else 0,
        notes=[],
    )


ROWS = [
    (pr(5), triage("draft")),
    (pr(4), triage("queued")),
    (pr(3), triage("failing")),
    (pr(2), triage("verify")),
    (pr(1), triage("ready")),
]


def test_header_includes_repo_and_reviewer():
    md = render_markdown("example/repo", "hbelmiro", ROWS)
    assert md.startswith("# PR triage for example/repo")
    assert "reviewer: hbelmiro" in md
    assert "5 PRs" in md


def test_pr_numbers_are_linked():
    md = render_markdown("example/repo", "hbelmiro", ROWS)
    assert "[1](https://github.com/o/r/pull/1)" in md


def test_rows_sorted_ready_verify_failing_queued_draft():
    md = render_markdown("example/repo", "hbelmiro", ROWS)
    ready = md.index("[1](")
    verify = md.index("[2](")
    failing = md.index("[3](")
    queued = md.index("[4](")
    draft = md.index("[5](")
    assert ready < verify < failing < queued < draft


def test_failing_checks_listed_as_footnote():
    md = render_markdown("example/repo", "hbelmiro", ROWS)
    assert "backend-tests" in md
    assert "+2 more" in md


def test_table_columns_present():
    md = render_markdown("example/repo", "hbelmiro", ROWS)
    for col in ("PR", "Title", "Author", "CI", "Status", "Need review"):
        assert col in md


def test_need_review_yes_for_ready_and_verify_only():
    md = render_markdown("example/repo", "hbelmiro", ROWS)
    lines = [ln for ln in md.splitlines() if ln.startswith("| [")]
    yes = [ln for ln in lines if "| yes |" in ln or ln.rstrip().endswith("| yes |")]
    assert len(yes) == 2  # ready + verify


def test_esc_pipe_and_newline_in_title():
    md = render_markdown(
        "example/repo",
        "hbelmiro",
        [(pr(9, title="fix | thing\nwith newline"), triage("ready"))],
    )
    row = next(ln for ln in md.splitlines() if "[9](" in ln)
    assert "fix \\| thing" in row
    assert "\n" not in row


def test_url_with_untrusted_characters_is_neutralized():
    """A hostile html_url must not break out of the markdown link cell."""
    md = render_markdown(
        "example/repo",
        "hbelmiro",
        [(pr(9, url="https://evil.example/a)b | c"), triage("ready"))],
    )
    row = next(ln for ln in md.splitlines() if "[9](" in ln)
    assert "https://evil.example/a%29b%20%7C%20c)" in row
    assert "a)b" not in row and "| c" not in row


def test_url_newline_and_markdown_chars_encoded():
    md = render_markdown(
        "example/repo",
        "hbelmiro",
        [(pr(9, url="https://evil.example/a`b\n[c]<d>"), triage("ready"))],
    )
    row = next(ln for ln in md.splitlines() if "[9](" in ln)
    assert "%60" in row and "%5B" in row and "%0A" in row and "%3C" in row


def test_non_http_url_drops_link_target():
    md = render_markdown(
        "example/repo",
        "hbelmiro",
        [(pr(9, url="javascript:alert(1)"), triage("ready"))],
    )
    row = next(ln for ln in md.splitlines() if "[9](" in ln)
    assert "[9]()" in row
    assert "javascript" not in row


def test_unknown_category_sorts_last_and_falls_back_to_raw_label():
    rows = [
        (pr(5), Triage("bogus", "Failing")),
        (pr(2), triage("verify")),
    ]
    md = render_markdown("example/repo", "hbelmiro", rows)
    lines = [ln for ln in md.splitlines() if ln.startswith("| [")]
    assert "[2](" in lines[0]
    assert "bogus" in lines[1]


def test_esc_blocks_markdown_and_html_injection():
    md = render_markdown(
        "example/repo",
        "hbelmiro",
        [
            (
                pr(9, title="[click me](https://evil)`x`<script>"),
                triage("ready"),
            )
        ],
    )
    assert "[click me]" not in md  # link syntax neutralized
    assert "`x`" not in md
    assert "<script>" not in md
    assert "&lt;script&gt;" in md


def test_notes_only_row_renders_in_footnotes():
    t = Triage(category="verify", ci_state="Unknown", notes=["lookup failed: boom"])
    md = render_markdown("example/repo", "hbelmiro", [(pr(7), t)])
    assert "- 7: lookup failed: boom" in md


def test_json_sorted_same_as_markdown():
    import json as json_mod

    from pr_review_triage.render import render_json

    md = render_markdown("example/repo", "hbelmiro", ROWS)
    rows = json_mod.loads(render_json(ROWS))
    md_order = [
        int(ln.split("](", 1)[0].split("[")[1]) for ln in md.splitlines() if ln.startswith("| [")
    ]
    assert [r["number"] for r in rows] == md_order


def test_empty_rows_renders_message():
    md = render_markdown("example/repo", "hbelmiro", [])
    assert "No open PRs" in md


def test_footnotes_escape_untrusted_check_names_and_notes():
    t = Triage(
        category="failing",
        ci_state="Failing",
        failing_checks=["[evil](https://bad)"],
        overflow=0,
        notes=["ci-passed state: <img src=x>"],
    )
    md = render_markdown("example/repo", "hbelmiro", [(pr(7), t)])
    assert "[evil](https://bad)" not in md
    assert "\\[evil\\]" in md
    assert "<img" not in md


def test_category_notes_render_in_footnotes():
    rows = [
        (pr(3), Triage("draft", "Unknown", notes=["draft PR"])),
        (pr(2), Triage("queued", "Unknown", notes=["already queued/approved"])),
        (
            pr(1),
            Triage("changes_requested", "Unknown", notes=["changes requested by x"]),
        ),
    ]
    md = render_markdown("example/repo", "hbelmiro", rows)
    assert "- 3: draft PR" in md
    assert "- 2: already queued/approved" in md
    assert "- 1: changes requested by x" in md


def test_same_category_rows_sorted_by_number():
    rows = [
        (pr(12), triage("ready")),
        (pr(5), triage("ready")),
        (pr(9), triage("ready")),
    ]
    md = render_markdown("example/repo", "hbelmiro", rows)
    nums = [
        int(ln.split("](", 1)[0].split("[")[1]) for ln in md.splitlines() if ln.startswith("| [")
    ]
    assert nums == [5, 9, 12]


def test_esc_escapes_backslash_before_pipe():
    r"""A literal '\|' in a title must not become a table-cell escape."""
    md = render_markdown("example/repo", "hbelmiro", [(pr(9, title="a\\|b"), triage("ready"))])
    row = next(ln for ln in md.splitlines() if "[9](" in ln)
    assert "a\\\\\\|b" in row  # backslash escaped first, then pipe


def test_author_cell_escaped():
    md = render_markdown("example/repo", "hbelmiro", [(pr(9, author="ev|il`x"), triage("ready"))])
    row = next(ln for ln in md.splitlines() if "[9](" in ln)
    assert "`x" not in row
    assert "ev\\|il" in row


def test_status_label_your_vs_other_changes_requested():
    md = render_markdown(
        "example/repo",
        "hbelmiro",
        [
            (
                pr(1),
                Triage("changes_requested", "Unknown", notes=["your changes requested"]),
            ),
            (
                pr(2),
                Triage("changes_requested", "Unknown", notes=["changes requested by x"]),
            ),
        ],
    )
    row1 = next(ln for ln in md.splitlines() if ln.startswith("| [1]("))
    row2 = next(ln for ln in md.splitlines() if ln.startswith("| [2]("))
    assert "Your changes requested" in row1
    assert "Your changes requested" not in row2
    assert "Changes requested" in row2
