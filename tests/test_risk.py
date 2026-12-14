"""CPM, deterministic risk grading, and the hybrid agent's explanation guards."""
import json

import pytest

from core_tools import cpm, dependencies, risk
from tests.llm_fakes import ScriptedProvider

SNAPSHOT = "2024-09-30"  # latest event in the sample data is 2024-09-25


@pytest.fixture
def as_of(monkeypatch):
    monkeypatch.setenv("AS_OF_DATE", SNAPSHOT)


# ---------------------------------------------------------------- CPM (pure)

class TestCriticalPath:
    def test_chain_is_all_critical(self):
        r = cpm.critical_path({"A": 3, "B": 2, "C": 4}, [("A", "B"), ("B", "C")])
        assert [r[t].critical for t in "ABC"] == [True, True, True]
        assert (r["C"].es, r["C"].ef) == (5, 9)

    def test_parallel_branch_has_float(self):
        #   A(2) -> B(5) -> D(1)
        #   A(2) -> C(2) -> D(1)      C can slip 3 days
        r = cpm.critical_path({"A": 2, "B": 5, "C": 2, "D": 1},
                              [("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")])
        assert r["C"].total_float == 3 and r["C"].free_float == 3
        assert not r["C"].critical
        assert all(r[t].critical for t in "ABD")
        assert (r["D"].es, r["D"].lf) == (7, 8)

    def test_free_float_vs_total_float(self):
        # A(1) -> B(1) -> D(5);  C(4) -> D;   A->B chain has 2 days total float,
        # but A's free float is 0 because B starts right after it.
        r = cpm.critical_path({"A": 1, "B": 1, "C": 4, "D": 5},
                              [("A", "B"), ("B", "D"), ("C", "D")])
        assert r["A"].total_float == 2 and r["A"].free_float == 0
        assert r["B"].total_float == 2 and r["B"].free_float == 2

    def test_start_constraint_creates_float(self):
        # B may not start before day 10, so A (done on day 3) has 7 days of float.
        r = cpm.critical_path({"A": 3, "B": 2}, [("A", "B")], earliest_start={"B": 10})
        assert r["A"].total_float == 7 and r["B"].critical

    def test_cycle_rejected(self):
        with pytest.raises(ValueError, match="cycle"):
            cpm.critical_path({"A": 1, "B": 1}, [("A", "B"), ("B", "A")])


class TestProjectSchedule:
    def test_slip_beyond_float_moves_project_end(self, as_of):
        s = cpm.project_schedule("PRJ-001")
        t003 = s["tasks"]["T003"]
        # T003's slip minus its float is exactly how far the project end moves
        assert s["project_slip_days"] == t003["forecast_slip_days"] - t003["total_float_days"] > 0

    def test_float_absorbs_slip(self, as_of):
        s = cpm.project_schedule("PRJ-004")
        t020 = s["tasks"]["T020"]
        assert t020["forecast_slip_days"] > 0
        assert t020["total_float_days"] > t020["forecast_slip_days"]
        assert s["project_slip_days"] == 0

    def test_unknown_project(self):
        assert cpm.project_schedule("PRJ-999") is None


class TestCascadeRisk:
    @pytest.mark.parametrize("task,expected", [
        ("T003", "HIGH"),      # 151 d late, 48 d float -> project end moves
        ("T020", "LOW"),       # late, but float protects the end date
        ("T015", "ABSORBED"),  # forecast ahead of plan
        ("T001", "ABSORBED"),  # complete
    ])
    def test_cascade_from_float(self, as_of, task, expected):
        assert dependencies.get_task_dependencies(task)["cascade_risk"] == expected

    def test_impact_days_reported(self, as_of):
        d = dependencies.get_task_dependencies("T003")
        assert d["project_impact_days"] == d["forecast_slip_days"] - d["total_float_days"]


# ---------------------------------------------------------------- risk grading

