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
JSON-RPC 2.0 messages over stdin/stdout, no SDK required.

Consolidated Days 6-9 pass, item 7 (protocol hardening): this now validates
JSON-RPC structure and returns the correct error categories (-32700 parse
error, -32600 invalid request, -32601 method not found, -32602 invalid
params, -32603 internal error), implements the standard `ping` request,
never responds to a notification (a request with no "id" member -- per the
JSON-RPC 2.0 spec this is distinct from "id": null, which IS a request
expecting a response), and keeps stdout protocol-clean: every log line goes
to stderr via its own logger (never `config.logging.configure_logging()`,
which streams to stdout -- see _configure_stderr_logging below), and every
unexpected exception -- in protocol handling OR inside a tool call -- is
caught, logged with full detail to stderr, and never allowed to crash the
read loop or leak SQL/stack-trace/credential detail to the client.

Run it:
    python -m mcp_server.server

A client connects by spawning this as a subprocess and speaking JSON-RPC
over its stdin/stdout (see tests/test_mcp_server.py for a real, live
subprocess-based client used in tests -- not a mock of this module).
"""

import json
import logging
import sys
from typing import Any, Optional, Tuple

import psycopg

from config.settings import settings
from service.tools import TOOL_SCHEMAS, ToolArgumentError, call_tool

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "procurelens-mcp", "version": "1.0.0"}

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


def _configure_stderr_logging() -> logging.Logger:
    """A dedicated logger, explicitly on stderr, that never propagates to
    the root logger -- stdout must carry ONLY newline-delimited JSON-RPC
    messages, and config.logging.configure_logging() (used elsewhere in
    this project) streams to stdout, which would corrupt the wire
    protocol here."""
    log = logging.getLogger("mcp_server")
    if not log.handlers:
        handler = logging.StreamHandler(stream=sys.stderr)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    return log


logger = _configure_stderr_logging()


def _mcp_tool_schemas() -> list:
    """TOOL_SCHEMAS already matches Anthropic's tool shape (name/description/
    input_schema); MCP's wire format is identical except the schema key is
    camelCase (`inputSchema`). Converting here keeps TOOL_SCHEMAS as the one
    source of truth instead of maintaining a second copy."""
    return [
        {"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
        for t in TOOL_SCHEMAS
    ]


def _handle_tools_call(conn, params: dict) -> Tuple[Optional[dict], Optional[dict]]:
    name = params.get("name")
    if not isinstance(name, str) or not name:
        return None, {"code": INVALID_PARAMS, "message": "Invalid params: 'name' must be a non-empty string"}

    arguments = params.get("arguments", {})
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return None, {"code": INVALID_PARAMS, "message": "Invalid params: 'arguments' must be an object"}

    try:
        tool_result = call_tool(conn, name, arguments)
        return {"content": [{"type": "text", "text": json.dumps(tool_result, default=str)}], "isError": False}, None
    except (ToolArgumentError, KeyError) as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}, None
    except Exception:
        # Unexpected DB/runtime failure: one failed tool call must not kill
        # the server, and the client must never see raw SQL, a stack trace,
        # or connection credentials -- only a sanitized message. Full detail
        # goes to stderr for debugging.
        logger.error("tool call %s(%r) raised an unexpected exception", name, arguments, exc_info=True)
        return {"content": [{"type": "text", "text": f"Tool '{name}' failed unexpectedly."}], "isError": True}, None


def _dispatch(conn, method: str, params: dict) -> Tuple[Optional[dict], Optional[dict]]:
    """Returns (result, error) -- exactly one is non-None. All 5 tools stay
    read-only, dispatched through the existing service/tools.py validator,
    same as before this hardening pass."""
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }, None

    if method == "notifications/initialized":
        return {}, None  # a notification; the caller never writes a response regardless

    if method == "ping":
        return {}, None  # standard MCP/JSON-RPC liveness check

    if method == "tools/list":
        return {"tools": _mcp_tool_schemas()}, None

    if method == "tools/call":
        return _handle_tools_call(conn, params)

    return None, {"code": METHOD_NOT_FOUND, "message": f"Method not found: {method}"}


def _write_message(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def _error_response(request_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _handle_line(conn, line: str) -> None:
    """Parses and dispatches exactly one line of input, writing at most one
    JSON-RPC response -- or none at all for a notification. Never raises:
    every failure mode (malformed JSON, invalid structure, an internal bug,
    a tool's own exception) is caught here or in _dispatch, so one bad
    message can never take the read loop down."""
    try:
        request = json.loads(line)
    except json.JSONDecodeError:
        logger.warning("received malformed JSON, dropping: %r", line[:200])
        _write_message(_error_response(None, PARSE_ERROR, "Parse error: invalid JSON"))
        return

    if not isinstance(request, dict):
        _write_message(_error_response(None, INVALID_REQUEST, "Invalid Request: must be a JSON object"))
        return

    # Per JSON-RPC 2.0: a member named "id" (even "id": null) makes this a
    # request expecting a response; its ABSENCE makes it a notification,
    # which must never receive one -- this is the one place that
    # distinction is made, so every path below can rely on it.
    is_notification = "id" not in request
    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params", {})

    if request.get("jsonrpc") != "2.0" or not isinstance(method, str) or not method:
        if not is_notification:
            _write_message(
                _error_response(request_id, INVALID_REQUEST, "Invalid Request: missing/invalid jsonrpc version or method")
            )
        return

    if params is None:
        params = {}
    if not isinstance(params, dict):
        if not is_notification:
            _write_message(_error_response(request_id, INVALID_PARAMS, "Invalid params: 'params' must be an object"))
        return

    try:
        result, error = _dispatch(conn, method, params)
    except Exception:
        logger.error("internal error handling method=%s params=%r", method, params, exc_info=True)
        if not is_notification:
            _write_message(_error_response(request_id, INTERNAL_ERROR, "Internal error"))
        return

    if is_notification:
        return  # notifications never receive a response, success or error

    if error is not None:
        _write_message({"jsonrpc": "2.0", "id": request_id, "error": error})
    else:
        _write_message({"jsonrpc": "2.0", "id": request_id, "result": result})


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
            _handle_line(conn, line)
    finally:
        if own_conn:
            conn.close()


if __name__ == "__main__":
    serve()
