"""Load the AI service's reference data (benchmarks, climate) into its database.

Project data (data/projects.csv, tasks.csv, defects.csv, compliance.csv,
task_dependencies.json) is not loaded here: it belongs to the app service,
which seeds it into its own database (web/api/prisma/seed.ts). The same files
serve the AI service as its offline fixture (core_tools.project_source).
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import Connection, func, select

from core_tools import schema

DATA_DIR = Path(__file__).parents[4] / "data"


_HISTORY = {
    "avg_delay_days": int, "delay_frequency_pct": float, "sample_size": int,
    "p90_delay_days": int,
}

# Reference data derived from public sources: `init` reloads it on every run so a
# deployed database picks up a rebuilt benchmark.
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


def read_csv(path: Path, converters: dict[str, Callable[[str], Any]]) -> list[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [
            {k: converters.get(k, str)(v) for k, v in row.items()}
            for row in csv.DictReader(fh)
        ]


def is_empty(conn: Connection) -> bool:
    return conn.execute(select(func.count()).select_from(schema.historical_delays)).scalar_one() == 0


def seed_reference(conn: Connection, data_dir: Path = DATA_DIR) -> dict[str, int]:
    """Replace the reference tables (benchmarks, climate). Caller's transaction."""
    counts: dict[str, int] = {}
    for table, _, _ in _REFERENCE:
        conn.execute(table.delete())
    for table, filename, converters in _REFERENCE:
        rows = read_csv(data_dir / filename, converters)
        conn.execute(table.insert(), rows)
        counts[table.name] = counts.get(table.name, 0) + len(rows)
    return counts


def seed(conn: Connection, data_dir: Path = DATA_DIR) -> dict[str, int]:
    """(Re)load the reference data. The regulation corpus is left alone: it is
    loaded (and embedded, which is slow) separately by `import-regulations`."""
    return seed_reference(conn, data_dir)