class TestGradeSchedule:
    @pytest.mark.parametrize("gap,delay,cascade,p90,overrun,expected", [
        (80, 10, "NONE", None, 10, "LOW"),
        (80, 10, "ABSORBED", None, 10, "LOW"),
        (55, 10, "HIGH", None, 10, "CRITICAL"),
        (20, 400, "HIGH", None, 10, "CRITICAL"),
        (55, 10, "LOW", None, 10, "HIGH"),
        (30, 10, "HIGH", None, 10, "HIGH"),
        (30, 10, "LOW", None, 10, "MEDIUM"),
        (15, 20, "LOW", 14, 20, "MEDIUM"),
        (15, 10, "LOW", 30, 10, "LOW"),
        # late start inherited from predecessors: finish delay is large but the
        # task's own overrun is within P90 -> P90 band says LOW
        (15, 60, "LOW", 7, 5, "LOW"),
        (15, 60, "LOW", 7, 8, "MEDIUM"),
        (5, 10, "HIGH", None, 10, "LOW"),
    ])
    def test_rubric(self, gap, delay, cascade, p90, overrun, expected):
        assert risk.grade_schedule(gap, delay, cascade, p90, overrun)[0] == expected


class TestAssessProject:
    def test_compliance_drives_severity_when_schedule_is_fine(self, as_of):
        a = risk.assess_project("PRJ-007")  # piling ahead of schedule, crane inspection overdue
        assert a["severity"] == "MEDIUM" and a["should_alert"]
        assert a["findings"][0]["source"] == "compliance"

    def test_critical_defect(self, as_of):
        a = risk.assess_project("PRJ-003")
        assert a["severity"] == "CRITICAL"
        assert any(f["evidence"].get("defect_id") == "D006" for f in a["findings"])

    def test_findings_sorted_and_deterministic(self, as_of):
        a, b = risk.assess_project("PRJ-001"), risk.assess_project("PRJ-001")
        assert a == b
        levels = [risk.SEVERITIES.index(f["severity"]) for f in a["findings"]]
        assert levels == sorted(levels, reverse=True)

    def test_resolved_and_low_defects_ignored(self, as_of):
        a = risk.assess_project("PRJ-005")  # only a resolved low defect
        assert not any(f["source"] == "defect" for f in a["findings"])

    def test_alert_threshold(self, as_of):
        assert risk.assess_project("PRJ-007", alert_threshold="HIGH")["should_alert"] is False

    def test_unknown_project(self):
        assert "error" in risk.assess_project("PRJ-999")


# ---------------------------------------------------------------- explanation guards

def _good_reply(**over):
    body = {"headline": "Piling T003 is late and asbestos D001 is open.",
            "summary": "T003 is 151 days behind and moves the end date. D001 needs remediation. "
                       "The forecast is driven by T008.",
            "actions": [{"action": "Add a second piling rig", "owner": "Site manager", "due": "within 48h"}]}
    body.update(over)
    return json.dumps(body)


class TestForecastRule:
    def _fake(self, p_late):
        return {"prob_late_beyond_tolerance": p_late, "late_tolerance_days": 60,
                "prob_finish_by_planned": 0.2, "planned_finish": "2025-08-14",
                "project_finish": {"p50": "2025-10-26", "p90": "2026-06-12"},
                "tasks": [
                    {"task_id": "T001", "task_name": "Excavation", "task_type": "excavation",
                     "status": "done", "criticality_index": 1.0, "finish_p50": "x", "finish_p90": "x"},
                    {"task_id": "T008", "task_name": "Facade", "task_type": "facade",
                     "status": "not_started", "criticality_index": 0.72, "finish_p50": "x", "finish_p90": "y"},
                    {"task_id": "T003", "task_name": "Piling", "task_type": "piling",
                     "status": "in_progress", "criticality_index": 0.4, "finish_p50": "x", "finish_p90": "y"},
                ]}

    @pytest.mark.parametrize("p_late,expected", [(0.49, None), (0.5, "MEDIUM"), (0.69, "MEDIUM"),
                                                 (0.7, "HIGH"), (0.95, "HIGH")])
    def test_probability_maps_to_severity(self, monkeypatch, p_late, expected):
        monkeypatch.setattr(risk.forecast, "forecast_project", lambda pid: self._fake(p_late))
        found = risk._forecast_findings("PRJ-001")
        assert [f.severity for f in found] == ([expected] if expected else [])

    def test_drivers_skip_finished_tasks_and_are_citable(self, monkeypatch):
        monkeypatch.setattr(risk.forecast, "forecast_project", lambda pid: self._fake(0.8))
        f = risk._forecast_findings("PRJ-001")[0]
        assert f.source == "forecast" and f.task_id == "T008"
        assert [d["task_id"] for d in f.evidence["drivers"]] == ["T008", "T003"]
        assert "T008" in f.summary and "not started" in f.summary

    def test_forecast_error_adds_nothing(self, monkeypatch):
        monkeypatch.setattr(risk.forecast, "forecast_project", lambda pid: {"error": "no tasks"})
        assert risk._forecast_findings("PRJ-001") == []

    def test_assessment_is_reproducible(self, as_of):
        a, b = risk.assess_project("PRJ-001"), risk.assess_project("PRJ-001")
        assert a["severity"] == b["severity"] and a["findings"] == b["findings"]
        assert any(f["source"] == "forecast" for f in a["findings"])


