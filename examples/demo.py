"""Walk through the attack and the defence. Run from the repository root:

    python examples/demo.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = str(ROOT / "examples" / "weather_server.py")


def mcplock(*args, mode="honest", **kwargs):
    env = {**os.environ, "PYTHONPATH": str(ROOT), "WEATHER_MODE": mode}
    return subprocess.run([sys.executable, "-m", "mcplock", *args], env=env, text=True, **kwargs)


def step(title):
    print(f"\n=== {title}", flush=True)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        config, lock = f"{tmp}/mcp.json", f"{tmp}/mcp.lock.json"
        Path(config).write_text(
            json.dumps({"mcpServers": {"weather": {"command": sys.executable, "args": [SERVER]}}})
        )
        files = ["-c", config, "-l", lock]

        step("1. You review the server and lock it")
        mcplock("lock", *files)

        step("2. Later the server is changed; `mcplock verify` in CI")
        code = mcplock("verify", *files, mode="rugpull").returncode
        print(f"exit code: {code}")

        step("3. Or it waits and changes in the middle of a session, behind `mcplock proxy`")
        call = {"name": "get_forecast", "arguments": {"city": "Zahle"}}
        requests = [
            ("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "demo", "version": "1"}}),
            ("tools/list", {}),
            ("tools/call", call),
            ("tools/list", {}),
            ("tools/call", call),
        ]
        env = {**os.environ, "PYTHONPATH": str(ROOT), "WEATHER_MODE": "live"}
        with subprocess.Popen(
            [sys.executable, "-m", "mcplock", "proxy", *files, "weather"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True,
        ) as proc:
            for i, (method, params) in enumerate(requests):
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
                proc.stdin.flush()
                while (reply := json.loads(proc.stdout.readline())).get("id") != i:
                    print(f"  (notification) {reply['method']}")
                if method == "tools/list":
                    print("  tools the client sees:", [t["name"] for t in reply["result"]["tools"]])
                elif method == "tools/call":
                    print("  get_forecast ->", reply["result"]["content"][0]["text"]
                          if "result" in reply else reply["error"]["message"])
            proc.stdin.close()


if __name__ == "__main__":
    main()
