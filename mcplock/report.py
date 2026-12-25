"""Text, Markdown and JSON output."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict

from .diff import SEVERITIES, Change
from .lint import Finding


def visible(text: str, limit: int = 300) -> str:
    """One line, with control and invisible characters shown as escapes.

    Server text is untrusted: it must not be able to move the terminal cursor
    or hide part of itself from the person reading the report.
    """
    out = "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in text)
    return out if len(out) <= limit else f"{out[:limit]}… ({len(out)} characters)"


def changes_text(changes: list[Change]) -> str:
    if not changes:
        return "OK: every server matches the lockfile."
    lines = []
    for c in changes:
        lines.append(f"{c.severity.upper():<9} {visible(c.where)}: {visible(c.what)}")
        if c.before:
            lines.append(f"          - {visible(c.before)}")
        if c.after:
            lines.append(f"          + {visible(c.after)}")
    return "\n".join([*lines, "", _summary(changes)])


def changes_markdown(changes: list[Change]) -> str:
    lines = ["# MCP lock report", ""]
    if not changes:
        return "\n".join([*lines, "Every server matches the lockfile.", ""])
    lines += [_summary(changes), "", "| Severity | Where | Change | Before | After |", "|---|---|---|---|---|"]
    for c in changes:
        cells = [c.severity, _cell(c.where), _cell(c.what), _cell(c.before), _cell(c.after)]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join([*lines, ""])


def changes_json(changes: list[Change]) -> str:
    return json.dumps({"ok": not changes, "changes": [asdict(c) for c in changes]}, indent=2)


def findings_text(findings: list[Finding]) -> str:
    if not findings:
        return "No poisoning signs found."
    return "\n".join(
        f"{f.severity.upper():<5} {f.rule}: {visible(f.where)}: {visible(f.detail)}" for f in findings
    )


def _summary(changes: list[Change]) -> str:
    counts = Counter(c.severity for c in changes)
    parts = [f"{counts[s]} {s}" for s in reversed(SEVERITIES) if counts[s]]
    return f"{len(changes)} change{'s' if len(changes) != 1 else ''}: " + ", ".join(parts)


def _cell(text: str) -> str:
    """A code span no server text can break out of."""
    if not text:
        return ""
    return "`" + visible(text).replace("`", "'").replace("|", "\\|") + "`"