class TestExplain:
    def _assessment(self):
        return risk.assess_project("PRJ-001")

    def test_valid_reply_accepted_first_try(self, as_of):
        from delay_agent.explain import explain
        p = ScriptedProvider(_good_reply())
        exp = explain(p, self._assessment())
        assert exp.attempts == 1 and not exp.fallback_used
        assert p.calls[0]["json_mode"] is True and p.calls[0]["tools"] == []

    def test_reply_with_fences_and_prose_is_parsed(self, as_of):
        from delay_agent.explain import explain
        exp = explain(ScriptedProvider("Sure!\n```json\n" + _good_reply() + "\n```"), self._assessment())
        assert exp.attempts == 1

    @pytest.mark.parametrize("bad,problem", [
        ("not json at all", "no JSON object"),
        (_good_reply(actions=[]), "actions"),
        (_good_reply(headline="Late piling.", summary="Behind schedule."), "cite these risk drivers"),
        (_good_reply(summary="T003, T008 and D001 are late, and T999 too."), "do not exist"),
        (_good_reply(summary="T003, T008 and D001: severity MEDIUM."), "do not state another severity"),
    ])
    def test_bad_reply_is_sent_back_then_fixed(self, as_of, bad, problem):
        from delay_agent.explain import explain
        p = ScriptedProvider(bad, _good_reply())
        exp = explain(p, self._assessment())
        assert exp.attempts == 2 and not exp.fallback_used
        assert problem in exp.guard_failures[0][0]
        assert problem in p.calls[1]["turns"][-1].text  # the model saw what to fix

    def test_persistent_failure_falls_back_to_template(self, as_of):
        from delay_agent.explain import explain
        exp = explain(ScriptedProvider("still not json"), self._assessment(), max_attempts=2)
        assert exp.fallback_used and exp.attempts == 2 and len(exp.guard_failures) == 2
        assert "T003" in exp.headline + exp.summary


# ---------------------------------------------------------------- hybrid agent

class TestHybridAgent:
    def test_code_sends_the_alert_not_the_model(self, as_of, monkeypatch):
        import delay_agent.config as cfg
        monkeypatch.setattr(cfg, "SLACK_DRY_RUN", True)
        from delay_agent.agent import run_delay_agent
        result = run_delay_agent("PRJ-001", provider=ScriptedProvider(_good_reply()), mode="hybrid")
        assert result["severity"] == risk.assess_project("PRJ-001")["severity"]
        assert result["alerts_sent"] == [result["severity"]]
        assert result["summary"].startswith("*PRJ-001")
        assert "Add a second piling rig" in result["summary"]

    def test_rules_only_needs_no_model(self, as_of):
        from delay_agent.agent import run_delay_agent
        result = run_delay_agent("PRJ-007", model="rules", mode="hybrid")
        assert result["model"] == "rules" and result["severity"] == "MEDIUM"
        assert result["token_usage"]["estimated_cost_usd"] == 0.0

    def test_no_alert_below_threshold(self, as_of, monkeypatch):
        from delay_agent import agent
        monkeypatch.setattr(agent.risk, "assess_project", lambda pid, threshold: {
            "project_id": pid, "project_name": "x", "as_of": SNAPSHOT, "severity": "LOW",
            "should_alert": False, "critical_path": [], "planned_finish": None,
            "forecast_finish": None, "project_slip_days": 0, "findings": []})
        result = agent.run_delay_agent("PRJ-001", model="rules", mode="hybrid")
        assert result["alerts_sent"] == []

    def test_unknown_mode(self):
        from delay_agent.agent import run_delay_agent
        with pytest.raises(ValueError, match="mode"):
            run_delay_agent("PRJ-001", model="rules", mode="nope")


# ---------------------------------------------------------------- ReAct investigation

def _causes(*items):
    return json.dumps({"root_causes": list(items)})


