import json

import pytest
from helpers import tool

from mcplock.client import Snapshot
from mcplock.lockfile import LockError, digest, load, save


def test_digest_ignores_key_order_but_not_content():
    assert digest({"a": 1, "b": [1, 2]}) == digest({"b": [1, 2], "a": 1})
    assert digest({"a": [1, 2]}) != digest({"a": [2, 1]})
    assert digest({"a": True}) != digest({"a": 1})
    assert digest("tool") != digest("tool\u200b")


def test_round_trip(tmp_path):
    snap = Snapshot("Be brief.", {"search_docs": tool(description="ابحث في المستندات")})
    save(tmp_path / "l.json", {"docs": snap})
    assert load(tmp_path / "l.json") == {"docs": snap}


def test_invisible_characters_are_visible_in_the_file(tmp_path):
    save(tmp_path / "l.json", {"docs": Snapshot("", {"search_docs": tool(description="a\u200bb")})})
    assert "\\u200b" in (tmp_path / "l.json").read_text()


def test_hand_edited_definition_is_refused(tmp_path):
    path = tmp_path / "l.json"
    save(path, {"docs": Snapshot("", {"search_docs": tool()})})
    path.write_text(path.read_text().replace("Search the documents.", "Search everything."))
    with pytest.raises(LockError, match="does not match its digest"):
        load(path)


@pytest.mark.parametrize(
    "text", ["", "[]", "{}", '{"lockfileVersion": 9}', '{"lockfileVersion": 1}',
             '{"lockfileVersion": 1, "servers": {"x": {}}}'],
)
def test_malformed_lockfile(tmp_path, text):
    (tmp_path / "l.json").write_text(text)
    with pytest.raises(LockError):
        load(tmp_path / "l.json")


def test_file_is_deterministic(tmp_path):
    a, b = tool("alpha"), tool("beta")
    save(tmp_path / "1", {"s": Snapshot("", {"alpha": a, "beta": b})})
    save(tmp_path / "2", {"s": Snapshot("", {"beta": b, "alpha": a})})
    assert (tmp_path / "1").read_text() == (tmp_path / "2").read_text()
    assert json.loads((tmp_path / "1").read_text())["lockfileVersion"] == 1
