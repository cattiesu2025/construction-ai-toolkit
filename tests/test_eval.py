"""Eval runner: objective checks and summary math (no model calls)."""
import pytest

from evals.run_eval import objective_checks, summarize


@pytest.mark.parametrize("alerts,should_alert,expected,out", [
    (["HIGH"], True, "HIGH", (1, "HIGH", 1, 1)),
    (["HIGH", "MEDIUM"], True, "CRITICAL", (1, "HIGH", 0, 1)),
    ([], True, "MEDIUM", (0, "LOW", 0, 1)),
    ([], False, "LOW", (1, "LOW", 1, 1)),
    (["CRITICAL"], False, "LOW", (0, "CRITICAL", 0, 0)),
])
def test_objective_checks(alerts, should_alert, expected, out):
    c = objective_checks({"alerts_sent": alerts}, {"should_alert": should_alert, "expected_severity": expected})
    assert (c["alert_decision_correct"], c["alerted_severity"], c["severity_exact"], c["severity_within_one"]) == out


def test_summarize_excludes_errors_and_rates_invalid_calls():
    base = {"scores": {"correctness": 1, "specificity": 1, "actionability": 0},
            "checks": {"alert_decision_correct": 1, "severity_exact": 0, "severity_within_one": 1},
            "agent_cost_usd": 0.05, "judge_cost_usd": 0.01, "elapsed_seconds": 10,
            "tool_calls": 4, "invalid_tool_calls": 1, "recovered_text_tool_calls": 0}
    s = summarize([base, dict(base, elapsed_seconds=30), {"id": "x", "error": "boom"}])
    assert s["completed"] == 2 and s["errors"] == 1
    assert s["judge_actionability"] == 0 and s["invalid_tool_call_rate"] == 0.25
    assert s["latency_p50_s"] == 30 and s["agent_cost_total_usd"] == 0.1


def test_unjudged_cases_keep_objective_metrics():
    r = {"scores": None, "checks": {"alert_decision_correct": 1, "severity_exact": 1, "severity_within_one": 1},
         "agent_cost_usd": 0.0, "judge_cost_usd": 0.0, "elapsed_seconds": 5,
         "tool_calls": 3, "invalid_tool_calls": 0, "recovered_text_tool_calls": 0}
    s = summarize([r])
    assert s["completed"] == 1 and s["judged"] == 0
    assert s["judge_correctness"] is None and s["alert_decision_accuracy"] == 1


def test_as_of_date_pins_delay_figures(monkeypatch):
    from core_tools import schedule
    monkeypatch.setenv("AS_OF_DATE", "2026-05-17")
    a = schedule.analyze_progress_gap("T003")
    monkeypatch.setenv("AS_OF_DATE", "2026-12-07")
    b = schedule.analyze_progress_gap("T003")
    assert a["delay_days_estimate"] < b["delay_days_estimate"]
    assert 950 <= a["delay_days_estimate"] <= 990  # the "~967 days" the test cases were labelled with
