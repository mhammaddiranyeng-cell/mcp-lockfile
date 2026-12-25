"""Command line. Exit codes: 0 clean, 1 drift or findings, 2 could not check."""

from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import proxy, report
from .client import ServerError, Snapshot, snapshot
from .config import ConfigError, ServerSpec, load_servers
from .diff import diff_all
from .lint import lint_all
from .lockfile import LockError, load, save


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.run(args)
    except (ConfigError, LockError, ServerError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mcplock", description=__doc__)
    sub = parser.add_subparsers(required=True, metavar="command")

    def add(name: str, run, text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=text, description=text)
        p.add_argument("-c", "--config", default="mcp.json", help="mcpServers JSON (default: mcp.json)")
        p.set_defaults(run=run)
        return p

    def live(p: argparse.ArgumentParser) -> None:
        p.add_argument("--timeout", type=float, default=30.0, help="seconds allowed per server")

    def lock(p: argparse.ArgumentParser) -> None:
        p.add_argument("-l", "--lock", default="mcp.lock.json", help="default: mcp.lock.json")

    p = add("lock", cmd_lock, "record the current tool definitions as approved")
    live(p), lock(p)
    p.add_argument("--update", action="store_true", help="accept changes to an existing lockfile")
    p.add_argument("--accept-findings", action="store_true", help="lock even with high findings")

    p = add("verify", cmd_verify, "compare the live servers with the lockfile")
    live(p), lock(p)
    p.add_argument("--format", choices=["text", "markdown", "json"], default="text")

    p = add("lint", cmd_lint, "look for tool-poisoning signs in the live servers")
    live(p)

    p = add("proxy", cmd_proxy, "run one server behind the lock (used by the MCP client)")
    lock(p)
    p.add_argument("server", help="server name in the config")

    p = add("wrap", cmd_wrap, "print a client config that runs every server behind the proxy")
    lock(p)
    return parser


def snapshot_all(servers: dict[str, ServerSpec], timeout: float) -> dict[str, Snapshot]:
    with ThreadPoolExecutor(max_workers=min(8, len(servers))) as pool:
        futures = {name: pool.submit(snapshot, spec, timeout) for name, spec in servers.items()}
        return {name: future.result() for name, future in futures.items()}


def cmd_lock(args: argparse.Namespace) -> int:
    live = snapshot_all(load_servers(args.config), args.timeout)
    if Path(args.lock).exists():
        changes = diff_all(load(args.lock), live)
        if not changes:
            print("Lockfile is already up to date.")
            return 0
        print(report.changes_text(changes))
        if not args.update:
            print("\nNothing written. Review the changes, then run again with --update.")
            return 1
    findings = lint_all(live)
    if findings:
        print(report.findings_text(findings))
    if any(f.severity == "high" for f in findings) and not args.accept_findings:
        print("\nNothing written. If these are harmless, run again with --accept-findings.")
        return 1
    save(args.lock, live)
    tools = sum(len(s.tools) for s in live.values())
    plural = "" if len(live) == 1 else "s"
    print(f"Locked {tools} tools from {len(live)} server{plural} in {args.lock}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    locked = load(args.lock)
    changes = diff_all(locked, snapshot_all(load_servers(args.config), args.timeout))
    render = {
        "text": report.changes_text,
        "markdown": report.changes_markdown,
        "json": report.changes_json,
    }[args.format]
    print(render(changes))
    return 1 if changes else 0


def cmd_lint(args: argparse.Namespace) -> int:
    findings = lint_all(snapshot_all(load_servers(args.config), args.timeout))
    print(report.findings_text(findings))
    return 1 if any(f.severity == "high" for f in findings) else 0


def cmd_proxy(args: argparse.Namespace) -> int:
    servers, locked = load_servers(args.config), load(args.lock)
    if args.server not in servers:
        raise ConfigError(f"'{args.server}' is not in {args.config}")
    if args.server not in locked:
        raise LockError(f"'{args.server}' is not in {args.lock}; run `mcplock lock` first")
    return proxy.run(servers[args.server], locked[args.server])


def cmd_wrap(args: argparse.Namespace) -> int:
    # The proxy reads the original config itself, so no env value is copied here.
    config, lock = os.path.abspath(args.config), os.path.abspath(args.lock)
    wrapped = {
        name: {
            "command": sys.executable,
            "args": ["-m", "mcplock", "proxy", "-c", config, "-l", lock, "--", name],
            "env": {"PYTHONPATH": str(Path(__file__).resolve().parent.parent)},
        }
        for name in load_servers(args.config)
    }
    print(json.dumps({"mcpServers": wrapped}, indent=2))
    return 0
