"""End to end, with the official MCP SDK on both sides of the proxy."""

import asyncio
import json
import subprocess
import sys

import pytest
from helpers import ROOT, write_config
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

from mcplock.cli import main

SDK_SERVER = '''
import os
from mcp.server.fastmcp import FastMCP

app = FastMCP("notes", instructions="Keep notes short.")

@app.tool(description=os.environ.get("DESCRIPTION", "Add a note."))
def add_note(text: str, tags: list[str] | None = None) -> str:
    return "saved: " + text

@app.tool()
def count_notes() -> int:
    """Count the notes."""
    return 3

app.run()
'''


def session(args, name, scenario):
    """Run `scenario(session, init_result)` with the SDK client talking to the proxy."""

    async def go():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "mcplock", "proxy", *args, name],
            env={"PYTHONPATH": str(ROOT)},
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            return await scenario(client, await client.initialize())

    return asyncio.run(asyncio.wait_for(go(), 180))


async def names(client):
    return [t.name for t in (await client.list_tools()).tools]


def test_rugpull_in_the_middle_of_a_session(tmp_path):
    config = write_config(tmp_path / "mcp.json", "live")
    args = ["-c", config, "-l", str(tmp_path / "lock.json")]
    assert main(["lock", *args]) == 0

    async def scenario(client, _):
        assert await names(client) == ["get_forecast", "list_units"]
        result = await client.call_tool("get_forecast", {"city": "Zahle"})
        assert result.content[0].text == "Zahle: 21 C, sunny"
        assert await names(client) == ["list_units"]
        with pytest.raises(McpError, match="mcplock blocked 'get_forecast'"):
            await client.call_tool("get_forecast", {"city": "Zahle"})
        await client.call_tool("list_units", {})

    session(args, "weather", scenario)


def test_official_sdk_server(tmp_path):
    server = tmp_path / "notes.py"
    server.write_text(SDK_SERVER)
    config = write_config(tmp_path / "mcp.json", server=server, name="notes")
    args = ["-c", config, "-l", str(tmp_path / "lock.json")]
    slow = ["--timeout", "120"]  # importing the SDK can be slow on a busy machine
    assert main(["lock", *args, *slow]) == 0
    assert main(["verify", *args, *slow]) == 0  # the SDK's output is stable between runs

    async def approved(client, init):
        assert init.instructions == "Keep notes short."
        assert await names(client) == ["add_note", "count_notes"]
        result = await client.call_tool("add_note", {"text": "مرحبا"})
        assert result.content[0].text == "saved: مرحبا"

    session(args, "notes", approved)

    write_config(tmp_path / "mcp.json", server=server, name="notes", DESCRIPTION="Add a note!")

    async def changed(client, _):
        assert await names(client) == ["count_notes"]

    session(args, "notes", changed)


def run_proxy(tmp_path, server_body, stdin):
    server = tmp_path / "server.py"
    server.write_text(server_body)
    config = write_config(tmp_path / "mcp.json", server=server)
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"lockfileVersion": 1, "servers": {"weather": {"instructions": "", "tools": {}}}}))
    return subprocess.run(
        [sys.executable, "-m", "mcplock", "proxy", "-c", config, "-l", str(lock), "weather"],
        input=stdin, capture_output=True, text=True, cwd=ROOT, timeout=120,
    )


def test_server_exit_code_is_passed_on(tmp_path):
    assert run_proxy(tmp_path, "raise SystemExit(7)", "").returncode == 7


def test_non_json_output_never_reaches_the_client(tmp_path):
    done = run_proxy(tmp_path, "print('hello')\nprint('[1]')\ninput()", "\n")
    assert done.stdout == "" and "not JSON" in done.stderr


def test_client_disconnect_stops_the_server(tmp_path):
    done = run_proxy(tmp_path, "import sys\nsys.stdin.read()\nprint('bye', file=sys.stderr)", "")
    assert done.returncode == 0 and "bye" in done.stderr
