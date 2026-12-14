"""Shared authorization layer: RBAC, project/crew scoping, API keys, audit."""
import json
import pytest

from core_tools.authz import (
    AccessDenied, UserDirectory, authorize, guard_project_access, guarded_call, hash_api_key,
)


def _audit(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


class TestUserDirectory:
    def test_lookup_by_slack_id(self, directory):
        p = directory.by_slack_id("UWORKER01")
        assert p.user_id == "worker1" and p.role == "worker" and p.crew == "Alpha Crew"

    def test_unknown_and_disabled_users_resolve_to_none(self, directory):
        assert directory.by_slack_id("UNKNOWN") is None
        assert directory.by_slack_id("UGONE0001") is None
        assert directory.by_id("gone") is None

    def test_api_key_roundtrip_stores_only_hash(self, directory, users_file):
        token = directory.add_api_key("pm1")
        assert directory.by_api_key(token).user_id == "pm1"
        stored = users_file.read_text()
        assert token not in stored and hash_api_key(token) in stored

    def test_bad_api_key_rejected(self, directory):
        directory.add_api_key("pm1")
        assert directory.by_api_key("cat_wrong") is None
        assert directory.by_api_key("") is None

    def test_reloads_when_file_changes(self, directory, users_file):
        assert directory.by_id("pm1") is not None
        data = json.loads(users_file.read_text())
        data["users"][1]["disabled"] = True
        users_file.write_text(json.dumps(data))
        import os
        st = users_file.stat()
        os.utime(users_file, (st.st_atime, st.st_mtime + 5))
        assert directory.by_id("pm1") is None

    @pytest.mark.parametrize("entry", [
        {"id": "x", "role": "superuser", "projects": "*"},
        {"id": "x", "role": "pm", "projects": "*"},            # only admin may have '*'
        {"id": "x", "role": "pm"},                              # projects required
        {"id": "x", "role": "worker", "projects": ["PRJ-001"]},  # crew required
    ])
    def test_invalid_entries_rejected(self, tmp_path, entry):
        path = tmp_path / "bad.json"
        path.write_text(json.dumps({"users": [entry]}))
        with pytest.raises(ValueError):
            UserDirectory(path).by_id("x")


class TestRolePermissions:
    def test_unauthenticated_denied(self):
        with pytest.raises(AccessDenied, match="unauthenticated"):
            authorize(None, "get_schedule_data", {"project_id": "PRJ-001"})

    def test_unknown_tool_denied(self, directory):
        with pytest.raises(AccessDenied, match="unknown tool"):
            authorize(directory.by_id("admin"), "drop_tables", {})

    @pytest.mark.parametrize("tool,args", [
        ("check_compliance", {"project_id": "PRJ-001"}),
        ("find_defects_by_type", {"project_id": "PRJ-001", "defect_type": "structural"}),
        ("get_all_defects", {"project_id": "PRJ-001"}),
        ("lookup_regulation", {"keyword": "fire"}),
    ])
    def test_worker_cannot_call_pm_tools(self, directory, tool, args):
        with pytest.raises(AccessDenied, match="role 'worker'"):
            authorize(directory.by_id("worker1"), tool, args)

    def test_allowed_tools_per_role(self, directory):
        assert directory.by_id("worker1").allowed_tools() == [
            "list_projects", "get_schedule_data", "analyze_progress_gap",
            "search_regulations", "get_regulation_clause"]
        assert len(directory.by_id("pm1").allowed_tools()) == 10
        assert len(directory.by_id("admin").allowed_tools()) == 10


class TestDataScope:
    def test_pm_cannot_read_unassigned_project(self, directory):
        with pytest.raises(AccessDenied, match="PRJ-002"):
            authorize(directory.by_id("pm1"), "check_compliance", {"project_id": "PRJ-002"})

    def test_pm_can_read_assigned_project(self, directory):
        authorize(directory.by_id("pm1"), "check_compliance", {"project_id": "PRJ-001"})

    def test_admin_can_read_any_project(self, directory):
        authorize(directory.by_id("admin"), "check_compliance", {"project_id": "PRJ-007"})

    def test_missing_project_id_denied(self, directory):
        with pytest.raises(AccessDenied):
            authorize(directory.by_id("pm1"), "check_compliance", {})

    def test_worker_task_in_own_crew_allowed(self, directory):
        authorize(directory.by_id("worker1"), "analyze_progress_gap", {"task_id": "T001"})  # Alpha Crew

    def test_worker_task_of_other_crew_denied(self, directory):
        with pytest.raises(AccessDenied):
            authorize(directory.by_id("worker1"), "analyze_progress_gap", {"task_id": "T002"})  # Beta

    def test_worker_own_crew_but_other_project_denied(self, directory):
        with pytest.raises(AccessDenied):
            authorize(directory.by_id("worker1"), "analyze_progress_gap", {"task_id": "T009"})  # PRJ-002

    def test_pm_task_in_other_project_denied(self, directory):
        with pytest.raises(AccessDenied):
            authorize(directory.by_id("pm1"), "analyze_progress_gap", {"task_id": "T009"})

    def test_unknown_task_same_error_as_forbidden_for_non_admin(self, directory):
        with pytest.raises(AccessDenied, match="no access to task"):
            authorize(directory.by_id("pm1"), "analyze_progress_gap", {"task_id": "T999"})


class TestGuardedCall:
    def test_list_projects_is_cut_to_the_users_projects(self, directory):
        pm = directory.by_id("pm1")
        result = guarded_call(pm, "list_projects", {}, surface="test")
        assert result and all(pm.can_see_project(p["project_id"]) for p in result)
        everything = guarded_call(directory.by_id("admin"), "list_projects", {}, surface="test")
        assert len(everything) == 10 and len(result) < len(everything)

    def test_list_projects_reports_status(self, directory):
        result = guarded_call(directory.by_id("admin"), "list_projects", {}, surface="test")
        assert {p["status"] for p in result} <= {"not_started", "in_progress", "completed"}
        assert {"project_id", "project_name", "city", "planned_end_date"} <= set(result[0])

    def test_worker_schedule_is_filtered_to_crew_and_totals_recomputed(self, directory):
        result = guarded_call(directory.by_id("worker1"), "get_schedule_data",
                              {"project_id": "PRJ-001"}, surface="test")
        assert result["tasks"], "expected Alpha Crew tasks"
        assert {t["crew"] for t in result["tasks"]} == {"Alpha Crew"}
        assert result["total_tasks"] == len(result["tasks"])
        assert result["scoped_to_crew"] == "Alpha Crew"

    def test_pm_schedule_is_unfiltered(self, directory):
        result = guarded_call(directory.by_id("pm1"), "get_schedule_data",
                              {"project_id": "PRJ-001"}, surface="test")
        assert len({t["crew"] for t in result["tasks"]}) > 1

    def test_allow_and_deny_are_audited(self, directory, _audit_to_tmp):
        guarded_call(directory.by_id("pm1"), "check_compliance", {"project_id": "PRJ-001"}, surface="test")
        with pytest.raises(AccessDenied):
            guarded_call(directory.by_id("pm1"), "check_compliance", {"project_id": "PRJ-002"}, surface="test")
        events = _audit(_audit_to_tmp)
        assert [e["decision"] for e in events] == ["allow", "deny"]
        assert events[0]["user_id"] == "pm1" and events[0]["target"] == "check_compliance"
        assert events[1]["args"] == {"project_id": "PRJ-002"} and "PRJ-002" in events[1]["reason"]

    def test_guard_project_access_requires_every_tool(self, directory):
        with pytest.raises(AccessDenied, match="lacks check_compliance"):
            guard_project_access(directory.by_id("worker1"), "PRJ-001",
                                 required_tools=("get_schedule_data", "check_compliance"),
                                 surface="test", action="resource", target="project://PRJ-001")


def test_regulation_search_is_reference_data_for_every_role(directory, monkeypatch):
    """Building-code text has no project scope: workers may search it, nothing project-level leaks."""
    from core_tools.authz import authorize
    monkeypatch.setenv("REGULATION_EMBED_MODEL", "hash-256")
    for user in ("worker1", "pm1", "admin"):
        authorize(directory.by_id(user), "search_regulations", {"query": "fire doors"})
        authorize(directory.by_id(user), "get_regulation_clause", {"clause_id": "C3D3"})
