"""MCP server authentication + authorization, over stdio identity and real HTTP."""
import json
import pytest
from starlette.testclient import TestClient

from construction_mcp.server import build_server


# ---------------------------------------------------------------- stdio identity

@pytest.fixture
def stdio_server(directory):
    return build_server(require_auth=False, directory=directory)


def _as(monkeypatch, user_id):
    if user_id is None:
        monkeypatch.delenv("MCP_USER_ID", raising=False)
    else:
        monkeypatch.setenv("MCP_USER_ID", user_id)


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
    _as(monkeypatch, "worker1")
    assert await _tool_names(stdio_server) == ["analyze_progress_gap", "get_regulation_clause", "get_schedule_data", "list_projects",
                     "search_regulations"]


@pytest.mark.asyncio
async def test_worker_calling_hidden_tool_is_denied(stdio_server, monkeypatch):
    _as(monkeypatch, "worker1")
    with pytest.raises(Exception, match="role 'worker'"):
        await stdio_server.call_tool("check_compliance", {"project_id": "PRJ-001"})


@pytest.mark.asyncio
async def test_pm_denied_on_unassigned_project(stdio_server, monkeypatch):
    _as(monkeypatch, "pm1")
    with pytest.raises(Exception, match="PRJ-002"):
        await stdio_server.call_tool("check_compliance", {"project_id": "PRJ-002"})
    result = await stdio_server.call_tool("check_compliance", {"project_id": "PRJ-001"})
    assert result  # allowed


@pytest.mark.asyncio
async def test_resources_enforce_scope(stdio_server, monkeypatch):
    _as(monkeypatch, "worker1")
    with pytest.raises(Exception):
        await stdio_server.read_resource("compliance://PRJ-001")   # role lacks compliance
    contents = await stdio_server.read_resource("schedule://PRJ-001")
    text = list(contents)[0].content
    assert "Site Preparation" in text          # T001, Alpha Crew
    assert "Foundation Excavation" not in text  # T002, Beta Crew — filtered out


@pytest.mark.asyncio
async def test_prompts_enforce_scope(stdio_server, monkeypatch):
    _as(monkeypatch, "pm1")
    with pytest.raises(Exception):
        await stdio_server.get_prompt("daily_report_template", {"project_id": "PRJ-002"})
    msgs = await stdio_server.get_prompt("daily_report_template", {"project_id": "PRJ-001"})
    assert "PRJ-001" in str(msgs)


# ---------------------------------------------------------------- HTTP + Bearer

_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _rpc(method, params=None, id_=1):
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


_INIT = _rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "test", "version": "0"}})


@pytest.fixture
def http(directory, monkeypatch):
    monkeypatch.setenv("MCP_USER_ID", "admin")  # must be IGNORED in HTTP mode
    server = build_server(require_auth=True, directory=directory, public_url="http://testserver")
    server.settings.stateless_http = True
    server.settings.json_response = True
    with TestClient(server.streamable_http_app()) as client:
        yield client, directory


def _post(client, body, token=None):
    headers = dict(_HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return client.post("/mcp", headers=headers, content=json.dumps(body))


def test_http_without_token_is_401(http):
    client, _ = http
    resp = _post(client, _INIT)
    assert resp.status_code == 401
    assert "resource_metadata" in resp.headers.get("www-authenticate", "")


def test_http_with_bad_token_is_401(http, _audit_to_tmp):
    client, directory = http
    directory.add_api_key("pm1")
    assert _post(client, _INIT, token="cat_forged").status_code == 401
    events = [json.loads(line) for line in _audit_to_tmp.read_text().splitlines()]
    assert events[-1]["action"] == "auth" and events[-1]["decision"] == "deny"


def test_http_identity_comes_from_token_not_env(http):
    client, directory = http
    token = directory.add_api_key("worker1")
    assert _post(client, _INIT, token=token).status_code == 200
    listed = _post(client, _rpc("tools/list", id_=2), token=token).json()
    names = sorted(t["name"] for t in listed["result"]["tools"])
    assert names == ["analyze_progress_gap", "get_regulation_clause", "get_schedule_data", "list_projects",
                     "search_regulations"]  # worker, not env's admin

    denied = _post(client, _rpc("tools/call", {"name": "check_compliance",
                                               "arguments": {"project_id": "PRJ-001"}}, 3), token=token).json()
    assert denied["result"]["isError"] is True
    assert "role 'worker'" in denied["result"]["content"][0]["text"]


def test_http_pm_happy_path(http):
    client, directory = http
    token = directory.add_api_key("pm1")
    ok = _post(client, _rpc("tools/call", {"name": "check_compliance",
                                           "arguments": {"project_id": "PRJ-001"}}, 4), token=token).json()
    assert ok["result"]["isError"] is False


def test_http_disabled_user_key_rejected(http, users_file):
    client, directory = http
    token = directory.add_api_key("pm1")
    data = json.loads(users_file.read_text())
    next(u for u in data["users"] if u["id"] == "pm1")["disabled"] = True
    users_file.write_text(json.dumps(data))
    import os
    st = users_file.stat()
    os.utime(users_file, (st.st_atime, st.st_mtime + 5))
    assert _post(client, _INIT, token=token).status_code == 401
