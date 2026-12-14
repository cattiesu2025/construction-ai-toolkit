"""Deterministic schedule-risk grading.

The severity rubric used to live in the agent's system prompt, and the LLM was
trusted to apply it and to remember to send the alert. Small models skipped
steps, graded from partial evidence, or wrote "Slack alert: ..." without ever
calling the tool. The rubric is deterministic, so it lives here as code: the
same project data always produces the same severity, every rule that fired is
listed with its evidence, and it can be unit-tested. The LLM's job shrinks to
explaining these findings and proposing actions.

Rubric (one finding per signal; project severity = the highest finding):

Schedule (each in-progress task; cascade risk = forecast slip vs CPM float)
  cascade NONE / ABSORBED (slip fits in float)         -> LOW
  (gap > 50% or delay > 365 d) and cascade HIGH        -> CRITICAL
                         (HIGH = the slip moves the project end date)
  gap > 50% and cascade LOW                            -> HIGH
  gap 25-50% and cascade HIGH                          -> HIGH
  gap 25-50% and cascade LOW                           -> MEDIUM
  gap 10-25%                                           -> MEDIUM, LOW if the task's own
                         overrun (projected - planned duration) is within the
                         historical P90 overrun for its task type (DSLIB),
                         shifted by the expected rain-day difference between
                         the project's city and the benchmark climate over the
                         task's months (core_tools.climate)
  gap < 10%                                            -> LOW
Open defects
  severity critical, or cost to fix > $500K            -> CRITICAL
  severity high                                        -> HIGH
  severity medium (rework required)                    -> MEDIUM
Compliance (non-compliant only)
  key approval: structural certificate or planning/DA  -> HIGH
  anything else (WHS, environmental, ...)              -> MEDIUM
Forecast (Monte Carlo over the whole network, core_tools.forecast)
  P(finish > 10% of the planned duration late) >= 70%  -> HIGH
  P(...) >= 50%                                        -> MEDIUM
  The schedule rules only see tasks already under way; the forecast also
  covers tasks not started yet (their type's history, the season's rain, the
  float they have). Backtested on 64 real DSLIB projects
  (core_tools.rule_backtest): the 50% cut-off is fixed, not fitted, and the
  70% cut-off was chosen by grouped cross-validation.

An alert is sent when the project severity reaches the threshold (default MEDIUM).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from core_tools import data_layer, dependencies, forecast, history, schedule

SEVERITIES = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
ALERT_THRESHOLD = "MEDIUM"
DEFECT_COST_CRITICAL_AUD = 500_000
KEY_APPROVAL_CATEGORIES = {"structural", "planning"}
FORECAST_MEDIUM_P = 0.5
FORECAST_HIGH_P = 0.7
FORECAST_DRIVERS = 3


@dataclass
class Finding:
    source: str          # schedule | defect | compliance
    severity: str
    rule: str            # which rubric line fired
    summary: str
    task_id: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)


def _max_severity(levels: list[str]) -> str:
    return max(levels, key=SEVERITIES.index, default="LOW")


def grade_schedule(gap_pct: float, delay_days: int, cascade_risk: str,
                   p90_delay_days: int | None, overrun_days: int) -> tuple[str, str]:
    """Severity and the rule that produced it for one in-progress task.

    delay_days is projected minus planned finish; overrun_days is the task's
    own part of it (projected minus planned duration), the quantity the
    historical P90 is measured in.
    """
    if cascade_risk in ("NONE", "ABSORBED"):
        return "LOW", f"cascade {cascade_risk}: slip fits within float"
    high_cascade = cascade_risk == "HIGH"
    if (gap_pct > 50 or delay_days > 365) and high_cascade:
        return "CRITICAL", "gap > 50% or delay > 365 d and the slip moves the project end date"
    if gap_pct > 50:
        return "HIGH", "gap > 50%, float protects the project end date"
    if gap_pct >= 25:
        if high_cascade:
            return "HIGH", "gap 25-50% and the slip moves the project end date"
        return "MEDIUM", "gap 25-50%, float protects the project end date (capped at MEDIUM)"
    if gap_pct >= 10:
        if p90_delay_days is not None and overrun_days <= p90_delay_days:
            return "LOW", "gap 10-25% but own overrun within historical P90"
        return "MEDIUM", "gap 10-25%"
    return "LOW", "gap < 10%"


def _schedule_findings(project_id: str, city: str | None) -> list[Finding]:
    findings = []
    for task in data_layer.tasks_for_project(project_id):
        progress = float(task["actual_progress_pct"] or 0)
        if not task["actual_start"] or task["actual_end"] or progress >= 100:
            continue
        gap = schedule.analyze_progress_gap(task["task_id"])
        deps = dependencies.get_task_dependencies(task["task_id"])
        bench = history.get_history_delays(
            task["task_type"], city or "Sydney", start=task["actual_start"],
            duration_days=gap["planned_duration_days"])
        p90 = bench["p90_adjusted_days"] if bench.get("found") else None
        weather_adj = (bench.get("weather_adjustment") or {}).get("adjustment_days")
        severity, rule = grade_schedule(gap["gap_pct"], gap["delay_days_estimate"],
                                        deps["cascade_risk"], p90,
                                        gap["overrun_days_estimate"])
        findings.append(Finding(
            source="schedule", severity=severity, rule=rule, task_id=task["task_id"],
            summary=(f"{task['task_name']} ({task['task_id']}) at {progress:.0f}% vs "
                     f"{gap['expected_progress_pct']:.0f}% expected; projected "
                     f"{gap['delay_days_estimate']} days late. {deps['cascade_summary']}"),
            evidence={
                "progress_pct": progress,
                "expected_progress_pct": gap["expected_progress_pct"],
                "gap_pct": gap["gap_pct"],
                "delay_days_estimate": gap["delay_days_estimate"],
                "overrun_days_estimate": gap["overrun_days_estimate"],
                "is_critical_path": deps["is_critical_path"],
                "total_float_days": deps["total_float_days"],
                "cascade_risk": deps["cascade_risk"],
                "historical_p90_overrun_days": p90,
                "historical_p90_unadjusted_days": bench.get("p90_delay_days"),
                "weather_adjustment_days": weather_adj,
                "task_type": task["task_type"],
            },
        ))
    return findings


def _defect_findings(project_id: str) -> list[Finding]:
    findings = []
    for d in data_layer.defects_for_project(project_id):
        if d["status"] == "resolved":
            continue
        cost = float(d["cost_to_fix_aud"] or 0)
        sev = (d["severity"] or "").lower()
        if sev == "critical" or cost > DEFECT_COST_CRITICAL_AUD:
            level, rule = "CRITICAL", "open defect: critical severity or cost > $500K"
        elif sev == "high":
            level, rule = "HIGH", "open high-severity defect"
        elif sev == "medium":
            level, rule = "MEDIUM", "open defect requiring rework"
        else:
            continue  # low-severity open defects are noted by the tools, not graded
        findings.append(Finding(
            source="defect", severity=level, rule=rule, task_id=d["task_id"],
            summary=f"{d['defect_id']} ({d['defect_type']}, {sev}): {d['description']} — ${cost:,.0f} to fix",
            evidence={"defect_id": d["defect_id"], "severity": sev, "cost_to_fix_aud": cost,
                      "reported_date": d["reported_date"]},
        ))
    return findings


def _compliance_findings(project_id: str) -> list[Finding]:
    findings = []
    for c in data_layer.compliance_for_project(project_id):
        if c["status"] != "non_compliant":
            continue
        if c["category"] in KEY_APPROVAL_CATEGORIES:
            level, rule = "HIGH", "non-compliance on a key approval (structural / planning)"
        else:
            level, rule = "MEDIUM", "regulatory non-compliance"
        findings.append(Finding(
            source="compliance", severity=level, rule=rule,
            summary=f"{c['regulation_code']} {c['regulation_name']} non-compliant: {c['notes'] or 'no notes'} (due {c['due_date']})",
            evidence={"regulation_code": c["regulation_code"], "category": c["category"],
                      "due_date": c["due_date"], "responsible_party": c["responsible_party"]},
        ))
    return findings


def _forecast_findings(project_id: str) -> list[Finding]:
    f = forecast.forecast_project(project_id)
    if "error" in f:
        return []
    p = f["prob_late_beyond_tolerance"]
    if p >= FORECAST_HIGH_P:
        level, rule = "HIGH", f"forecast: P(late) >= {FORECAST_HIGH_P:.0%}"
    elif p >= FORECAST_MEDIUM_P:
        level, rule = "MEDIUM", f"forecast: P(late) >= {FORECAST_MEDIUM_P:.0%}"
    else:
        return []
    drivers = sorted((t for t in f["tasks"] if t["status"] != "done"),
                     key=lambda t: (-t["criticality_index"], t["task_id"]))[:FORECAST_DRIVERS]
    pf = f["project_finish"]
    names = "; ".join(f"{t['task_name']} ({t['task_id']}, {t['criticality_index']:.0%} of runs, "
                      f"{t['status'].replace('_', ' ')})" for t in drivers)
    return [Finding(
        source="forecast", severity=level, rule=rule,
        task_id=drivers[0]["task_id"] if drivers else None,
        summary=(f"Monte Carlo forecast: {p:.0%} chance of finishing more than "
                 f"{f['late_tolerance_days']} days after the planned {f['planned_finish']} "
                 f"(P50 {pf['p50']}, P90 {pf['p90']}). Most often driving the end date: {names}."),
        evidence={
            "prob_late_beyond_tolerance": p,
            "late_tolerance_days": f["late_tolerance_days"],
            "prob_finish_by_planned": f["prob_finish_by_planned"],
            "planned_finish": f["planned_finish"],
            "finish_p50": pf["p50"], "finish_p90": pf["p90"],
            "drivers": [{k: t[k] for k in ("task_id", "task_name", "task_type", "status",
                                           "criticality_index", "finish_p50", "finish_p90")}
                        for t in drivers],
        },
    )]


def assess_project(project_id: str, alert_threshold: str = ALERT_THRESHOLD) -> dict[str, Any]:
    """Grade a project. Returns {"error": ...} if the project does not exist."""
    project = data_layer.get_project(project_id)
    if project is None:
        return {"error": f"Project {project_id} not found"}

    findings = (_schedule_findings(project_id, project.get("city"))
                + _defect_findings(project_id)
                + _compliance_findings(project_id)
                + _forecast_findings(project_id))
    findings.sort(key=lambda f: -SEVERITIES.index(f.severity))
    severity = _max_severity([f.severity for f in findings])
    sched = schedule.get_schedule_data(project_id)
    return {
        "project_id": project_id,
        "project_name": project.get("project_name"),
        "as_of": sched.get("as_of"),
        "severity": severity,
        "should_alert": SEVERITIES.index(severity) >= SEVERITIES.index(alert_threshold),
        "critical_path": sched.get("critical_path"),
        "planned_finish": sched.get("planned_finish"),
        "forecast_finish": sched.get("forecast_finish"),
        "project_slip_days": sched.get("project_slip_days"),
        "findings": [asdict(f) for f in findings],
    }
