"""MCP server identity and authorization, over stdio identity and real HTTP.

Authorization itself happens in the app service; these tests check that the
MCP server forwards the caller's key, shows only the caller's tools, and turns
gateway denials into tool errors — and that HTTP mode never falls back to a
local identity.
"""
import json

import pytest
from starlette.testclient import TestClient

from construction_mcp.server import build_server
from tests.fake_gateway import FakeGateway


@pytest.fixture
def gateway():
    return FakeGateway()


@pytest.fixture
def stdio_server(gateway):
    return build_server(require_auth=False, client_factory=lambda key: gateway.client(key, surface="mcp"))


def _as(monkeypatch, key):
    if key is None:
        monkeypatch.delenv("MCP_API_KEY", raising=False)
    else:
        monkeypatch.setenv("MCP_API_KEY", key)


async def _tool_names(server):
    return sorted(t.name for t in await server.list_tools())


@pytest.mark.asyncio
async def test_no_identity_sees_no_tools_and_is_denied(stdio_server, monkeypatch):
    _as(monkeypatch, None)
    assert await _tool_names(stdio_server) == []
    with pytest.raises(Exception, match="unauthenticated"):
        await stdio_server.call_tool("get_schedule_data", {"project_id": "PRJ-001"})


@pytest.mark.asyncio
async def test_worker_tool_list_is_filtered(stdio_server, monkeypatch):
    _as(monkeypatch, "cat_worker")
    assert await _tool_names(stdio_server) == ["analyze_progress_gap", "get_regulation_clause",
                                               "get_schedule_data", "list_projects", "search_regulations"]


@pytest.mark.asyncio
async def test_worker_calling_hidden_tool_is_denied(stdio_server, monkeypatch):
    _as(monkeypatch, "cat_worker")
    with pytest.raises(Exception, match="role 'worker'"):
        await stdio_server.call_tool("check_compliance", {"project_id": "PRJ-001"})


@pytest.mark.asyncio
async def test_pm_denied_on_unassigned_project(stdio_server, monkeypatch):
    _as(monkeypatch, "cat_pm")
    with pytest.raises(Exception, match="PRJ-002"):
        await stdio_server.call_tool("check_compliance", {"project_id": "PRJ-002"})
    assert await stdio_server.call_tool("check_compliance", {"project_id": "PRJ-001"})


@pytest.mark.asyncio
async def test_calls_carry_the_key_and_mcp_surface(stdio_server, gateway, monkeypatch):
    _as(monkeypatch, "cat_pm")
    await stdio_server.call_tool("get_schedule_data", {"project_id": "PRJ-001"})
    sent = [r for r in gateway.requests if r.url.path.startswith("/api/tools/")][-1]
    assert sent.headers["authorization"] == "Bearer cat_pm"
    assert sent.headers["x-surface"] == "mcp"


@pytest.mark.asyncio
async def test_resources_are_built_from_authorized_calls(stdio_server, monkeypatch):
    _as(monkeypatch, "cat_worker")
    with pytest.raises(Exception):
        await stdio_server.read_resource("compliance://PRJ-001")   # role lacks compliance
    contents = await stdio_server.read_resource("schedule://PRJ-001")
    text = list(contents)[0].content
    assert "Site Preparation" in text          # T001, Alpha Crew
    assert "Foundation Excavation" not in text  # T002, Beta Crew — filtered by the gateway


@pytest.mark.asyncio
async def test_project_resource_combines_details_schedule_and_compliance(stdio_server, monkeypatch):
    _as(monkeypatch, "cat_pm")
    text = list(await stdio_server.read_resource("project://PRJ-001"))[0].content
    assert "Harbour View Apartments" in text and "Compliance Status" in text and "Total tasks" in text


@pytest.mark.asyncio
async def test_prompts_enforce_scope(stdio_server, monkeypatch):
    _as(monkeypatch, "cat_pm")
    with pytest.raises(Exception):
        await stdio_server.get_prompt("daily_report_template", {"project_id": "PRJ-002"})
    msgs = await stdio_server.get_prompt("daily_report_template", {"project_id": "PRJ-001"})
    assert "PRJ-001" in str(msgs) and "Harbour View Apartments" in str(msgs)


# ---------------------------------------------------------------- HTTP + Bearer

_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _rpc(method, params=None, id_=1):
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


_INIT = _rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "test", "version": "0"}})


@pytest.fixture
def http(gateway, monkeypatch):
    monkeypatch.setenv("MCP_API_KEY", "cat_admin")  # must be IGNORED in HTTP mode
    server = build_server(require_auth=True, public_url="http://testserver",
                          client_factory=lambda key: gateway.client(key, surface="mcp"))
    server.settings.stateless_http = True
    server.settings.json_response = True
    with TestClient(server.streamable_http_app()) as client:
        yield client


def _post(client, body, token=None):
    headers = dict(_HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return client.post("/mcp", headers=headers, content=json.dumps(body))


def test_http_without_token_is_401(http):
    resp = _post(http, _INIT)
    assert resp.status_code == 401
    assert "resource_metadata" in resp.headers.get("www-authenticate", "")


def test_http_with_bad_token_is_401(http):
    assert _post(http, _INIT, token="cat_forged").status_code == 401


def test_http_identity_comes_from_token_not_env(http):
    assert _post(http, _INIT, token="cat_worker").status_code == 200
    listed = _post(http, _rpc("tools/list", id_=2), token="cat_worker").json()
    names = sorted(t["name"] for t in listed["result"]["tools"])
    assert names == ["analyze_progress_gap", "get_regulation_clause", "get_schedule_data", "list_projects",
                     "search_regulations"]  # worker, not env's admin

    denied = _post(http, _rpc("tools/call", {"name": "check_compliance",
                                             "arguments": {"project_id": "PRJ-001"}}, 3), token="cat_worker").json()
    assert denied["result"]["isError"] is True
    assert "role 'worker'" in denied["result"]["content"][0]["text"]


def test_http_pm_happy_path(http):
    ok = _post(http, _rpc("tools/call", {"name": "check_compliance",
                                         "arguments": {"project_id": "PRJ-001"}}, 4), token="cat_pm").json()
    assert ok["result"]["isError"] is False


def test_http_disabled_user_key_rejected(http, gateway):
    gateway.keys["cat_pm"].disabled = True
    assert _post(http, _INIT, token="cat_pm").status_code == 401