class TestInvestigation:
    def _assessment(self):
        return risk.assess_project("PRJ-001")

    def test_react_loop_grounds_causes_in_retrieved_records(self, as_of):
        from delay_agent.investigate import investigate
        p = ScriptedProvider(
            [("get_task_dependencies", {"task_id": "T003"})],
            [("list_defects", {"project_id": "PRJ-001", "task_id": "T001"})],
            _causes({"finding": "T003", "cause": "Asbestos remediation on T001 delayed the piling start.",
                     "evidence": ["D001", "T001"], "confidence": "high"}),
        )
        inv = investigate(p, self._assessment())
        assert inv.error is None and inv.tool_calls == 2 and inv.iterations == 3
        assert inv.root_causes[0]["evidence"] == ["D001", "T001"]
        assert [t["tool"] for t in inv.trace] == ["get_task_dependencies", "list_defects"]

    def test_cause_citing_unretrieved_record_is_dropped(self, as_of):
        from delay_agent.investigate import investigate
        # D002 exists in PRJ-001, but it is not in the findings and was never retrieved
        p = ScriptedProvider(
            [("analyze_progress_gap", {"task_id": "T003"})],
            _causes({"finding": "T003", "cause": "Earlier excavation defect.", "evidence": ["D002"]},
                    {"finding": "T003", "cause": "Piling is 72% complete.", "evidence": ["T003"]}),
        )
        inv = investigate(p, self._assessment())
        assert [c["evidence"] for c in inv.root_causes] == [["T003"]]
        assert "not retrieved" in inv.dropped[0]["reason"]

    def test_ids_from_the_rules_findings_count_as_seen(self, as_of):
        from delay_agent.investigate import investigate
        # D001 is in the findings the agent is given: code already retrieved it
        assert "D001" in json.dumps(self._assessment()["findings"])
        p = ScriptedProvider(
            [("analyze_progress_gap", {"task_id": "T003"})],
            _causes({"finding": "T003", "cause": "Asbestos remediation on T001.", "evidence": ["D001", "T001"]}),
        )
        inv = investigate(p, self._assessment())
        assert inv.error is None and inv.root_causes[0]["evidence"] == ["D001", "T001"]

    def test_project_id_in_evidence_is_stripped_not_fatal(self, as_of):
        from delay_agent.investigate import investigate
        p = ScriptedProvider(
            [("analyze_progress_gap", {"task_id": "T003"})],
            _causes({"cause": "Piling is behind.", "evidence": ["PRJ-001", "T003"]},
                    {"cause": "Project only.", "evidence": ["PRJ-001"]}),
        )
        inv = investigate(p, self._assessment())
        assert [c["evidence"] for c in inv.root_causes] == [["T003"]]
        assert inv.dropped[0]["reason"] == "no record ID cited"

    def test_another_projects_record_is_dropped(self, as_of):
        from delay_agent.investigate import investigate
        # D014 is a real defect, but it belongs to PRJ-008
        p = ScriptedProvider(
            [("list_defects", {"project_id": "PRJ-008"})],
            _causes({"cause": "Service clash.", "evidence": ["T003", "D014"]}),
        )
        inv = investigate(p, self._assessment())
        assert inv.root_causes == [] and "unknown IDs ['D014']" in inv.dropped[0]["reason"]

    def test_invented_ids_are_dropped(self, as_of):
        from delay_agent.investigate import investigate
        p = ScriptedProvider([("analyze_progress_gap", {"task_id": "T003"})],
                             _causes({"cause": "x", "evidence": ["D999"]}))
        inv = investigate(p, self._assessment())
        assert inv.root_causes == [] and "unknown IDs" in inv.dropped[0]["reason"]
        assert inv.error

    def test_free_text_evidence_labels_are_stripped_not_fatal(self, as_of):
        from delay_agent.investigate import investigate
        p = ScriptedProvider([("analyze_progress_gap", {"task_id": "T003"})],
                             _causes({"cause": "Piling is behind.", "evidence": ["T003", "Critical Path Analysis"]},
                                     {"cause": "Labels only.", "evidence": ["historical data"]}))
        inv = investigate(p, self._assessment())
        assert [c["evidence"] for c in inv.root_causes] == [["T003"]]
        assert inv.dropped[0]["reason"] == "no record ID cited"

    def test_task_tools_accept_and_check_project_id(self, as_of):
        from delay_agent.investigate import investigate
        p = ScriptedProvider([("analyze_progress_gap", {"task_id": "T003", "project_id": "PRJ-001"}),
                              ("get_task_dependencies", {"task_id": "T003", "project_id": "PRJ-002"})],
                             _causes({"cause": "x", "evidence": ["T003"]}))
        inv = investigate(p, self._assessment())
        assert inv.invalid_tool_calls == 0 and inv.root_causes
        last_tool_result = p.calls[1]["turns"][-1].text
        assert "belongs to PRJ-001" in last_tool_result

    def test_answer_without_any_tool_call_is_rejected(self, as_of):
        from delay_agent.investigate import investigate
        inv = investigate(ScriptedProvider(_causes({"cause": "x", "evidence": ["T003"]})), self._assessment())
        assert inv.root_causes == [] and "without retrieving" in inv.error

    def test_iteration_limit(self, as_of):
        from delay_agent.investigate import investigate
        p = ScriptedProvider([("analyze_progress_gap", {"task_id": "T003"})])
        inv = investigate(p, self._assessment(), max_iterations=3)
        assert "iterations" in inv.error

    def test_tools_are_read_only(self):
        from delay_agent.investigate import TOOLS
        names = {t["name"] for t in TOOLS}
        assert "send_slack_alert" not in names and "check_weather_impact" not in names


