"""Read-only Threadline MCP access for JARVIS planning questions."""
from __future__ import annotations

import json
import os
import re
import select
import subprocess
import threading
import time
from pathlib import Path
from typing import Any


INCOMPLETE_WORDS = re.compile(
    r"\b(?:task|tasks|deliverable|deliverables|open|incomplete|remaining|unfinished|workstream|subproject|project)\b",
    re.IGNORECASE,
)


class ThreadlineMCPError(RuntimeError):
    """A recoverable Threadline MCP failure."""


class ThreadlineMCPClient:
    def __init__(self) -> None:
        server_dir = os.getenv("THREADLINE_MCP_DIR")
        self.server_dir = Path(server_dir).expanduser() if server_dir else None
        self.email = os.getenv("THREADLINE_USER_EMAIL")
        self._process: subprocess.Popen[str] | None = None
        self._request_id = 0
        self._lock = threading.Lock()

    def _start(self) -> None:
        if self.server_dir is None or not self.email:
            raise ThreadlineMCPError("Configure the local Threadline directory and account first.")
        python = Path(os.getenv("THREADLINE_MCP_PYTHON", self.server_dir / ".venv/bin/python")).expanduser()
        self._process = subprocess.Popen(
            [str(python), "-u", str(Path(__file__).with_name("threadline_mcp_runner.py"))],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            env={
                **os.environ,
                "THREADLINE_USER_EMAIL": self.email,
                "THREADLINE_MCP_DIR": str(self.server_dir),
                "UV_CACHE_DIR": os.getenv("UV_CACHE_DIR", "/tmp/uv-cache-threadline"),
            },
        )
        self._request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "jarvis", "version": "1.0"},
            },
        )
        self._notify("notifications/initialized", {})

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        process = self._process
        if not process or not process.stdin:
            raise ThreadlineMCPError("Threadline MCP is not running.")
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n")
        process.stdin.flush()

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        process = self._process
        if not process or not process.stdin or not process.stdout:
            raise ThreadlineMCPError("Threadline MCP is not running.")
        self._request_id += 1
        request_id = self._request_id
        process.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}) + "\n"
        )
        process.stdin.flush()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            readable, _, _ = select.select([process.stdout], [], [], remaining)
            if not readable:
                continue
            line = process.stdout.readline()
            if not line:
                raise ThreadlineMCPError("Threadline MCP exited unexpectedly.")
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                error = message["error"]
                raise ThreadlineMCPError(str(error.get("message", error)))
            return message.get("result", {})
        raise ThreadlineMCPError(f"Threadline MCP timed out while calling {method}.")

    def _close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)

    def call(self, name: str, arguments: dict[str, Any]) -> Any:
        with self._lock:
            try:
                if self._process is None or self._process.poll() is not None:
                    self._start()
                result = self._request("tools/call", {"name": name, "arguments": arguments})
                return _decode_result(result)
            except (OSError, ThreadlineMCPError, ValueError) as exc:
                self._close()
                raise ThreadlineMCPError(str(exc)) from exc


def _decode_result(result: Any) -> Any:
    if not isinstance(result, dict):
        return result
    structured = result.get("structuredContent")
    if structured is not None:
        return structured.get("result", structured) if isinstance(structured, dict) else structured
    for block in result.get("content", []):
        if block.get("type") == "text":
            try:
                return json.loads(block["text"])
            except (KeyError, TypeError, json.JSONDecodeError):
                return block.get("text", "")
    return result


def _walk(nodes: list[dict[str, Any]], path: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for node in nodes:
        current_path = (*path, node.get("title", ""))
        if node.get("type") == "task":
            found.append({**node, "path": current_path})
        found.extend(_walk(node.get("children", []), current_path))
    return found


def _find_scope(nodes: list[dict[str, Any]], text: str) -> dict[str, Any] | None:
    candidates = [node for node in nodes if node.get("type") in {"subproject", "workstream"}]
    matches = [node for node in candidates if re.search(rf"\b{re.escape(node.get('title', ''))}\b", text, re.IGNORECASE)]
    return max(matches, key=lambda node: len(node.get("title", "")), default=None)


class ThreadlineAssistant:
    def __init__(self) -> None:
        self.client = ThreadlineMCPClient()

    def context_for(self, text: str) -> str | None:
        if not self.client.server_dir or not self.client.email or not INCOMPLETE_WORDS.search(text):
            return None
        projects = self.client.call("list_projects", {"include_archived": False})
        if not isinstance(projects, list):
            return None
        project = max(
            (item for item in projects if re.search(rf"\b{re.escape(item.get('title', ''))}\b", text, re.IGNORECASE)),
            key=lambda item: len(item.get("title", "")),
            default=None,
        )
        if project is None:
            return None
        project_map = self.client.call("get_project_map", {"project": project["id"]})
        if not isinstance(project_map, dict):
            return None
        roots = project_map.get("workstreams", [])
        scope = _find_scope(roots, text)
        nodes = scope.get("children", []) if scope else roots
        tasks = [item for item in _walk(nodes) if item.get("status") != "completed"]
        if not tasks:
            scope_label = f" in {scope['title']}" if scope else ""
            return f"Threadline data for {project['title']}{scope_label} shows no incomplete tasks."
        scope_label = f" / {scope['title']}" if scope else ""
        lines = [
            f"Threadline workspace data for project {project['title']}{scope_label}.",
            "Use these tasks as the source of truth. Do not invent tasks or statuses.",
            "The user wants the incomplete deliverables and a practical finishing plan.",
        ]
        for index, task in enumerate(tasks[:60], 1):
            path = " / ".join(part for part in task.get("path", ())[:-1] if part)
            parent = f" [{path}]" if path else ""
            lines.append(f"{index}. {task.get('title', '').strip()} — {task.get('status', 'unknown')}{parent}")
        if len(tasks) > 60:
            lines.append(f"There are {len(tasks) - 60} additional incomplete tasks not expanded here.")
        return "\n".join(lines)


THREADLINE = ThreadlineAssistant()
