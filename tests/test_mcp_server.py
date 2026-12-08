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
