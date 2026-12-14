"""Monte Carlo schedule forecast: when will tasks and the project finish, and
what is likely to be in progress on a given day.

The deterministic forecast (core_tools.cpm) gives one finish date per task from
its current velocity. This module runs the same finish-to-start network many
times with uncertain durations and reports probabilities instead:

    project finish P10/P50/P80/P90, P(finish by the planned date),
    per task finish P50/P90 and criticality index (share of runs in which the
    task drives the project end), and for an optional date the chance each
    task is in progress or done on that day.

One run
  * finished tasks keep their actual dates;
  * every other task draws r from the empirical distribution of actual /
    planned duration for its task type (DSLIB, core_tools.dslib; pooled "all"
    if the type has too little data), by inverse-CDF interpolation between the
    stored quantiles;
  * in-progress tasks simulate only the remaining work from the status date:
        pace "history": remaining = (1 - progress) * planned * r
        pace "current": remaining = (1 - progress) * planned * r * observed pace
    where observed pace = elapsed / (progress * planned), the task's slowness
    so far (capped at MAX_PACE). r has median 1, so "current" is today's
    velocity with historical noise; "history" assumes the rest goes like
    typical tasks of that type. The backtest in core_tools.dslib picks the
    default;
  * not-started tasks start at max(status date, planned start, the earliest
    start their predecessor relations allow) and take planned * r. Relations
    are finish-to-start by default; (pred, succ, type, lag_days) edges also
    support SS, FF and SF with lags (used for the DSLIB backtest);
  * for the project's city, each simulated window adds the expected
    rain-day difference vs the benchmark climate (core_tools.climate).

Results are deterministic for a given seed, so the same data gives the same
forecast (the project rule: code decides, the LLM explains).
"""
from __future__ import annotations

import bisect
import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from graphlib import TopologicalSorter
from typing import Any, Callable

from core_tools import clock, climate, cpm, data_layer

DEFAULT_RUNS = 2000
DEFAULT_SEED = 42
# Chosen by the DSLIB backtest (evals/forecast_backtest.json): "history" scored
# a slightly better Brier score for P(on time) (0.225 vs 0.229) and mean P50
# error (12.2% vs 13.8% of planned duration); P80/P90 coverage was similar.
DEFAULT_PACE = "history"
MAX_PACE = 5.0             # an in-progress task is assumed at most 5x slower than plan
PERCENTILES = (10, 50, 80, 90)
POOLED = "all"


@dataclass
class SimTask:
    task_id: str
    task_type: str
    planned_start: date
    planned_days: int                 # calendar days
    actual_start: date | None = None
    actual_end: date | None = None
    progress: float = 0.0             # 0..100
    name: str = ""

    @property
    def finished(self) -> bool:
        return self.actual_end is not None or self.progress >= 100

    @property
    def in_progress(self) -> bool:
        return not self.finished and self.actual_start is not None


@dataclass
class RatioSampler:
    """Inverse-CDF sampling from stored quantiles of actual/planned duration."""
    quantiles: dict[str, list[tuple[float, float]]]   # type -> [(q in 0..1, ratio)]
    pooled: str = POOLED
    _cache: dict[str, list[tuple[float, float]]] = field(default_factory=dict, repr=False)

    def table(self, task_type: str) -> list[tuple[float, float]]:
        return self.quantiles.get(task_type) or self.quantiles[self.pooled]

    def sample(self, task_type: str, u: float) -> float:
        tab = self.table(task_type)
        qs = [q for q, _ in tab]
        i = bisect.bisect_right(qs, u)
        if i <= 0:
            return tab[0][1]
        if i >= len(tab):
            return tab[-1][1]
        (q0, r0), (q1, r1) = tab[i - 1], tab[i]
        return r0 + (r1 - r0) * (u - q0) / (q1 - q0) if q1 > q0 else r1

    @classmethod
    def from_rows(cls, rows: list[dict[str, Any]]) -> "RatioSampler":
        out: dict[str, list[tuple[float, float]]] = {}
        for r in rows:
            out.setdefault(r["task_type"], []).append((r["quantile"] / 100, float(r["ratio"])))
        for v in out.values():
            v.sort()
        if POOLED not in out:
            raise ValueError("ratio quantiles need a pooled 'all' row")
        return cls(out)


