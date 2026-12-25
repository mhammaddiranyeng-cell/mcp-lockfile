"""The lockfile: full approved definitions plus a digest of each one.

Definitions are stored in full, not only as hashes, so that a pull request
shows a reviewer exactly which words the model will read.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .client import Snapshot

VERSION = 1


class LockError(Exception):
    pass


def digest(value: Any) -> str:
    """SHA-256 of canonical JSON: key order and whitespace do not matter, content does."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def save(path: str | Path, servers: dict[str, Snapshot]) -> None:
    doc = {
        "lockfileVersion": VERSION,
        "servers": {
            name: {
                "instructions": snap.instructions,
                "tools": {
                    tool: {"digest": digest(definition), "definition": definition}
                    for tool, definition in sorted(snap.tools.items())
                },
            }
            for name, snap in sorted(servers.items())
        },
    }
    # ensure_ascii keeps invisible characters visible as \uXXXX in code review.
    text = json.dumps(doc, indent=2, ensure_ascii=True) + "\n"
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def load(path: str | Path) -> dict[str, Snapshot]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise LockError(f"cannot read {path}: {exc.strerror}") from exc
    except ValueError as exc:
        raise LockError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("lockfileVersion") != VERSION:
        raise LockError(f"{path}: unsupported lockfile version")
    out: dict[str, Snapshot] = {}
    try:
        for name, entry in doc["servers"].items():
            snap = Snapshot(instructions=entry["instructions"])
            for tool, item in entry["tools"].items():
                definition = item["definition"]
                if digest(definition) != item["digest"] or definition["name"] != tool:
                    raise LockError(
                        f"{path}: '{name}/{tool}' does not match its digest; "
                        "the file was edited by hand or merged badly, run `mcplock lock` again"
                    )
                snap.tools[tool] = definition
            out[name] = snap
    except (KeyError, TypeError, AttributeError) as exc:
        raise LockError(f"{path}: malformed lockfile ({exc!r})") from exc
    return out
