"""stdio proxy: client <-> Guard <-> real server.

Messages are parsed and written out again, never copied through, so the client
cannot read a line differently from the way the guard read it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from typing import Any, Iterator

from .client import Snapshot, stop
from .config import ServerSpec
from .guard import Guard, Out


def read_lines(fd: int) -> Iterator[bytes]:
    """Lines from a raw descriptor. Unlike sys.stdin this holds no lock at exit."""
    buffer = b""
    while chunk := os.read(fd, 65536):
        *lines, buffer = (buffer + chunk).split(b"\n")
        yield from lines
    if buffer:
        yield buffer


def run(spec: ServerSpec, locked: Snapshot, stdin_fd: int = 0, stdout_fd: int = 1) -> int:
    """Serve until either side closes. Returns the exit code."""

    def log(text: str) -> None:
        print(f"[mcplock {spec.name}] {text}", file=sys.stderr, flush=True)

    guard = Guard(locked, log)
    lock = threading.Lock()  # one message at a time through the guard, whole lines out
    try:
        proc = subprocess.Popen(
            spec.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=spec.full_env()
        )
    except OSError as exc:
        log(f"cannot start '{spec.command}': {exc.strerror}")
        return 2

    def deliver(out: Out) -> None:
        for msg in out.to_client:
            _write_all(stdout_fd, _encode(msg))
        for msg in out.to_server:
            proc.stdin.write(_encode(msg))
            proc.stdin.flush()

    def pump(lines: Iterator[bytes], handle: Any, side: str) -> None:
        for line in lines:
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except (ValueError, RecursionError):
                log(f"dropped a line from the {side} that is not JSON")
                continue
            with lock:
                deliver(handle(msg))

    def client_side() -> None:
        try:
            pump(read_lines(stdin_fd), guard.from_client, "client")
        except OSError:
            pass  # the server has gone; the main thread reports it
        finally:
            stop(proc)

    threading.Thread(target=client_side, daemon=True).start()
    try:
        pump(read_lines(proc.stdout.fileno()), guard.from_server, "server")
    except OSError:
        pass  # the client has gone
    stop(proc)
    return 0 if proc.returncode in (0, None) or proc.returncode < 0 else proc.returncode


def _encode(msg: dict[str, Any]) -> bytes:
    return json.dumps(msg, separators=(",", ":")).encode() + b"\n"


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]