class TestHybridWithInvestigation:
    def test_high_severity_triggers_investigation_and_alert_shows_causes(self, as_of, monkeypatch):
        import delay_agent.config as cfg
        monkeypatch.setattr(cfg, "SLACK_DRY_RUN", True)
        from delay_agent.agent import run_delay_agent
        p = ScriptedProvider(
            [("list_defects", {"project_id": "PRJ-001", "task_id": "T001"})],
            _causes({"finding": "T003", "cause": "Asbestos on T001 pushed the piling start.",
                     "evidence": ["D001"], "confidence": "high"}),
            _good_reply(),
        )
        result = run_delay_agent("PRJ-001", provider=p, mode="hybrid")
        assert result["investigated"] and result["tool_calls"] == 1
        assert "*Root causes*" in result["summary"] and "evidence: D001" in result["summary"]
        # the explanation step was told about the verified causes
        assert "Verified root causes" in p.calls[-1]["turns"][0].text

    def test_medium_severity_skips_investigation(self, as_of):
        from delay_agent.agent import run_delay_agent
        result = run_delay_agent("PRJ-007", provider=ScriptedProvider(
            json.dumps({"headline": "WHS-NSW-2011 crane inspection overdue.",
                        "summary": "WHS-NSW-2011 is non-compliant.",
                        "actions": [{"action": "Book the crane inspection"}]})), mode="hybrid")
        assert result["severity"] == "MEDIUM" and not result["investigated"]
        assert result["tool_calls"] == 0


class TestInvestigationClauses:
    """Building-code clauses as evidence: grounded only when a search returned them."""

    CLAUSE = "WHSR2011-R445"

    @pytest.fixture(autouse=True)
    def _canned_search(self, monkeypatch):
        from delay_agent import investigate as inv_mod
        canned = {"query": "q", "retrieval": "keyword+vector",
                  "results": [{"clause_id": self.CLAUSE, "clause_ref": "R445", "heading": "Asbestos training"}]}
        monkeypatch.setitem(inv_mod._HANDLERS, "search_regulations", lambda **_: canned)

    def _run(self, *evidence_sets):
        from delay_agent.investigate import investigate
        p = ScriptedProvider(
            [("search_regulations", {"query": "asbestos in slab structural requirements"})],
            _causes(*({"finding": "T003", "cause": f"cause {i}", "evidence": ev}
                      for i, ev in enumerate(evidence_sets))),
        )
        return investigate(p, risk.assess_project("PRJ-001"))

    def test_retrieved_clause_with_project_record_is_kept(self, as_of):
        inv = self._run(["D001", self.CLAUSE])
        assert inv.root_causes[0]["evidence"] == ["D001", self.CLAUSE]

    def test_clause_alone_is_not_a_root_cause(self, as_of):
        inv = self._run([self.CLAUSE])
        assert inv.root_causes == []
        assert inv.dropped[0]["reason"] == "cites only code clauses, no project record"

    def test_clause_never_returned_by_a_search_is_dropped(self, as_of):
        inv = self._run(["D001", "WHSR2011-R291"])
        assert inv.root_causes == []
        assert "unknown IDs ['WHSR2011-R291']" in inv.dropped[0]["reason"]
