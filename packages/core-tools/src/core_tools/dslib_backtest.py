"""Backtest the Monte Carlo forecast (core_tools.forecast) on real DSLIB projects.

For every eligible project (construction, authentic tracking, see
core_tools.dslib) whose last tracking period has every activity finished, the
status at the tracking periods nearest to 25%, 50% and 75% of the baseline
duration is replayed: finished activities keep their actual dates, activities
in progress keep their progress, the rest is simulated. The forecast's
P10/P50/P80/P90 for the project finish are then compared with the finish that
really happened.

Calibration: a P90 should be at or after the real finish in ~90% of snapshots
(likewise P10 ~10%, P50 ~50%, P80 ~80%). On-time probability: Brier score of
the forecast P(finish by the planned date) against what happened (lower is
better), compared with always predicting the base rate and with the
deterministic velocity forecast's yes/no. Accuracy: error of the P50 as a share
of the planned project duration, against two deterministic baselines: the
planned finish, and today's velocity with no uncertainty (what the CPM forecast
in core_tools.cpm does).

The duration distribution is rebuilt for each project without that project's
own activities (leave-one-project-out), so a project never informs its own
forecast. No weather adjustment: these are Belgian projects in the
benchmark's own climate.

    uv run --with openpyxl python -m core_tools.dslib_backtest "path/to/DSLIB 3.4"
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from core_tools import dslib, forecast

SNAPSHOT_FRACTIONS = (0.25, 0.5, 0.75)
DEFAULT_RUNS = 500
_REL = re.compile(r"^\s*(\d+)\s*(FS|SS|FF|SF)\s*(.*)$")
_LAG = re.compile(r"([+-]?)\s*(\d+(?:[.,]\d+)?)\s*([a-z]+)", re.I)


def parse_lag_days(text: str) -> int:
    """'+1w', '-1w 1d', '+16h' -> calendar days (working days * 7/5)."""
    text = text.strip()
    if not text:
        return 0
    sign = -1 if text.startswith("-") else 1
    wd = 0.0
    for _, num, unit in _LAG.findall(text):
        wd += dslib.parse_duration_days(f"{num}{unit}") or 0.0
    return sign * round(wd * 7 / 5)


def parse_predecessors(value: Any) -> list[tuple[str, str, int]]:
    """'1FS;25SS+2d' -> [('1', 'FS', 0), ('25', 'SS', 3)]"""
    out = []
    for part in str(value or "").split(";"):
        m = _REL.match(part)
        if m:
            out.append((m.group(1), m.group(2), parse_lag_days(m.group(3))))
    return out


@dataclass
class Snapshot:
    project: str
    status_date: date
    fraction: float               # elapsed share of the baseline duration
    tasks: list[forecast.SimTask]
    edges: list[tuple[str, str, str, int]]
    planned_finish: date
    actual_finish: date
    project_start: date
    actual_ends: dict[str, date] = field(default_factory=dict)   # what really happened


def _exclusive_end(start: date, working_days: float) -> date:
    """Day after the last working day (finish dates are exclusive in forecast)."""
    return dslib.add_working_days(start, working_days) + timedelta(days=1)


def _rows_by_id(ws) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """(header info, {activity id: column dict}) for a tracking-period sheet."""
    rows = list(ws.iter_rows(values_only=True))
    status_date = dslib._as_date(rows[0][2]) if rows and len(rows[0]) > 2 else None
    header = None
    out = {}
    for row in rows:
        if header is None:
            if row and row[0] == "ID" and "Actual Start" in row:
                header = [str(v) if v is not None else "" for v in row]
            continue
        if row and row[0] is not None:
            out[str(row[0])] = {h: (row[i] if i < len(row) else None)
                                for i, h in enumerate(header) if h}
    return {"status_date": status_date}, out


def load_snapshots(dslib_dir: Path) -> tuple[list[Snapshot], list[str]]:
    import openpyxl
    projects = dslib.eligible_projects(dslib_dir / "DSLIB_Analysis_Sheet.xlsx")
    files = {p.name.split(" ", 1)[0]: p for p in (dslib_dir / "Excel").glob("*.xlsx")
             if not p.name.startswith(("~", "."))}
    snaps, skipped = [], []
    for code in sorted(projects):
        if code not in files:
            continue
        wb = openpyxl.load_workbook(files[code], read_only=True, data_only=True)
        tps = sorted(
            ((int(m.group(1)), ws) for ws in wb.worksheets
             if (m := re.fullmatch(r"(?:Project Control - )?TP(\d+)", ws.title.strip()))),
            key=lambda t: t[0])
        if len(tps) < 2:
            skipped.append(f"{code}: fewer than 2 tracking periods")
            wb.close()
            continue
        preds: dict[str, list[tuple[str, str, int]]] = {}
        for row in wb["Baseline Schedule"].iter_rows(min_row=3, values_only=True):
            if row and row[0] is not None:
                preds[str(row[0])] = parse_predecessors(row[3])

        _, final = _rows_by_id(tps[-1][1])
        leaves = {i: r for i, r in final.items() if r.get("Tracking") is not None}
        if not leaves or any(r["Tracking"] != "Finished" for r in leaves.values()):
            skipped.append(f"{code}: not every activity finished in the last tracking period")
            wb.close()
            continue

        base: dict[str, tuple[date, int, str, str]] = {}   # id -> (start, wd, type, name)
        actual_end: dict[str, date] = {}
        for i, r in leaves.items():
            b_start = dslib._as_date(r.get("Baseline Start"))
            wd = dslib.parse_duration_days(r.get("Duration"))
            a_start = dslib._as_date(r.get("Actual Start"))
            a_wd = dslib.parse_duration_days(r.get("Actual Duration"))
            if b_start is None or wd is None:
                continue
            name = str(r.get("Name") or "")
            base[i] = (b_start, wd, dslib.classify(name) or forecast.POOLED, name)
            if a_start is not None and a_wd is not None:
                actual_end[i] = _exclusive_end(a_start, max(a_wd, 0)) if a_wd > 0 else a_start
        if len(actual_end) < len(base) or not base:
            skipped.append(f"{code}: incomplete actual dates")
            wb.close()
            continue

        project_start = min(b for b, _, _, _ in base.values())
        planned_finish = max(_exclusive_end(b, wd) if wd > 0 else b for b, wd, _, _ in base.values())
        actual_finish = max(actual_end.values())
        planned_total = (planned_finish - project_start).days
        edges = [(p, s, rel, lag) for s, ps in preds.items() if s in base
                 for p, rel, lag in ps if p in base]

        tp_info = []
        for _, ws in tps[:-1]:
            info, rows = _rows_by_id(ws)
            if info["status_date"]:
                tp_info.append((info["status_date"], rows))
        used = set()
        for frac in SNAPSHOT_FRACTIONS:
            target = project_start + timedelta(days=round(planned_total * frac))
            cands = [(abs((d - target).days), d, rows) for d, rows in tp_info
                     if d < actual_finish and d not in used]
            if not cands:
                continue
            _, status_date, rows = min(cands, key=lambda c: c[0])
            used.add(status_date)
            tasks = []
            for i, (b_start, wd, ttype, name) in base.items():
                r = rows.get(i, {})
                planned_days = (_exclusive_end(b_start, wd) - b_start).days if wd > 0 else 0
                status = r.get("Tracking")
                a_start = dslib._as_date(r.get("Actual Start"))
                pct = float(r.get("Percentage Completed") or 0) * 100
                t = forecast.SimTask(task_id=i, task_type=ttype, name=name,
                                     planned_start=b_start, planned_days=planned_days)
                if status == "Finished":
                    t.actual_start = a_start or b_start
                    t.actual_end = actual_end[i]
                    t.progress = 100
                elif a_start is not None and status != "Not Started":
                    t.actual_start, t.progress = a_start, min(pct, 99.0)
                tasks.append(t)
            snaps.append(Snapshot(code, status_date, round((status_date - project_start).days
                                                           / max(1, planned_total), 2),
                                  tasks, edges, planned_finish, actual_finish, project_start,
                                  actual_end))
        wb.close()
    return snaps, skipped


def _sampler(activities: list[dslib.Activity], exclude: str) -> forecast.RatioSampler:
    rows = dslib.ratio_quantiles([a for a in activities if a.project_code != exclude])
    return forecast.RatioSampler.from_rows(rows)


_DETERMINISTIC = forecast.RatioSampler({forecast.POOLED: [(0.0, 1.0), (1.0, 1.0)]})


def run(snaps: list[Snapshot], activities: list[dslib.Activity],
        runs: int = DEFAULT_RUNS) -> dict[str, Any]:
    samplers: dict[str, forecast.RatioSampler] = {}
    rec: dict[str, list[dict[str, float]]] = {"history": [], "current": []}
    baselines: dict[str, list[float]] = {"planned": [], "velocity": []}
    for sn in snaps:
        if sn.project not in samplers:
            samplers[sn.project] = _sampler(activities, sn.project)
        total = max(1, (sn.planned_finish - sn.project_start).days)
        truth = (sn.actual_finish - sn.status_date).days
        planned_off = (sn.planned_finish - sn.status_date).days
        on_time = float(sn.actual_finish <= sn.planned_finish)
        for pace in rec:
            res = forecast.simulate(sn.tasks, sn.edges, sn.status_date, samplers[sn.project],
                                    runs=runs, pace=pace)
            vals = res["finish_days"]
            qs = {q: forecast._percentile(vals, q / 100) for q in forecast.PERCENTILES}
            p_on_time = sum(1 for v in vals if v <= planned_off) / len(vals)
            rec[pace].append({**{f"cover_p{q}": float(truth <= v) for q, v in qs.items()},
                              "p50_err_pct": abs(qs[50] - truth) / total * 100,
                              "brier": (p_on_time - on_time) ** 2})
        det = forecast.simulate(sn.tasks, sn.edges, sn.status_date, _DETERMINISTIC,
                                runs=1, pace="current")["finish_days"][0]
        baselines["velocity"].append(abs(det - truth) / total * 100)
        baselines.setdefault("velocity_brier", []).append((float(det <= planned_off) - on_time) ** 2)
        baselines.setdefault("on_time", []).append(on_time)
        baselines["planned"].append(abs((sn.planned_finish - sn.actual_finish).days) / total * 100)

    def summary(rows: list[dict[str, float]]) -> dict[str, float]:
        out = {k: round(statistics.mean(r[k] for r in rows), 3)
               for k in rows[0] if k.startswith("cover")}
        errs = [r["p50_err_pct"] for r in rows]
        out["p50_err_pct_median"] = round(statistics.median(errs), 1)
        out["p50_err_pct_mean"] = round(statistics.mean(errs), 1)
        out["brier_on_time"] = round(statistics.mean(r["brier"] for r in rows), 3)
        return out

    rate = statistics.mean(baselines.pop("on_time"))
    base_rate_brier = statistics.mean((rate - o) ** 2 for o in
                                      (float(s.actual_finish <= s.planned_finish) for s in snaps))
    velocity_brier = statistics.mean(baselines.pop("velocity_brier"))

    return {
        "snapshots": len(snaps),
        "projects": len({s.project for s in snaps}),
        "runs_per_snapshot": runs,
        "pace": {p: summary(r) for p, r in rec.items()},
        "baselines_err_pct_median": {k: round(statistics.median(v), 1) for k, v in baselines.items()},
        "baselines_err_pct_mean": {k: round(statistics.mean(v), 1) for k, v in baselines.items()},
        "late_projects_share": round(1 - rate, 3),
        "brier_on_time_baselines": {"base_rate": round(base_rate_brier, 3),
                                    "velocity_yes_no": round(velocity_brier, 3)},
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="dslib-backtest", description=__doc__.split("\n")[0])
    p.add_argument("dslib_dir", type=Path)
    p.add_argument("--runs", type=int, default=DEFAULT_RUNS)
    p.add_argument("--out", type=Path, help="write the summary as JSON")
    args = p.parse_args(argv)

    raw, _ = dslib.load_activities(args.dslib_dir)
    activities, _ = dslib.clean(raw)
    snaps, skipped = load_snapshots(args.dslib_dir)
    for s in skipped:
        print(f"skip {s}", file=sys.stderr)
    result = run(snaps, activities, args.runs)
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
