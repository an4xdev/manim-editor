"""The way into a running Studio window, for the MCP server. The window listens on
127.0.0.1 at a random port and writes the port and a token to
`<episode>/media/studio/app.json` (git-ignored) while it is open; a request is one JSON line
`{"token", "cmd", "args"}`, the answer one JSON line `{"ok", "result"}` or `{"ok": false,
"error"}`. No Qt here: the server side is `bridge_server.py`."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

TIMEOUT = 30.0


class NotRunning(RuntimeError):
    pass


def connection_file(root: Path | str) -> Path:
    return Path(root) / "media" / "studio" / "app.json"


def call(root: Path | str, cmd: str, timeout: float = TIMEOUT, **args: Any) -> Any:
    """Send one command to the window open on the episode at root; its result."""
    path = connection_file(root)
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        conn = socket.create_connection(("127.0.0.1", int(info["port"])), timeout=timeout)
    except (OSError, ValueError, KeyError) as e:
        raise NotRunning(
            f"Studio is not running on {Path(root).resolve()} (start it with app_launch or "
            f"`uv run studio {root}`)"
        ) from e
    with conn:
        line = {"token": info.get("token"), "cmd": cmd, "args": args}
        conn.sendall(json.dumps(line).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            chunk = conn.recv(65536)
            if not chunk:
                raise NotRunning("Studio closed the connection")
            data += chunk
    reply = json.loads(data)
    if not reply.get("ok"):
        raise ValueError(reply.get("error", "failed"))
    return reply.get("result")
