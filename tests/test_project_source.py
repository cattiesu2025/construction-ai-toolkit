"""Project data source: the app service API client, the fixture, and per-request caching."""
import httpx
import pytest

from core_tools import data_layer, project_source
from core_tools.app_client import AccessDenied, AppClient, NotAuthenticated
from core_tools.project_source import ApiProjectSource, FixtureProjectSource, ProjectDataUnavailable

SNAPSHOT = {
    "project": {"project_id": "P1", "project_name": "One", "city": "Sydney"},
    "tasks": [
        {"task_id": "T1", "project_id": "P1", "task_name": "a", "actual_progress_pct": 100.0},
        {"task_id": "T2", "project_id": "P1", "task_name": "b", "actual_progress_pct": 0.0},
    ],
    "dependencies": [["T1", "T2"]],
    "defects": [
        {"defect_id": "D1", "defect_type": "civil", "severity": "high", "status": "open", "cost_to_fix_aud": 10.0},
        {"defect_id": "D2", "defect_type": "finish", "severity": "low", "status": "resolved", "cost_to_fix_aud": 2.5},
    ],
    "compliance": [],
}


class FakeApp:
    def __init__(self):
        self.calls: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        path = req.url.path
        if req.headers.get("authorization") != "Bearer svc-internal":
            return httpx.Response(403)
        if path == "/api/internal/projects":
            return httpx.Response(200, json=[SNAPSHOT["project"]])
        if path == "/api/internal/projects/P1/snapshot":
            return httpx.Response(200, json=SNAPSHOT)
        if path == "/api/internal/tasks":
            ids = req.url.params["ids"].split(",")
            return httpx.Response(200, json=[t for t in SNAPSHOT["tasks"] if t["task_id"] in ids])
        if path == "/api/internal/regulation-register":
            return httpx.Response(200, json=[{"regulation_code": "X", "regulation_name": "y", "category": "z"}])
        if path == "/api/internal/projects/BOOM/snapshot":
            return httpx.Response(500)
        return httpx.Response(404)


@pytest.fixture
def app_source():
    fake = FakeApp()
    client = httpx.Client(transport=httpx.MockTransport(fake), base_url="http://app",
                          headers={"authorization": "Bearer svc-internal"})
    project_source.set_source(ApiProjectSource("http://app", "svc-internal", client=client))
    yield fake
    project_source.set_source(FixtureProjectSource())


class TestApiSource:
    def test_data_layer_reads_through_the_internal_api(self, app_source):
        assert data_layer.list_project_ids() == ["P1"]
        assert [t["task_id"] for t in data_layer.tasks_for_project("P1")] == ["T1", "T2"]
        assert data_layer.edges_for_project("P1") == [("T1", "T2")]
        assert data_layer.task_edges("T2") == (["T1"], [])
        assert data_layer.not_started_task_names("P1") == ["b"]
        assert data_layer.defect_summary("P1") == {"total": 2, "open": 1, "cost": 12.5,
                                                   "by_severity": {"high": 1, "low": 1}}
        assert [d["defect_id"] for d in data_layer.defects_for_project("P1", "civil")] == ["D1"]
        assert data_layer.search_regulations("x")[0]["regulation_code"] == "X"

    def test_missing_project_reads_as_empty(self, app_source):
        assert data_layer.get_project("NOPE") is None
        assert data_layer.tasks_for_project("NOPE") == []
        assert data_layer.get_task("T999") is None

    def test_errors_are_reported_not_hidden(self, app_source):
        with pytest.raises(ProjectDataUnavailable):
            data_layer.tasks_for_project("BOOM")

    def test_request_scope_fetches_each_snapshot_once(self, app_source):
        with project_source.request_scope():
            for _ in range(5):
                data_layer.tasks_for_project("P1")
                data_layer.defects_for_project("P1")
                data_layer.get_project("P1")
        snapshots = [c for c in app_source.calls if c.url.path.endswith("/snapshot")]
        assert len(snapshots) == 1

    def test_without_a_scope_every_read_is_fresh(self, app_source):
        data_layer.tasks_for_project("P1")
        data_layer.tasks_for_project("P1")
        assert sum(c.url.path.endswith("/snapshot") for c in app_source.calls) == 2

    def test_callers_cannot_corrupt_the_cache(self, app_source):
        with project_source.request_scope():
            data_layer.tasks_for_project("P1")[0]["task_name"] = "changed"
            assert data_layer.tasks_for_project("P1")[0]["task_name"] == "a"


class TestFixtureSource:
    def test_matches_the_sample_dataset(self):
        assert len(data_layer.list_project_ids()) == 10
        assert len(data_layer.tasks_for_project("PRJ-001")) == 8
        assert sum(len(data_layer.edges_for_project(p)) for p in data_layer.list_project_ids()) == 49
        t = data_layer.get_task("T003")
        assert t["actual_start"] == "2024-05-01" and t["actual_end"] is None
        assert isinstance(t["is_critical_path"], bool) and isinstance(t["actual_progress_pct"], float)

    def test_get_source_follows_the_environment(self, monkeypatch):
        try:
            project_source.set_source(None)
            monkeypatch.delenv("APP_API_URL", raising=False)
            assert isinstance(project_source.get_source(), FixtureProjectSource)
            project_source.set_source(None)
            monkeypatch.setenv("APP_API_URL", "http://app")
            monkeypatch.delenv("INTERNAL_API_TOKEN", raising=False)
            with pytest.raises(RuntimeError, match="INTERNAL_API_TOKEN"):
                project_source.get_source()
            monkeypatch.setenv("INTERNAL_API_TOKEN", "t")
            assert isinstance(project_source.get_source(), ApiProjectSource)
        finally:
            project_source.set_source(FixtureProjectSource())


class TestAppClient:
    def _client(self, status, body=None, **kw):
        seen = {}

        def handler(req):
            seen["req"] = req
            return httpx.Response(status, json=body)
        return AppClient("cat_x", client=httpx.Client(transport=httpx.MockTransport(handler),
                                                      base_url="http://app"), **kw), seen

    def test_maps_status_codes(self):
        with pytest.raises(AccessDenied, match="nope"):
            self._client(403, {"message": "nope"})[0].call_tool("x")
        with pytest.raises(NotAuthenticated):
            self._client(401, {"message": "bad key"})[0].call_tool("x")
        assert self._client(404, {"message": "task T9 not found"})[0].call_tool("x") == {"error": "task T9 not found"}
        assert self._client(401, {})[0].whoami() is None

    def test_sends_identity_headers(self):
        client, seen = self._client(200, [], on_behalf_of="slack:U1", surface="mcp")
        client.call_tool("list_projects")
        h = seen["req"].headers
        assert h["authorization"] == "Bearer cat_x"
        assert h["x-on-behalf-of"] == "slack:U1" and h["x-surface"] == "mcp"
