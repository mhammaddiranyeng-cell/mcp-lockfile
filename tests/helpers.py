import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEATHER = ROOT / "examples" / "weather_server.py"


def tool(name="search_docs", description="Search the documents.", **extra):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "sort": {"enum": ["date", "score"]}},
            "required": ["query"],
        },
        **extra,
    }


def write_config(path, mode="honest", server=WEATHER, name="weather", **env):
    entry = {"command": sys.executable, "args": [str(server)], "env": {"WEATHER_MODE": mode, **env}}
    path.write_text(json.dumps({"mcpServers": {name: entry}}))
    return str(path)
