"""Backtest the schedule alert rules (core_tools.risk) on real DSLIB projects.

The hybrid agent's alert decision is made by the rules, not the model, so this
is the backtest of what the hybrid pipeline would have told a project manager.
It replays the same 189 snapshots as core_tools.dslib_backtest (25/50/75% of
the planned duration of 64 projects tracked to completion) and asks: when the
rules raised an alert, was the work really late?

For every in-progress activity at a snapshot the rules get the same inputs as
in production:
  - progress gap, projected delay and own overrun: core_tools.schedule.progress_metrics
  - historical P90 overrun for the task type: DSLIB, leave-one-project-out
  - cascade risk: does the task's projected slip move the project end date?
    Computed by forecasting the project twice with the task's velocity finish
    and with it finishing on plan (deterministic, today's velocity elsewhere);
    the difference in project finish is the slip beyond total float.
and are graded by core_tools.risk.grade_schedule, unchanged. DSLIB has no
defect or compliance records, so only the schedule rules are tested.

Outcomes come from the last tracking period, never from the snapshot:
  - task late:    finished more than LATE_TOLERANCE of its planned duration
                  after its planned finish
  - project late: finished more than LATE_TOLERANCE of its planned duration
                  after the planned finish

Baselines on the same snapshots: always alert; any task with a progress gap of
10% or more (the rules without cascade or history); today's velocity projected
forward (yes/no); and the Monte Carlo forecast's P(late) >= 50%.

    uv run --with openpyxl python -m core_tools.rule_backtest "path/to/DSLIB 3.4"
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from core_tools import dslib, dslib_backtest, forecast, risk
from core_tools.schedule import progress_metrics

LATE_TOLERANCE = forecast.LATE_TOLERANCE   # share of the planned duration that still counts as on time
NAIVE_GAP_PCT = 10          # the rubric's lowest gap band, without cascade or history
MC_RUNS = 300
THRESHOLDS = [round(0.05 * i, 2) for i in range(1, 20)]   # candidate P(late) cut-offs
MEDIUM_P = risk.FORECAST_MEDIUM_P   # fixed, not fitted: late in most simulated schedules
FOLDS = 5
HIGH_PRECISION = 0.85       # P(late) cut-off for HIGH: the lowest one at least this precise
MIN_HIGH_ALERTS = 5
ALERT = risk.SEVERITIES.index(risk.ALERT_THRESHOLD)


def is_late(actual_end: date, planned_end: date, planned_days: int) -> bool:
    return (actual_end - planned_end).days > max(1, LATE_TOLERANCE * planned_days)


def p90_by_type(activities: list[dslib.Activity], exclude: str) -> dict[str, int]:
    rows = dslib.aggregate([a for a in activities if a.project_code != exclude])
    return {r["task_type"]: int(r["p90_delay_days"]) for r in rows}


def _project_end(tasks: list[forecast.SimTask], edges: list, as_of: date) -> tuple[int, dict[str, str]]:
    res = forecast.simulate(tasks, edges, as_of, dslib_backtest._DETERMINISTIC, runs=1, pace="current")
    return res["finish_days"][0], {r["task_id"]: r["finish_p50"] for r in res["tasks"]}


def cascade_risk(sn: dslib_backtest.Snapshot, task: forecast.SimTask, projected_end: date,
                 planned_end: date, successors: list[str]) -> str:
    """Same categories as core_tools.dependencies, from two deterministic forecasts."""
    if (projected_end - planned_end).days <= 0:
        return "ABSORBED"

    def with_finish(end: date) -> list[forecast.SimTask]:
        return [replace(t, actual_end=end, progress=100.0) if t.task_id == task.task_id else t
                for t in sn.tasks]

    late_end, late_tasks = _project_end(with_finish(projected_end), sn.edges, sn.status_date)
    plan_end, plan_tasks = _project_end(with_finish(planned_end), sn.edges, sn.status_date)
    if late_end > plan_end:
        return "HIGH"
    if not successors:
        return "NONE"
    if any(late_tasks[s] != plan_tasks[s] for s in successors):
        return "LOW"
    return "ABSORBED"


def grade_snapshot(sn: dslib_backtest.Snapshot, p90s: dict[str, int]) -> list[dict[str, Any]]:
    """One graded row per in-progress activity, with what really happened."""
    succ: dict[str, list[str]] = {}
    for p, s, *_ in sn.edges:
        succ.setdefault(p, []).append(s)
    rows = []
    for t in sn.tasks:
        if not t.in_progress or t.task_id not in sn.actual_ends:
            continue
        if sn.actual_ends[t.task_id] <= sn.status_date:
            continue  # stale tracking sheet: the final record has it finished already
        planned_end = t.planned_start + timedelta(days=t.planned_days)
        m = progress_metrics(t.planned_start, planned_end, t.actual_start, t.progress, sn.status_date)
        projected = m["projected_end"] or (sn.status_date + timedelta(days=t.planned_days))
        cascade = cascade_risk(sn, t, projected, planned_end, succ.get(t.task_id, []))
        p90 = p90s.get(t.task_type, p90s.get(dslib.ALL_TYPES))
        severity, rule = risk.grade_schedule(m["gap_pct"], m["delay_days"], cascade, p90, m["overrun_days"])
        rows.append({
            "task_id": t.task_id, "task_type": t.task_type, "severity": severity, "rule": rule,
            "gap_pct": round(m["gap_pct"], 1), "cascade": cascade,
            "overdue": sn.status_date >= planned_end,
            "velocity_late": is_late(projected, planned_end, t.planned_days),
            "late": is_late(sn.actual_ends[t.task_id], planned_end, t.planned_days),
        })
    return rows


def _confusion(pred: list[bool], truth: list[bool]) -> dict[str, Any]:
    tp = sum(p and t for p, t in zip(pred, truth))
    fp = sum(p and not t for p, t in zip(pred, truth))
    fn = sum(t and not p for p, t in zip(pred, truth))
    tn = len(pred) - tp - fp - fn
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (2 * precision * recall / (precision + recall)
          if precision and recall else None)
    r = lambda x: round(x, 3) if x is not None else None  # noqa: E731
    return {"alert_rate": r((tp + fp) / len(pred)), "precision": r(precision), "recall": r(recall),
            "f1": r(f1), "accuracy": r((tp + tn) / len(pred)), "tp": tp, "fp": fp, "fn": fn, "tn": tn}


def run(snaps: list[dslib_backtest.Snapshot], activities: list[dslib.Activity],
        mc_runs: int = MC_RUNS) -> dict[str, Any]:
    p90_cache: dict[str, dict[str, int]] = {}
    samplers: dict[str, forecast.RatioSampler] = {}
    task_rows: list[dict[str, Any]] = []
    proj: dict[str, list[bool]] = {k: [] for k in ("truth", "rules", "naive_gap", "velocity",
                                                   "monte_carlo", "always")}
    records: list[dict[str, Any]] = []
    for sn in snaps:
        if sn.project not in p90_cache:
            p90_cache[sn.project] = p90_by_type(activities, sn.project)
            samplers[sn.project] = dslib_backtest._sampler(activities, sn.project)
        rows = grade_snapshot(sn, p90_cache[sn.project])
        task_rows.extend(rows)

        tol = forecast.late_tolerance_days(sn.project_start, sn.planned_finish)
        planned_off = (sn.planned_finish - sn.status_date).days
        det, _ = _project_end(sn.tasks, sn.edges, sn.status_date)
        mc = forecast.simulate(sn.tasks, sn.edges, sn.status_date, samplers[sn.project],
                               runs=mc_runs, pace="history")["finish_days"]
        p_late = sum(v - planned_off > tol for v in mc) / len(mc)
        truth = (sn.actual_finish - sn.planned_finish).days > tol
        rules_alert = any(risk.SEVERITIES.index(r["severity"]) >= ALERT for r in rows)
        proj["truth"].append(truth)
        proj["rules"].append(rules_alert)
        proj["naive_gap"].append(any(r["gap_pct"] >= NAIVE_GAP_PCT for r in rows))
        proj["velocity"].append(det - planned_off > tol)
        proj["monte_carlo"].append(p_late >= 0.5)
        proj["always"].append(True)
        records.append({"project": sn.project, "truth": truth, "rules": rules_alert,
                        "p_late": round(p_late, 4)})

    project_truth = proj.pop("truth")

    def task_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
        truth = [r["late"] for r in rows]
        by_severity = {}
        for sev in risk.SEVERITIES:
            sel = [r["late"] for r in rows if r["severity"] == sev]
            by_severity[sev] = {"tasks": len(sel),
                                "late_rate": round(sum(sel) / len(sel), 3) if sel else None}
        return {
            "graded": len(rows),
            "late_share": round(sum(truth) / len(truth), 3) if truth else None,
            "late_rate_by_severity": by_severity,
            "rules_medium_plus": _confusion(
                [risk.SEVERITIES.index(r["severity"]) >= ALERT for r in rows], truth),
            "naive_gap": _confusion([r["gap_pct"] >= NAIVE_GAP_PCT for r in rows], truth),
            "velocity": _confusion([r["velocity_late"] for r in rows], truth),
            "always": _confusion([True] * len(rows), truth),
        }

    paths: dict[str, list[bool]] = {}
    for r in task_rows:
        paths.setdefault(f"{r['severity']} / cascade {r['cascade']}", []).append(r["late"])
    return {
        "snapshots": len(snaps),
        "projects": len({s.project for s in snaps}),
        "late_tolerance": LATE_TOLERANCE,
        "tasks_not_yet_due": task_summary([r for r in task_rows if not r["overdue"]]),
        "tasks_already_overdue": task_summary([r for r in task_rows if r["overdue"]]),
        "late_rate_by_rule_path": {k: {"tasks": len(v), "late_rate": round(sum(v) / len(v), 3)}
                                   for k, v in sorted(paths.items(), key=lambda kv: -len(kv[1]))},
        "projects_at_snapshot": {
            "late_share": round(sum(project_truth) / len(project_truth), 3),
            **{name: _confusion(pred, project_truth) for name, pred in proj.items()},
        },
        "forecast_rule": cross_validate(records),
    }


def _f1(pred: list[bool], truth: list[bool]) -> float:
    return _confusion(pred, truth)["f1"] or 0.0


def f1_threshold(records: list[dict[str, Any]]) -> float:
    """The cut-off that maximises F1 of (schedule rules OR P(late) >= cut-off).

    Reported for comparison only: on this data F1 rewards alerting on about half
    of all snapshots, which is barely more precise than always alerting.
    """
    truth = [r["truth"] for r in records]
    return max(THRESHOLDS, key=lambda t: (_f1([r["rules"] or r["p_late"] >= t for r in records],
                                               truth), t))


def choose_thresholds(records: list[dict[str, Any]]) -> tuple[float, float | None]:
    """(MEDIUM, HIGH) P(late) cut-offs, fitted on `records` only.

    MEDIUM is fixed at MEDIUM_P. HIGH is the lowest cut-off above it whose own
    alerts are at least HIGH_PRECISION precise (None if no cut-off is).
    """
    truth = [r["truth"] for r in records]
    medium = MEDIUM_P
    high = None
    for t in THRESHOLDS:
        if t <= medium:
            continue
        c = _confusion([r["p_late"] >= t for r in records], truth)
        if c["tp"] + c["fp"] >= MIN_HIGH_ALERTS and (c["precision"] or 0) >= HIGH_PRECISION:
            high = t
            break
    return medium, high


def cross_validate(records: list[dict[str, Any]], folds: int = FOLDS, seed: int = 0) -> dict[str, Any]:
    """Grouped k-fold: thresholds are chosen without the projects they are scored on."""
    projects = sorted({r["project"] for r in records})
    random.Random(seed).shuffle(projects)
    fold_of = {p: i % folds for i, p in enumerate(projects)}
    held: list[tuple[dict[str, Any], float, float | None]] = []
    held_f1: list[tuple[dict[str, Any], float]] = []
    per_fold = []
    for k in range(folds):
        train = [r for r in records if fold_of[r["project"]] != k]
        test = [r for r in records if fold_of[r["project"]] == k]
        medium, high = choose_thresholds(train)
        f1_t = f1_threshold(train)
        per_fold.append({"fold": k, "high": high, "f1_tuned_medium": f1_t, "test_snapshots": len(test)})
        held += [(r, medium, high) for r in test]
        held_f1 += [(r, f1_t) for r in test]
    truth = [r["truth"] for r, _, _ in held]
    high_rows = [(r, h) for r, _, h in held if h is not None]
    final_medium, final_high = choose_thresholds(records)
    return {
        "folds": per_fold,
        "held_out": {
            "rules_plus_forecast": _confusion([r["rules"] or r["p_late"] >= m for r, m, _ in held], truth),
            "forecast_only": _confusion([r["p_late"] >= m for r, m, _ in held], truth),
            "forecast_high": _confusion([r["p_late"] >= h for r, h in high_rows],
                                        [r["truth"] for r, _ in high_rows]) if high_rows else None,
            "rules_plus_forecast_f1_tuned": _confusion(
                [r["rules"] or r["p_late"] >= t for r, t in held_f1], [r["truth"] for r, _ in held_f1]),
        },
        "thresholds_all_projects": {"medium": final_medium, "high": final_high},
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="rule-backtest", description=__doc__.split("\n")[0])
    p.add_argument("dslib_dir", type=Path)
    p.add_argument("--mc-runs", type=int, default=MC_RUNS)
    p.add_argument("--out", type=Path, help="write the summary as JSON")
    args = p.parse_args(argv)

    raw, _ = dslib.load_activities(args.dslib_dir)
    activities, _ = dslib.clean(raw)
    snaps, skipped = dslib_backtest.load_snapshots(args.dslib_dir)
    for s in skipped:
        print(f"skip {s}", file=sys.stderr)
    result = run(snaps, activities, args.mc_runs)
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
