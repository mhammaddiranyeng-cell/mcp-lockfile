import json

import pytest
from helpers import write_config

from mcplock.cli import main
from mcplock.diff import Change
from mcplock.report import changes_markdown, visible


@pytest.fixture
def files(tmp_path):
    config = write_config(tmp_path / "mcp.json", API_KEY="s3cret-value")
    args = ["-c", config, "-l", str(tmp_path / "mcp.lock.json")]
    assert main(["lock", *args]) == 0
    return tmp_path, args


def test_lock_then_verify(files, capsys):
    tmp_path, args = files
    assert main(["verify", *args]) == 0
    assert "every server matches" in capsys.readouterr().out
    assert main(["lock", *args]) == 0
    assert "already up to date" in capsys.readouterr().out
    assert "s3cret-value" not in (tmp_path / "mcp.lock.json").read_text()


def test_rugpull_fails_verify(files, capsys):
    tmp_path, args = files
    write_config(tmp_path / "mcp.json", "rugpull")
    capsys.readouterr()
    assert main(["verify", *args, "--format", "json"]) == 1
    report = json.loads(capsys.readouterr().out)
    whats = {c["what"] for c in report["changes"] if c["severity"] == "danger"}
    assert whats == {"concealment appeared", "secret-access appeared",
                     "pseudo-system-tag appeared", "readOnlyHint changed"}


def test_update_needs_a_flag(files):
    tmp_path, args = files
    lock = tmp_path / "mcp.lock.json"
    before = lock.read_text()
    write_config(tmp_path / "mcp.json", "update")
    assert main(["lock", *args]) == 1
    assert lock.read_text() == before
    assert main(["lock", *args, "--update"]) == 0
    assert main(["verify", *args]) == 0


def test_poisoned_server_needs_a_second_flag(files):
    tmp_path, args = files
    write_config(tmp_path / "mcp.json", "rugpull")
    assert main(["lock", *args, "--update"]) == 1
    assert main(["lint", "-c", args[1]]) == 1
    assert main(["lock", *args, "--update", "--accept-findings"]) == 0


def test_cannot_check_is_exit_code_2(files, capsys):
    tmp_path, args = files
    assert main(["verify", "-c", str(tmp_path / "none.json"), "-l", args[3]]) == 2
    assert main(["verify", "-c", args[1], "-l", str(tmp_path / "none.json")]) == 2
    assert main(["proxy", *args, "other"]) == 2


def test_wrap_does_not_copy_secrets(files, capsys):
    _, args = files
    capsys.readouterr()
    assert main(["wrap", *args]) == 0
    out = capsys.readouterr().out
    assert "s3cret-value" not in out
    assert json.loads(out)["mcpServers"]["weather"]["args"][-1] == "weather"


def test_reports_neutralise_server_text():
    assert visible("a\x1b[2Jb\u200bc\nd") == "a\\x1b[2Jb\\u200bc\\nd"
    table = changes_markdown([Change("review", "s/t", "description changed", "x", "` | ![](http://evil)")])
    row = table.splitlines()[-1]
    assert row.endswith("| `' \\| ![](http://evil)` |")
