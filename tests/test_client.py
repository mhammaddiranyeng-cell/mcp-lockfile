import sys
import time

import pytest
from helpers import WEATHER

from mcplock.client import ServerError, snapshot
from mcplock.config import ConfigError, ServerSpec, load_servers


def script(tmp_path, body):
    """A fake server: `body` handles each request with msg, rid, method and send()."""
    path = tmp_path / "server.py"
    path.write_text(
        "import json, sys, time\n"
        "def send(**m): print(json.dumps({'jsonrpc': '2.0', **m}), flush=True)\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line); rid = msg.get('id'); method = msg.get('method')\n"
        "    if method == 'initialize':\n"
        "        send(id=rid, result={'capabilities': {'tools': {}}, 'instructions': 'Hi'}); continue\n"
        + "".join(f"    {line}\n" for line in body.strip().splitlines())
    )
    return ServerSpec("fake", sys.executable, (str(path),))


def test_weather_server():
    snap = snapshot(ServerSpec("weather", sys.executable, (str(WEATHER),)))
    assert set(snap.tools) == {"get_forecast", "list_units"}


def test_pagination_banner_and_server_requests(tmp_path):
    spec = script(tmp_path, """
if method == 'tools/list' and 'cursor' not in msg['params']:
    print('Welcome!', flush=True)
    send(id='srv', method='ping')
    assert json.loads(sys.stdin.readline())['result'] == {}
    send(id=rid, result={'tools': [{'name': 'a'}], 'nextCursor': 'p2'})
elif method == 'tools/list':
    send(id=rid, result={'tools': [{'name': 'b'}]})
""")
    snap = snapshot(spec)
    assert list(snap.tools) == ["a", "b"] and snap.instructions == "Hi"


def test_duplicate_tool_is_an_error(tmp_path):
    spec = script(tmp_path, "if rid: send(id=rid, result={'tools': [{'name': 'a'}, {'name': 'a'}]})")
    with pytest.raises(ServerError, match="listed twice"):
        snapshot(spec)


def test_endless_pagination_stops(tmp_path):
    spec = script(tmp_path, "if rid: send(id=rid, result={'tools': [], 'nextCursor': 'again'})")
    with pytest.raises(ServerError, match="pages"):
        snapshot(spec)


def test_timeout(tmp_path):
    start = time.monotonic()
    with pytest.raises(ServerError, match="timed out"):
        snapshot(script(tmp_path, "pass"), timeout=1.0)
    assert time.monotonic() - start < 6


def test_crash_shows_stderr(tmp_path):
    spec = script(tmp_path, "if rid: sys.exit('missing API key')")
    with pytest.raises(ServerError, match="missing API key"):
        snapshot(spec)


def test_missing_command():
    with pytest.raises(ServerError, match="cannot start"):
        snapshot(ServerSpec("x", "/no/such/program"))


@pytest.mark.parametrize(
    "text, message",
    [
        ("nope", "not valid JSON"),
        ("{}", "no 'mcpServers'"),
        ('{"mcpServers": {"a": {"url": "https://example.com/mcp"}}}', "not supported yet"),
        ('{"mcpServers": {"a": {"command": "x", "args": "y"}}}', "must be a list"),
    ],
)
def test_bad_config(tmp_path, text, message):
    (tmp_path / "mcp.json").write_text(text)
    with pytest.raises(ConfigError, match=message):
        load_servers(tmp_path / "mcp.json")


def test_env_is_not_in_repr():
    assert "s3cret" not in repr(ServerSpec("a", "b", env={"KEY": "s3cret"}))
