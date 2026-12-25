"""Read the `mcpServers` JSON format used by Claude Desktop, Cursor and others."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class ServerSpec:
    name: str
    command: str
    args: tuple[str, ...] = ()
    # repr=False: env often holds API keys, keep them out of logs and tracebacks.
    env: dict[str, str] = field(default_factory=dict, repr=False)

    @property
    def argv(self) -> list[str]:
        return [self.command, *self.args]

    def full_env(self) -> dict[str, str]:
        return {**os.environ, **self.env}


def load_servers(path: str | Path) -> dict[str, ServerSpec]:
    """Return the stdio servers in a config file. Raises on anything unsupported."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}") from exc
    except ValueError as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from exc
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict) or not servers:
        raise ConfigError(f"{path} has no 'mcpServers' object")

    out: dict[str, ServerSpec] = {}
    for name, entry in servers.items():
        if not isinstance(entry, dict):
            raise ConfigError(f"server '{name}' must be an object")
        if "command" not in entry:
            hint = " (remote HTTP servers are not supported yet)" if "url" in entry else ""
            raise ConfigError(f"server '{name}' has no 'command'{hint}")
        args, env = entry.get("args", []), entry.get("env", {})
        if not isinstance(args, list) or not isinstance(env, dict):
            raise ConfigError(f"server '{name}': 'args' must be a list and 'env' an object")
        out[name] = ServerSpec(
            name,
            str(entry["command"]),
            tuple(map(str, args)),
            {str(k): str(v) for k, v in env.items()},
        )
    return out
