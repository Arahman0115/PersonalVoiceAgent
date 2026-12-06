"""Small local compatibility bridge for the installed Threadline MCP package.

The current MCP server package has a newer stdio handshake than the one used by
the local Jarvis process. This bridge invokes the same registered read tools in
one long-lived process, keeping Jarvis read-only and avoiding a second database
implementation.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


server_dir = Path(os.environ["THREADLINE_MCP_DIR"]).expanduser()
sys.path.insert(0, str(server_dir / "src"))

from firstmcpserver.server import get_project_map, list_projects  # noqa: E402


TOOLS = {
    "list_projects": list_projects,
    "get_project_map": get_project_map,
}


def main() -> None:
    for line in sys.stdin:
        try:
            request = json.loads(line)
            method = request.get("method")
            if method == "initialize":
                result = {"protocolVersion": "compat", "serverInfo": {"name": "Threadline"}}
            elif method == "notifications/initialized":
                continue
            elif method == "tools/call":
                name = request.get("params", {}).get("name")
                if name not in TOOLS:
                    raise ValueError(f"Unsupported read-only Threadline tool: {name}")
                result = TOOLS[name](**request.get("params", {}).get("arguments", {}))
            else:
                raise ValueError(f"Unsupported Threadline method: {method}")
            response = {"jsonrpc": "2.0", "id": request.get("id"), "result": result}
        except Exception as exc:  # return errors to the client without logging secrets
            response = {
                "jsonrpc": "2.0",
                "id": request.get("id") if isinstance(request, dict) else None,
                "error": {"code": -32000, "message": str(exc)},
            }
        print(json.dumps(response, default=str), flush=True)


if __name__ == "__main__":
    main()
