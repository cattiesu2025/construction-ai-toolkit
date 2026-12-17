"""AI service HTTP API: service-token auth, tool dispatch, insights."""
import pytest
from fastapi.testclient import TestClient

TOKEN = "svc-ai-test"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    from ai_service.app import app
    return TestClient(app)


def _tool(api, name, args=None, token=TOKEN):
    return api.post(f"/tools/{name}", json={"args": args or {}, "caller": {"user_id": "pm1", "role": "pm"}},
                    headers={"x-service-token": token})


class TestServiceAuth:
    def test_wrong_or_missing_token_is_401(self, api):
        assert _tool(api, "list_projects", token="nope").status_code == 401
        assert api.post("/tools/list_projects", json={}).status_code == 401

    def test_unconfigured_token_fails_closed(self, api, monkeypatch):
        monkeypatch.delenv("AI_SERVICE_TOKEN")
        assert _tool(api, "list_projects").status_code == 503

    def test_health_is_open_and_names_the_source(self, api):
        assert api.get("/health").json() == {"ok": True, "project_source": "FixtureProjectSource"}


class TestTools:
    def test_unknown_tool_is_404_and_bad_args_400(self, api):
        assert _tool(api, "drop_tables").status_code == 404
        assert _tool(api, "check_compliance", {"nope": 1}).status_code == 400

    def test_find_defects_structural(self, api):
        rows = _tool(api, "find_defects_by_type", {"project_id": "PRJ-001", "defect_type": "structural"}).json()
        assert rows and all("defect_id" in r for r in rows)

    def test_find_defects_empty_project(self, api):
        assert _tool(api, "find_defects_by_type", {"project_id": "PRJ-999", "defect_type": "structural"}).json() == []

    def test_check_compliance_returns_risk_level(self, api):
        assert _tool(api, "check_compliance", {"project_id": "PRJ-007"}).json()["compliance_risk"] in (
            "LOW", "MEDIUM", "HIGH")

    def test_lookup_regulation(self, api):
        rows = _tool(api, "lookup_regulation", {"keyword": "fire"}).json()
        assert rows and all(set(r) == {"regulation_code", "regulation_name", "category"} for r in rows)
        assert _tool(api, "lookup_regulation", {"keyword": "xyzzy_impossible"}).json() == []

    def test_schedule_and_progress_gap(self, api):
        assert _tool(api, "get_schedule_data", {"project_id": "PRJ-005"}).json()["total_tasks"] > 0
        gap = _tool(api, "analyze_progress_gap", {"task_id": "T042"}).json()
        assert "gap_pct" in gap and "delay_days_estimate" in gap

    def test_unscoped_results_are_returned_whole(self, api):
        """Scoping results to the user is the gateway's job, not this service's."""
        assert len(_tool(api, "list_projects").json()) == 10


class TestInsights:
    def test_insights_combine_assessment_and_forecast(self, api, monkeypatch):
        monkeypatch.setenv("AS_OF_DATE", "2024-09-30")
        body = api.post("/insights/PRJ-001", json={}, headers={"x-service-token": TOKEN}).json()
        assert body["assessment"]["severity"] in ("LOW", "MEDIUM", "HIGH", "CRITICAL")
        assert body["assessment"]["findings"]
        fc = body["forecast"]
        assert set(fc["project_finish"]) == {"p10", "p50", "p80", "p90"}
        assert 0 <= fc["prob_finish_by_planned"] <= 1
        assert all(t["status"] != "done" for t in fc["drivers"])

    def test_unknown_project_is_404(self, api):
        assert api.post("/insights/PRJ-999", json={}, headers={"x-service-token": TOKEN}).status_code == 404