def _percentile(sorted_vals: list[int], q: float) -> float:
    pos = (len(sorted_vals) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


WeatherFn = Callable[[str, date, int], float]
Edge = tuple  # (pred, succ) for finish-to-start, or (pred, succ, type, lag_days)


def _relation_floor(rel: str, lag: int, p_start: date, p_finish: date, dur: int) -> date:
    """Earliest start of a successor with duration `dur` under one relation."""
    if rel == "SS":
        return p_start + timedelta(days=lag)
    if rel == "FF":
        return p_finish + timedelta(days=lag - dur)
    if rel == "SF":
        return p_start + timedelta(days=lag - dur)
    return p_finish + timedelta(days=lag)  # FS


def simulate(tasks: list[SimTask], edges: list[Edge], as_of: date,
             sampler: RatioSampler, *, runs: int = DEFAULT_RUNS, seed: int = DEFAULT_SEED,
             pace: str = DEFAULT_PACE, weather: WeatherFn | None = None,
             on_date: date | None = None) -> dict[str, Any]:
    """Run the Monte Carlo forecast. Dates in the result are ISO strings;
    `finish_days` (offsets from as_of, sorted) is included for callers that
    score calibration."""
    if pace not in ("history", "current"):
        raise ValueError("pace must be 'history' or 'current'")
    by_id = {t.task_id: t for t in tasks}
    preds: dict[str, list[str]] = {t: [] for t in by_id}
    rels: dict[str, list[tuple[str, str, int]]] = {t: [] for t in by_id}
    for e in edges:
        p, s = e[0], e[1]
        rel, lag = (e[2], int(e[3])) if len(e) > 2 else ("FS", 0)
        if p in by_id and s in by_id and p != s:
            preds[s].append(p)
            rels[s].append((p, rel, lag))
    order = list(TopologicalSorter(preds).static_order())
    rng = random.Random(seed)

    finishes: dict[str, list[int]] = {t: [] for t in by_id}
    critical_hits: dict[str, int] = {t: 0 for t in by_id}
    in_prog_hits: dict[str, int] = {t: 0 for t in by_id}
    done_hits: dict[str, int] = {t: 0 for t in by_id}
    project_offsets: list[int] = []

    def weather_days(t: SimTask, start: date, days: float) -> float:
        return weather(t.task_type, start, max(1, round(days))) if weather else 0.0

    for _ in range(runs):
        start: dict[str, date] = {}
        finish: dict[str, date] = {}
        driver: dict[str, str | None] = {}
        for tid in order:
            t = by_id[tid]
            if t.finished:
                s = t.actual_start or t.planned_start
                f = t.actual_end or (s + timedelta(days=t.planned_days))
                drv = None
            elif t.in_progress:
                r = sampler.sample(t.task_type, rng.random())
                frac = max(0.0, 1 - t.progress / 100)
                remaining = frac * t.planned_days * r
                if pace == "current" and t.progress > 0 and t.planned_days > 0:
                    elapsed = (as_of - t.actual_start).days
                    observed = elapsed / (t.progress / 100 * t.planned_days)
                    remaining *= min(MAX_PACE, max(observed, 0.0))
                remaining += weather_days(t, as_of, remaining)
                s = t.actual_start
                f = as_of + timedelta(days=max(0, round(remaining)))
                drv = None
            else:
                r = sampler.sample(t.task_type, rng.random())
                own_floor = max(as_of, t.planned_start)
                dur = t.planned_days * r
                days = max(0, round(dur))
                rel_floor, drv = date.min, None
                for p, rel, lag in rels[tid]:
                    fl = _relation_floor(rel, lag, start[p], finish[p], days)
                    if fl > rel_floor:
                        rel_floor, drv = fl, p
                if rel_floor < own_floor:
                    drv = None
                s = max(own_floor, rel_floor)
                f = s + timedelta(days=max(0, round(dur + weather_days(t, s, dur))))
            start[tid], finish[tid], driver[tid] = s, f, drv

        end_task = max(order, key=lambda x: (finish[x], x))
        cur: str | None = end_task
        while cur is not None:
            critical_hits[cur] += 1
            cur = driver[cur]
        project_offsets.append((finish[end_task] - as_of).days)
        for tid in order:
            finishes[tid].append((finish[tid] - as_of).days)
            if on_date is not None:
                if finish[tid] <= on_date:
                    done_hits[tid] += 1
                elif start[tid] <= on_date:
                    in_prog_hits[tid] += 1

    def iso(offset: float) -> str:
        return str(as_of + timedelta(days=round(offset)))

    project_offsets.sort()
    result: dict[str, Any] = {
        "as_of": str(as_of),
        "runs": runs,
        "seed": seed,
        "pace": pace,
        "project_finish": {f"p{q}": iso(_percentile(project_offsets, q / 100)) for q in PERCENTILES},
        "finish_days": project_offsets,
        "tasks": [],
    }
    for tid in order:
        t, vals = by_id[tid], sorted(finishes[tid])
        row = {
            "task_id": tid,
            "task_name": t.name,
            "task_type": t.task_type,
            "status": "done" if t.finished else "in_progress" if t.in_progress else "not_started",
            "finish_p50": iso(_percentile(vals, 0.5)),
            "finish_p90": iso(_percentile(vals, 0.9)),
            "criticality_index": round(critical_hits[tid] / runs, 3),
        }
        if on_date is not None:
            row["p_in_progress_on_date"] = round(in_prog_hits[tid] / runs, 3)
            row["p_done_by_date"] = round(done_hits[tid] / runs, 3)
        result["tasks"].append(row)
    result["tasks"].sort(key=lambda r: (r["finish_p50"], r["task_id"]))
    return result


LATE_TOLERANCE = 0.10   # a finish within 10% of the planned duration still counts as on time


def late_tolerance_days(project_start: date, planned_finish: date) -> int:
    """Days past the planned finish that still count as on time (at least 1)."""
    return max(1, round(LATE_TOLERANCE * (planned_finish - project_start).days))


# ── project wrapper (database) ───────────────────────────────────────────────

def _d(v: str | None) -> date | None:
    return date.fromisoformat(v) if v else None


def forecast_project(project_id: str, on_date: str | None = None, runs: int = DEFAULT_RUNS,
                     seed: int = DEFAULT_SEED, pace: str = DEFAULT_PACE) -> dict[str, Any]:
    """Monte Carlo forecast of a project's finish date and task progress.

    Args:
        project_id: Project ID e.g. 'PRJ-001'
        on_date: optional ISO date; adds each task's chance of being in progress
            or done on that day
        runs: number of simulated schedules (100-10000)
        seed: random seed; the same seed and data give the same answer
        pace: 'history' (default: remaining work goes like typical tasks of its
            type) or 'current' (remaining work keeps today's velocity, with
            historical noise)
    """
    project = data_layer.get_project(project_id)
    rows = data_layer.tasks_for_project(project_id)
    if project is None or not rows:
        return {"error": f"Project {project_id} not found or has no tasks"}
    runs = max(100, min(int(runs), 10_000))

    tasks = [SimTask(
        task_id=r["task_id"], task_type=r["task_type"], name=r["task_name"],
        planned_start=_d(r["planned_start"]),
        planned_days=(_d(r["planned_end"]) - _d(r["planned_start"])).days,
        actual_start=_d(r["actual_start"]), actual_end=_d(r["actual_end"]),
        progress=float(r["actual_progress_pct"] or 0),
    ) for r in rows]
    edges = data_layer.edges_for_project(project_id)

    quantile_rows = []
    for t in {t.task_type for t in tasks} | {POOLED}:
        quantile_rows += data_layer.ratio_quantiles(t)
    sampler = RatioSampler.from_rows(quantile_rows)

    city = project["city"]
    tables = climate.monthly_tables(city)
    weather = (lambda tt, s, n: climate.adjustment(tt, tables[0], tables[1], s, n)) if tables else None

    as_of = clock.today()
    target = _d(on_date)
    sim = simulate(tasks, edges, as_of, sampler, runs=runs, seed=seed, pace=pace,
                   weather=weather, on_date=target)

    sched = cpm.project_schedule(project_id)
    planned_finish = _d(sched["planned_finish"])
    offsets = sim.pop("finish_days")
    on_time = sum(1 for o in offsets if as_of + timedelta(days=o) <= planned_finish) / len(offsets)
    project_start = min(t.planned_start for t in tasks)
    tol = late_tolerance_days(project_start, planned_finish)
    late = sum(1 for o in offsets if (as_of + timedelta(days=o) - planned_finish).days > tol) / len(offsets)

    out = {
        "project_id": project_id,
        "city": city,
        **sim,
        "planned_finish": str(planned_finish),
        "deterministic_forecast_finish": sched["forecast_finish"],
        "prob_finish_by_planned": round(on_time, 3),
        "prob_late_beyond_tolerance": round(late, 3),
        "late_tolerance_days": tol,
        "weather_adjusted": weather is not None,
        "method": ("Monte Carlo over the dependency network; durations drawn from the "
                   "actual/planned duration distribution of real Belgian projects (DSLIB), "
                   "adjusted for the city's seasonal rain days."),
    }
    if target is not None:
        active = sorted((t for t in out["tasks"] if t["p_in_progress_on_date"] > 0),
                        key=lambda t: -t["p_in_progress_on_date"])
        out["on_date"] = {
            "date": on_date,
            "most_likely_in_progress": [
                {"task_id": t["task_id"], "task_name": t["task_name"],
                 "probability": t["p_in_progress_on_date"]} for t in active[:5]],
        }
    return out
