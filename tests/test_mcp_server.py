"""Day 8 MCP server tests. These spawn mcp_server/server.py as a REAL
subprocess and speak real newline-delimited JSON-RPC 2.0 over its stdin/
stdout -- not a mock or an in-process function call. This is the only way
to actually prove the stdio wire protocol (the thing a real MCP client
depends on) works, not just that call_tool() works (already covered by
tests/test_service_tools.py).

Requires the real Postgres container (same as every other integration test
in this suite) since the server opens its own real DB connection.
"""

import json
import subprocess
import sys

import pytest

PROJECT_ROOT = __file__.rsplit("/tests/", 1)[0]


@pytest.fixture
def mcp_process():
    proc = subprocess.Popen(
        [sys.executable, "-m", "mcp_server.server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=PROJECT_ROOT,
        text=True,
        bufsize=1,
    )
    yield proc
    proc.stdin.close()
    proc.terminate()
    proc.wait(timeout=5)


def _send(proc, message: dict) -> None:
    proc.stdin.write(json.dumps(message) + "\n")
    proc.stdin.flush()


def _recv(proc) -> dict:
    line = proc.stdout.readline()
    assert line, f"no response from server (stderr: {proc.stderr.read()})"
    return json.loads(line)


def test_initialize_handshake_returns_server_info(mcp_process):
    _send(mcp_process, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    response = _recv(mcp_process)
    assert response["id"] == 1
    assert response["result"]["serverInfo"]["name"] == "procurelens-mcp"
    assert response["result"]["protocolVersion"]

    _send(mcp_process, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
    # a notification (no id) gets no response -- nothing to read here


def test_tools_list_returns_all_5_tools_with_mcp_schema_shape(mcp_process):
    _send(mcp_process, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    _recv(mcp_process)

    _send(mcp_process, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    response = _recv(mcp_process)
    tools = response["result"]["tools"]
    assert len(tools) == 5
    names = {t["name"] for t in tools}
    assert names == {
        "get_supplier_profile",
        "get_contract_spend",
        "get_top_suppliers",
        "get_supplier_concentration",
        "search_supplier_documents",
    }
    for t in tools:
        assert "inputSchema" in t  # MCP's camelCase key, not Anthropic's input_schema


def test_tools_call_get_supplier_profile_returns_real_data(mcp_process):
    _send(mcp_process, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    _recv(mcp_process)

    _send(
        mcp_process,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "get_supplier_profile", "arguments": {"supplier_name": "ACCENTURE FEDERAL"}},
        },
    )
    response = _recv(mcp_process)
    assert response["result"]["isError"] is False
    payload = json.loads(response["result"]["content"][0]["text"])
    assert payload["found"] is True
    assert payload["canonical_name"] == "ACCENTURE FEDERAL SERVICES LLC"


def test_tools_call_with_invalid_arguments_returns_error_not_crash(mcp_process):
    _send(mcp_process, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    _recv(mcp_process)

    _send(
        mcp_process,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "get_supplier_concentration", "arguments": {}},  # missing required naics_code
        },
    )
    response = _recv(mcp_process)
    assert response["result"]["isError"] is True

    # server is still alive and responsive after the error
    _send(mcp_process, {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
    response = _recv(mcp_process)
    assert len(response["result"]["tools"]) == 5


def test_unknown_method_returns_json_rpc_error(mcp_process):
    _send(mcp_process, {"jsonrpc": "2.0", "id": 1, "method": "not_a_real_method", "params": {}})
    response = _recv(mcp_process)
    assert "error" in response
    assert response["error"]["code"] == -32601


# --- Consolidated Days 6-9 pass, item 7: full protocol hardening -----------

def test_ping_returns_an_empty_successful_result(mcp_process):
    _send(mcp_process, {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}})
    response = _recv(mcp_process)
    assert response["id"] == 1
    assert response["result"] == {}
    assert "error" not in response


def test_malformed_json_returns_parse_error(mcp_process):
    mcp_process.stdin.write("{this is not valid json at all\n")
    mcp_process.stdin.flush()
    response = _recv(mcp_process)
    assert response["error"]["code"] == -32700
    assert response["id"] is None  # the id of unparseable input can never be known

    # server must still be alive and responsive afterward
    _send(mcp_process, {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
    assert _recv(mcp_process)["result"] == {}


def test_missing_jsonrpc_version_returns_invalid_request(mcp_process):
    _send(mcp_process, {"id": 1, "method": "ping", "params": {}})  # no "jsonrpc" field
    response = _recv(mcp_process)
    assert response["error"]["code"] == -32600


def test_non_string_method_returns_invalid_request(mcp_process):
    _send(mcp_process, {"jsonrpc": "2.0", "id": 1, "method": 12345, "params": {}})
    response = _recv(mcp_process)
    assert response["error"]["code"] == -32600


def test_non_object_params_returns_invalid_params(mcp_process):
    _send(mcp_process, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": "not an object"})
    response = _recv(mcp_process)
    assert response["error"]["code"] == -32602


def test_tools_call_missing_name_returns_invalid_params(mcp_process):
    _send(mcp_process, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"arguments": {}}})
    response = _recv(mcp_process)
    assert response["error"]["code"] == -32602


def test_tools_call_non_object_arguments_returns_invalid_params(mcp_process):
    _send(
        mcp_process,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_top_suppliers", "arguments": "nope"}},
    )
    response = _recv(mcp_process)
    assert response["error"]["code"] == -32602


def test_notification_with_no_id_never_receives_a_response(mcp_process):
    """A request with no "id" member at all is a notification -- per
    JSON-RPC 2.0, it must never get a response, success or error, even
    when it would otherwise be invalid (unknown method here)."""
    _send(mcp_process, {"jsonrpc": "2.0", "method": "this_method_does_not_exist", "params": {}})
    # Prove silence by sending a real, answerable request right after and
    # confirming THAT is the very next line on stdout.
    _send(mcp_process, {"jsonrpc": "2.0", "id": 99, "method": "ping", "params": {}})
    response = _recv(mcp_process)
    assert response["id"] == 99
    assert response["result"] == {}


def test_server_remains_responsive_after_a_sequence_of_every_error_kind(mcp_process):
    mcp_process.stdin.write("not valid json\n")
    mcp_process.stdin.flush()
    assert _recv(mcp_process)["error"]["code"] == -32700

    _send(mcp_process, {"id": 1, "method": "x"})  # missing jsonrpc
    assert _recv(mcp_process)["error"]["code"] == -32600

    _send(mcp_process, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": "nope"})
    assert _recv(mcp_process)["error"]["code"] == -32602

    _send(mcp_process, {"jsonrpc": "2.0", "id": 3, "method": "nonexistent"})
    assert _recv(mcp_process)["error"]["code"] == -32601

    _send(
        mcp_process,
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_supplier_concentration", "arguments": {}}},
    )
    assert _recv(mcp_process)["result"]["isError"] is True

    # still fully alive and correct after all of the above
    _send(mcp_process, {"jsonrpc": "2.0", "id": 5, "method": "tools/list", "params": {}})
    response = _recv(mcp_process)
    assert len(response["result"]["tools"]) == 5


def test_stdout_contains_only_valid_json_rpc_lines_even_after_errors(mcp_process):
    """Every response read via _recv() already has to parse as JSON or the
    test itself would fail -- this test makes that guarantee explicit by
    deliberately triggering a parse error, a tool error, and a protocol
    error in sequence and confirming the subsequent response line is still
    clean, single-line JSON (no stray log output interleaved on stdout)."""
    mcp_process.stdin.write("{{{garbage\n")
    mcp_process.stdin.flush()
    _recv(mcp_process)

    _send(
        mcp_process,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_supplier_concentration", "arguments": {}}},
    )
    _recv(mcp_process)

    _send(mcp_process, {"jsonrpc": "2.0", "id": 2, "method": "does_not_exist"})
    _recv(mcp_process)

    _send(mcp_process, {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}})
    line = mcp_process.stdout.readline()
    parsed = json.loads(line)  # raises if the line isn't clean, single-message JSON
    assert parsed["result"] == {}


def test_dispatch_handles_unexpected_tool_exception_without_leaking_detail(monkeypatch, db_conn):
    """Unit test (not a subprocess) for the one error path that can't be
    triggered through real tool arguments: an unexpected DB/runtime
    exception from call_tool itself (not a ToolArgumentError/KeyError).
    Every other MCP behavior in this file is tested live, through a real
    subprocess, above -- this one directly exercises _dispatch()."""
    import mcp_server.server as server_module

    def _boom(conn, name, arguments):
        raise RuntimeError('connection to server failed: password authentication failed for user "supplier_intel"')

    monkeypatch.setattr(server_module, "call_tool", _boom)
    result, error = server_module._dispatch(db_conn, "tools/call", {"name": "get_top_suppliers", "arguments": {}})

    assert error is None
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert "password" not in text.lower()
    assert "supplier_intel" not in text
    assert "RuntimeError" not in text
