"""A minimal MCP stdio client: just enough to read what a server advertises."""

from __future__ import annotations

import json
import queue
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from . import __version__
from .config import ServerSpec

PROTOCOL_VERSION = "2025-06-18"
MAX_PAGES = 100


class ServerError(Exception):
    pass


@dataclass
class Snapshot:
    """Everything a server puts in front of the model before any tool is called."""

    instructions: str = ""
    tools: dict[str, dict[str, Any]] = field(default_factory=dict)


def snapshot(spec: ServerSpec, timeout: float = 30.0) -> Snapshot:
    """Start the server, list its tools, stop it. `timeout` covers the whole exchange."""
    with tempfile.TemporaryFile() as stderr:
        try:
            proc = subprocess.Popen(
                spec.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr,
                env=spec.full_env(),
            )
        except OSError as exc:
            raise ServerError(f"{spec.name}: cannot start '{spec.command}': {exc.strerror}") from exc
        try:
            return _Session(spec.name, proc, time.monotonic() + timeout).read()
        except ServerError as exc:
            stop(proc)
            stderr.seek(0)
            tail = stderr.read().decode("utf-8", "replace").strip().splitlines()[-5:]
            detail = "\n  stderr: " + "\n  stderr: ".join(tail) if tail else ""
            raise ServerError(f"{exc}{detail}") from None
        finally:
            stop(proc)


def stop(proc: subprocess.Popen, grace: float = 2.0) -> None:
    """Shut down as the MCP spec asks: close stdin, then terminate, then kill."""
    if proc.stdin and not proc.stdin.closed:
        try:
            proc.stdin.close()
        except OSError:
            pass
    for action in (None, proc.terminate, proc.kill):
        if action:
            action()
        try:
            proc.wait(grace)
            return
        except subprocess.TimeoutExpired:
            continue


class _Session:
    def __init__(self, name: str, proc: subprocess.Popen, deadline: float) -> None:
        self.name, self.proc, self.deadline = name, proc, deadline
        self.next_id = 0
        self.lines: queue.Queue[bytes | None] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _send(self, message: dict[str, Any]) -> None:
        try:
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise ServerError(f"{self.name}: server closed the connection") from exc

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.next_id += 1
        self._send({"id": self.next_id, "method": method, "params": params})
        while True:
            try:
                line = self.lines.get(timeout=max(0.0, self.deadline - time.monotonic()))
            except queue.Empty:
                raise ServerError(f"{self.name}: timed out waiting for {method}") from None
            if line is None:
                raise ServerError(f"{self.name}: server exited during {method}")
            try:
                msg = json.loads(line)
            except ValueError:
                continue  # some servers print banners to stdout
            if not isinstance(msg, dict):
                continue
            if "method" in msg:
                if "id" in msg:
                    self._answer(msg)
            elif msg.get("id") == self.next_id:
                if "error" in msg:
                    raise ServerError(f"{self.name}: {method} failed: {msg['error']}")
                result = msg.get("result")
                if not isinstance(result, dict):
                    raise ServerError(f"{self.name}: {method} returned no result object")
                return result

    def _answer(self, msg: dict[str, Any]) -> None:
        if msg["method"] == "ping":
            self._send({"id": msg["id"], "result": {}})
        else:
            self._send({"id": msg["id"], "error": {"code": -32601, "message": "not supported"}})

    def read(self) -> Snapshot:
        init = self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "mcplock", "version": __version__},
            },
        )
        self._send({"method": "notifications/initialized"})
        snap = Snapshot(instructions=str(init.get("instructions") or ""))
        if "tools" not in (init.get("capabilities") or {}):
            return snap

        cursor = None
        for _ in range(MAX_PAGES):
            page = self._request("tools/list", {"cursor": cursor} if cursor else {})
            for tool in page.get("tools") or []:
                if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                    raise ServerError(f"{self.name}: server returned a tool without a name")
                if tool["name"] in snap.tools:
                    raise ServerError(f"{self.name}: tool '{tool['name']}' is listed twice")
                snap.tools[tool["name"]] = tool
            cursor = page.get("nextCursor")
            if not cursor:
                return snap
        raise ServerError(f"{self.name}: more than {MAX_PAGES} pages of tools")
