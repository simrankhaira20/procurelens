"""Day 8 (optional): a minimal MCP (Model Context Protocol) server exposing
ProcureLens's existing tools over stdio, so any MCP-compatible client (Claude
Desktop, an IDE, another agent) can call them directly -- no new business
logic, just a protocol adapter over service/tools.py's TOOL_SCHEMAS and
call_tool(), the exact same functions the Day 6 AI assistant uses. A number
still has exactly one definition, reused by the dashboard, the assistant, and
this server.

Why hand-rolled instead of the official `mcp` Python SDK: that SDK requires
Python >=3.10 (confirmed against PyPI metadata), and this project's venv is
Python 3.9 throughout -- adding a second, version-pinned venv just for this
optional 1-day item isn't worth the footprint. The MCP stdio transport itself
is simple enough to implement directly and correctly: newline-delimited
JSON-RPC 2.0 messages over stdin/stdout, no SDK required. This implements
exactly the subset of the spec a tool-calling client needs: `initialize`,
`notifications/initialized`, `tools/list`, `tools/call`.

Run it:
    python -m mcp_server.server

A client connects by spawning this as a subprocess and speaking JSON-RPC
over its stdin/stdout (see tests/test_mcp_server.py for a real, live
subprocess-based client used in tests -- not a mock of this module).
"""

import json
import sys
from typing import Any, Optional

import psycopg

from config.settings import settings
from service.tools import TOOL_SCHEMAS, ToolArgumentError, call_tool

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "procurelens-mcp", "version": "1.0.0"}


def _mcp_tool_schemas() -> list:
    """TOOL_SCHEMAS already matches Anthropic's tool shape (name/description/
    input_schema); MCP's wire format is identical except the schema key is
    camelCase (`inputSchema`). Converting here keeps TOOL_SCHEMAS as the one
    source of truth instead of maintaining a second copy."""
    return [
        {"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
        for t in TOOL_SCHEMAS
    ]


def _handle_request(conn, method: str, params: dict) -> Optional[dict]:
    """Returns the JSON-RPC `result` value, or None for a notification that
    needs no response. Raises for unknown methods -- the caller turns that
    into a JSON-RPC error response."""
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }

    if method == "notifications/initialized":
        return None  # notification, no response expected

    if method == "tools/list":
        return {"tools": _mcp_tool_schemas()}

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        try:
            result = call_tool(conn, name, arguments)
            return {"content": [{"type": "text", "text": json.dumps(result, default=str)}], "isError": False}
        except (ToolArgumentError, KeyError) as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}

    raise ValueError(f"unknown method: {method}")


def _write_message(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def serve(conn=None) -> None:
    """Reads one newline-delimited JSON-RPC message per line from stdin
    until EOF, writes responses to stdout. `conn` is injectable for tests;
    defaults to a real connection using the project's own settings."""
    own_conn = conn is None
    if own_conn:
        conn = psycopg.connect(settings.database_url, autocommit=True)

    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError:
                continue  # malformed input is dropped, not fatal to the server loop

            request_id = request.get("id")
            method = request.get("method", "")
            params = request.get("params") or {}

            try:
                result = _handle_request(conn, method, params)
            except ValueError as exc:
                if request_id is not None:
                    _write_message(
                        {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": str(exc)}}
                    )
                continue

            if request_id is not None:  # a notification (no id) gets no response
                _write_message({"jsonrpc": "2.0", "id": request_id, "result": result})
    finally:
        if own_conn:
            conn.close()


if __name__ == "__main__":
    serve()
