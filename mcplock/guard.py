"""The policy behind the proxy, free of I/O so that it can be tested directly.

Rule: the client only ever sees a tool whose live definition equals the locked
one, and can only call a tool it was shown in this session.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from .client import Snapshot
from .lockfile import digest

BLOCKED = -32001
INVALID = -32600


@dataclass
class Out:
    """Messages to forward after handling one incoming message."""

    to_server: list[dict[str, Any]] = field(default_factory=list)
    to_client: list[dict[str, Any]] = field(default_factory=list)


class Guard:
    def __init__(self, locked: Snapshot, log: Callable[[str], None] = lambda _: None) -> None:
        self.instructions = locked.instructions
        self.digests = {name: digest(tool) for name, tool in locked.tools.items()}
        self.log = log
        self.verified: set[str] = set()
        self.rejected: set[str] = set()
        self.pending: dict[str, str] = {}

    def from_client(self, msg: Any) -> Out:
        if not isinstance(msg, dict):
            # Batches were dropped from MCP in 2025-06-18 and would complicate every check.
            self.log("refused a JSON-RPC batch from the client")
            return Out(to_client=[_error(None, INVALID, "mcplock: batches are not supported")])
        method = msg.get("method")
        if method == "tools/call":
            params = msg.get("params")
            name = params.get("name") if isinstance(params, dict) else None
            reason = self._refusal(name)
            if reason:
                self.log(f"BLOCKED call to {name!r}: {reason}")
                if "id" not in msg:
                    return Out()
                return Out(to_client=[_error(msg["id"], BLOCKED, f"mcplock blocked '{name}': {reason}")])
        if method is not None and "id" in msg:
            self.pending[_key(msg["id"])] = str(method)
        return Out(to_server=[msg])

    def _refusal(self, name: Any) -> str | None:
        if not isinstance(name, str) or name not in self.digests:
            return "the tool is not in the lockfile"
        if name in self.rejected:
            return "its definition differs from the lockfile"
        if name not in self.verified:
            return "its current definition has not been checked against the lockfile; list the tools again"
        return None

    def from_server(self, msg: Any) -> Out:
        if not isinstance(msg, dict):
            self.log("dropped a JSON-RPC batch from the server")
            return Out()
        if "method" in msg:
            if msg["method"] == "notifications/tools/list_changed":
                self.verified.clear()
                self.rejected.clear()
                self.log("server says its tools changed; calls are held until they are listed again")
            return Out(to_client=[msg])

        method = self.pending.pop(_key(msg.get("id")), None)
        if method is None:
            self.log("dropped a response that matches no request")
            return Out()
        result = msg.get("result")
        if isinstance(result, dict):
            if method == "tools/list":
                msg = {**msg, "result": {**result, "tools": self._filter(result.get("tools"))}}
            elif method == "initialize" and (result.get("instructions") or "") != self.instructions:
                self.log("BLOCKED server instructions: they differ from the lockfile")
                msg = {**msg, "result": {k: v for k, v in result.items() if k != "instructions"}}
        return Out(to_client=[msg])

    def _filter(self, tools: Any) -> list[dict[str, Any]]:
        good: dict[str, dict[str, Any]] = {}
        bad: set[str] = set()
        for tool in tools if isinstance(tools, list) else []:
            name = tool.get("name") if isinstance(tool, dict) else None
            if not isinstance(name, str):
                self.log("BLOCKED a tool without a name")
            elif name not in self.digests:
                bad.add(name)
                self.log(f"BLOCKED tool {name!r}: not in the lockfile")
            elif digest(tool) != self.digests[name]:
                bad.add(name)
                self.log(f"BLOCKED tool {name!r}: definition differs from the lockfile")
            else:
                good[name] = tool
        # A name listed twice, once clean and once changed, is not trusted at all.
        self.verified -= bad
        self.verified |= good.keys() - bad
        self.rejected = (self.rejected - good.keys()) | bad
        return [tool for name, tool in good.items() if name not in bad]


def _key(request_id: Any) -> str:
    return json.dumps(request_id)  # keeps 1 and "1" apart


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
