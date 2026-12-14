from datetime import date
from typing import Any

from core_tools import climate, data_layer

SOURCE = ("DSLIB: real construction projects in Belgium with authentic tracking data "
          "(Batselier & Vanhoucke, 2015, doi:10.1016/j.ijproman.2014.09.004)")
MEASURE = ("own duration overrun: actual minus planned duration in calendar days, "
           "excluding slip inherited from late predecessors")
POOLED = "all"


def get_history_delays(task_type: str, city: str = "Sydney", start: str | None = None,
                       duration_days: int | None = None) -> dict[str, Any]:
    """Return the historical duration-overrun benchmark for a task type.

    The benchmark (core_tools.dslib) comes from real Belgian projects and is not
    split by city or season. Region and season enter through the wet-weather
    adjustment (core_tools.climate): pass the task's start date and duration to
    get the P90 shifted by the expected difference in rain days between the
    city and the benchmark's climate over those months.

    Task types with too little data fall back to the pooled benchmark of all
    activities ("pooled": true).

    Args:
        task_type: Construction task type e.g. 'excavation', 'concrete', 'piling'
        city: project city (Sydney, Melbourne, Brisbane, Perth, ...)
        start: optional ISO date the task starts (or started)
        duration_days: optional planned duration in calendar days
    """
    row = data_layer.historical_delay(task_type, city) or data_layer.historical_delay(task_type, None)
    pooled = False
    if row is None:
        row = data_layer.historical_delay(POOLED, None)
        pooled = row is not None

    if row is None:
        return {
            "task_type": task_type,
            "city": city,
            "found": False,
            "message": f"No historical data for task type '{task_type}'",
        }

    p90 = int(row["p90_delay_days"])
    label = "all activities (no specific data for this type)" if pooled else task_type
    result: dict[str, Any] = {
        "task_type": task_type,
        "city": city,
        "found": True,
        "pooled": pooled,
        "measure": MEASURE,
        "avg_delay_days": int(row["avg_delay_days"]),
        "delay_frequency_pct": float(row["delay_frequency_pct"]),
        "p90_delay_days": p90,
        "common_causes": [c for c in row["common_causes"].split(";") if c],
        "sample_size": int(row["sample_size"]),
        "source": SOURCE,
        "interpretation": (
            f"In {row['sample_size']} {label} activities from real Belgian projects, "
            f"{row['delay_frequency_pct']:.0f}% took longer than planned, overrunning by "
            f"{row['avg_delay_days']} days on average (90th percentile overrun: {p90} days)."
        ),
    }

    if start and duration_days is not None:
        adj = climate.rain_adjustment_days(task_type, city, date.fromisoformat(start),
                                           int(duration_days))
        p90_adj = max(0, round(p90 + adj["adjustment_days"]))
        result["weather_adjustment"] = adj
        result["p90_adjusted_days"] = p90_adj
        if adj["applied"]:
            result["interpretation"] += (
                f" Over this task's window {city} expects "
                f"{adj['expected_rain_days_local']} rain days vs "
                f"{adj['expected_rain_days_benchmark']} in the Belgian benchmark climate, "
                f"so the P90 becomes {p90_adj} days."
            )
    return result


def benchmark_for_task(task_id: str) -> dict[str, Any]:
    """The benchmark for one task, with its type, city and window filled in from the data.

    Agents call this instead of get_history_delays so they never have to guess
    the task type, city, start date or duration: the result matches the P90 the
    risk rules use for the same task.
    """
    task = data_layer.get_task(task_id)
    if task is None:
        return {"error": f"Task {task_id} not found"}
    project = data_layer.get_project(task["project_id"]) or {}
    city = project.get("city") or "Sydney"
    start = task["actual_start"] or task["planned_start"]
    duration = (date.fromisoformat(str(task["planned_end"]))
                - date.fromisoformat(str(task["planned_start"]))).days
    result = get_history_delays(task["task_type"], city, start=str(start), duration_days=duration)
    return {"task_id": task_id, "task_name": task["task_name"], **result}
