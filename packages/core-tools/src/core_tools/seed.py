"""Load the bundled sample dataset (data/*.csv + task_dependencies.json) into the database."""
from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import Connection, func, select

from core_tools import schema

DATA_DIR = Path(__file__).parents[4] / "data"


def _d(v: str) -> date | None:
    return date.fromisoformat(v) if v else None


def _opt(v: str) -> str | None:
    return v or None


def _bool(v: str) -> bool:
    return v.strip().lower() == "true"


_HISTORY = {
    "avg_delay_days": int, "delay_frequency_pct": float, "sample_size": int,
    "p90_delay_days": int,
}

# table -> (csv file, column converters; unlisted columns are kept as str)
_SOURCES: list[tuple[Any, str, dict[str, Callable[[str], Any]]]] = [
    (schema.projects, "projects.csv", {
        "latitude": float, "longitude": float, "start_date": _d, "planned_end_date": _d,
        "budget_aud": float,
    }),
    (schema.tasks, "tasks.csv", {
        "planned_start": _d, "planned_end": _d, "actual_start": _d, "actual_end": _d,
        "actual_progress_pct": lambda v: float(v) if v else 0.0,
        "is_critical_path": _bool, "notes": _opt,
    }),
    (schema.defects, "defects.csv", {
        "task_id": _opt, "reported_date": _d, "resolved_date": _d,
        "cost_to_fix_aud": lambda v: float(v) if v else 0.0,
    }),
    (schema.compliance_records, "compliance.csv", {
        "last_checked": _d, "due_date": _d, "notes": _opt,
    }),
]

# Reference data derived from public sources. Not project data: `init` reloads
# it on every run so a deployed database picks up a rebuilt benchmark.
_REFERENCE: list[tuple[Any, str, dict[str, Callable[[str], Any]]]] = [
    # Benchmark v2, built by `import-dslib` from real project tracking data
    # (core_tools.dslib). v1, the illustrative per-city sample, is kept in
    # data/archive/ and is not loaded.
    (schema.historical_delays, "historical_delays.csv", _HISTORY),
    (schema.duration_ratio_quantiles, "duration_ratio_quantiles.csv", {
        "quantile": int, "ratio": float, "sample_size": int, "projects": int,
    }),
    # Built by `import-climate` (core_tools.climate).
    (schema.climate_rain_days, "climate_rain_days.csv", {
        "month": int, "rain_day_prob": float, "mean_rain_days": float,
    }),
]


REGULATION_TABLES = frozenset({"regulation_documents", "regulation_clauses", "clause_embeddings"})


def _rows(path: Path, converters: dict[str, Callable[[str], Any]]) -> list[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [
            {k: converters.get(k, str)(v) for k, v in row.items()}
            for row in csv.DictReader(fh)
        ]


def _dependency_rows(path: Path) -> list[dict[str, str]]:
    graph = json.loads(path.read_text())
    edges = set()
    for task_id, node in graph.items():
        for pred in node["predecessors"]:
            edges.add((pred, task_id))
        for succ in node["successors"]:
            edges.add((task_id, succ))
    return [{"predecessor_id": p, "successor_id": s} for p, s in sorted(edges)]


def is_empty(conn: Connection) -> bool:
    return conn.execute(select(func.count()).select_from(schema.projects)).scalar_one() == 0


def seed_reference(conn: Connection, data_dir: Path = DATA_DIR) -> dict[str, int]:
    """Replace the reference tables (benchmarks, climate). Caller's transaction."""
    counts: dict[str, int] = {}
    for table, _, _ in _REFERENCE:
        conn.execute(table.delete())
    for table, filename, converters in _REFERENCE:
        rows = _rows(data_dir / filename, converters)
        conn.execute(table.insert(), rows)
        counts[table.name] = counts.get(table.name, 0) + len(rows)
    return counts


def seed(conn: Connection, data_dir: Path = DATA_DIR) -> dict[str, int]:
    """Replace all rows with the sample dataset. Runs inside the caller's transaction.

    The regulation corpus is left alone: it is loaded (and embedded, which is slow)
    separately by `import-regulations`, not part of the sample dataset.
    """
    for table in reversed(schema.metadata.sorted_tables):
        if table.name not in REGULATION_TABLES:
            conn.execute(table.delete())
    counts = seed_reference(conn, data_dir)
    for table, filename, converters in _SOURCES:
        rows = _rows(data_dir / filename, converters)
        conn.execute(table.insert(), rows)
        counts[table.name] = counts.get(table.name, 0) + len(rows)
    deps = _dependency_rows(data_dir / "task_dependencies.json")
    conn.execute(schema.task_dependencies.insert(), deps)
    counts["task_dependencies"] = len(deps)
    return counts
