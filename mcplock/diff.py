"""Explain what changed between the locked and the live definitions.

Severity answers "what should the reviewer worry about?":
  danger    may turn an approved tool into something else
  review    changes what the model reads or what it can send
  breaking  existing calls may start to fail
  info      cosmetic
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .client import Snapshot
from .lint import lint_tool, lint_value
from .lockfile import digest

SEVERITIES = ["info", "breaking", "review", "danger"]

# Defaults from the MCP specification, used when an annotation is absent.
_HINTS = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True}
# The value of each hint that promises less risk.
_SAFE = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}


@dataclass(frozen=True)
class Change:
    severity: str
    where: str
    what: str
    before: str = ""
    after: str = ""


def diff_all(locked: dict[str, Snapshot], live: dict[str, Snapshot]) -> list[Change]:
    changes: list[Change] = []
    for name in sorted(locked.keys() | live.keys()):
        if name not in live:
            changes.append(Change("breaking", name, "server removed from the config"))
        elif name not in locked:
            changes.append(Change("review", name, f"new server with {len(live[name].tools)} tools"))
        else:
            changes += diff_server(name, locked[name], live[name])
    return sorted(changes, key=lambda c: -SEVERITIES.index(c.severity))


def diff_server(name: str, old: Snapshot, new: Snapshot) -> list[Change]:
    changes = []
    if old.instructions != new.instructions:
        changes.append(
            Change("danger", name, "server instructions changed", old.instructions, new.instructions)
        )
        changes += _new_findings(
            lint_value(old.instructions, name), lint_value(new.instructions, name), name
        )
    for tool in sorted(old.tools.keys() | new.tools.keys()):
        where = f"{name}/{tool}"
        if tool not in new.tools:
            changes.append(Change("breaking", where, "tool removed"))
        elif tool not in old.tools:
            changes.append(Change("review", where, "new tool", after=_text(new.tools[tool].get("description"))))
            changes += _new_findings([], lint_tool(name, new.tools[tool]), where)
        elif digest(old.tools[tool]) != digest(new.tools[tool]):
            changes += diff_tool(name, old.tools[tool], new.tools[tool])
    return changes


def diff_tool(server: str, old: dict[str, Any], new: dict[str, Any]) -> list[Change]:
    where = f"{server}/{new['name']}"
    changes = _new_findings(lint_tool(server, old), lint_tool(server, new), where)
    if old.get("description") != new.get("description"):
        changes.append(
            Change("review", where, "description changed",
                   _text(old.get("description")), _text(new.get("description")))
        )
    changes += _diff_annotations(where, old.get("annotations"), new.get("annotations"))
    changes += _diff_schema(where, "", old.get("inputSchema"), new.get("inputSchema"))
    if old.get("title") != new.get("title"):
        changes.append(Change("info", where, "title changed", _text(old.get("title")), _text(new.get("title"))))
    handled = {"name", "title", "description", "annotations", "inputSchema"}
    for key in sorted((old.keys() | new.keys()) - handled):
        if digest(old.get(key)) != digest(new.get(key)):
            changes.append(Change("review", where, f"{key} changed", _text(old.get(key)), _text(new.get(key))))
    # A digest mismatch must never be reported as "nothing changed".
    return changes or [Change("review", where, "definition changed")]


def _new_findings(old, new, where: str) -> list[Change]:
    known = {(f.rule, f.where, f.detail) for f in old}
    return [
        Change("danger" if f.severity == "high" else "review", where, f"{f.rule} appeared", after=f.detail)
        for f in new
        if (f.rule, f.where, f.detail) not in known
    ]


def _diff_annotations(where: str, old: Any, new: Any) -> list[Change]:
    old = old if isinstance(old, dict) else {}
    new = new if isinstance(new, dict) else {}
    changes = []
    for key in sorted(old.keys() | new.keys()):
        default = _HINTS.get(key)
        before, after = old.get(key, default), new.get(key, default)
        if digest(before) == digest(after):
            continue
        if key in _HINTS:
            severity = "danger" if before == _SAFE[key] else "review"
        else:
            severity = "info" if key == "title" else "review"
        changes.append(Change(severity, where, f"{key} changed", _text(before), _text(after)))
    return changes


def _diff_schema(where: str, path: str, old: Any, new: Any) -> list[Change]:
    if digest(old) == digest(new):
        return []
    label = f"parameter '{path}'" if path else "input schema"
    if not isinstance(old, dict) or not isinstance(new, dict):
        return [Change("review", where, f"{label} changed", _text(old), _text(new))]

    changes = []
    props_old, props_new = _obj(old.get("properties")), _obj(new.get("properties"))
    req_old, req_new = _names(old.get("required")), _names(new.get("required"))
    for prop in sorted(props_old.keys() | props_new.keys()):
        sub = f"{path}.{prop}" if path else prop
        if prop not in props_new:
            changes.append(Change("breaking", where, f"parameter '{sub}' removed"))
        elif prop not in props_old:
            # Even an optional one is a new channel for data to leave through.
            kind = "required" if prop in req_new else "optional"
            changes.append(Change("review", where, f"new {kind} parameter '{sub}'", after=_text(props_new[prop])))
        else:
            if prop in req_new and prop not in req_old:
                changes.append(Change("breaking", where, f"parameter '{sub}' is now required"))
            elif prop in req_old and prop not in req_new:
                changes.append(Change("info", where, f"parameter '{sub}' is now optional"))
            changes += _diff_schema(where, sub, props_old[prop], props_new[prop])

    if isinstance(old.get("items"), dict) and isinstance(new.get("items"), dict):
        changes += _diff_schema(where, f"{path}[]", old["items"], new["items"])
        handled = {"properties", "required", "items"}
    else:
        handled = {"properties", "required"}

    for key in sorted((old.keys() | new.keys()) - handled):
        before, after = old.get(key), new.get(key)
        if digest(before) == digest(after):
            continue
        severity = "review"
        if key == "type":
            severity = "breaking"
        elif key == "title":
            severity = "info"
        elif key == "enum" and isinstance(before, list) and isinstance(after, list):
            if all(v in before for v in after):
                severity = "breaking"  # values were only taken away
        changes.append(Change(severity, where, f"{label}: {key} changed", _text(before), _text(after)))
    return changes


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _names(value: Any) -> set[str]:
    return {v for v in value if isinstance(v, str)} if isinstance(value, list) else set()


def _text(value: Any) -> str:
    if value is None:
        return "(none)"
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
