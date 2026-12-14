"""Monthly rain-day climatology and the wet-weather adjustment to duration benchmarks.

Why
  The duration benchmark (core_tools.dslib) comes from Belgian projects, so it
  already contains Belgian wet-weather losses. A task in Brisbane in February
  loses more days to rain than that; one in Perth in January loses fewer. The
  adjustment adds the *difference* in expected rain days between the project's
  city and the benchmark's climate over the months the task runs, scaled by how
  weather-sensitive the task type is.

Data (built once, committed as data/climate_rain_days.csv)
  Daily precipitation 1995-2024 from the Open-Meteo historical weather API
  (ERA5 reanalysis), the same source and method for every location so the
  differences are like-for-like. A rain day is >= 1 mm, the Bureau of
  Meteorology's convention. Reanalysis counts light rain a little more often
  than gauges do; since the adjustment uses differences between locations,
  most of that bias cancels.

      uv run import-climate            # refetch (network), rewrite the CSV

Assumptions (edit here, they are not data)
  WEATHER_SENSITIVITY: share of a rain day's work lost for each task type.
  Only working days (Mon-Fri) count.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from core_tools import data_layer

BENCHMARK_LOCATION = "Ghent"   # DSLIB projects are mostly in Flanders
RAIN_DAY_MM = 1.0
YEARS = (1995, 2024)
SOURCE = (f"Open-Meteo historical weather API (ERA5), daily precipitation "
          f"{YEARS[0]}-{YEARS[1]}, rain day >= {RAIN_DAY_MM:g} mm")

OUT_FILE = Path(__file__).parents[4] / "data" / "climate_rain_days.csv"

LOCATIONS: dict[str, tuple[str, float, float]] = {
    "Sydney": ("AU", -33.8688, 151.2093),
    "Melbourne": ("AU", -37.8136, 144.9631),
    "Brisbane": ("AU", -27.4698, 153.0251),
    "Perth": ("AU", -31.9505, 115.8605),
    "Adelaide": ("AU", -34.9285, 138.6007),
    "Canberra": ("AU", -35.2809, 149.1300),
    "Hobart": ("AU", -42.8821, 147.3272),
    "Darwin": ("AU", -12.4634, 130.8456),
    BENCHMARK_LOCATION: ("BE", 51.0543, 3.7174),
}

# Assumption: fraction of a rain day's output lost, by task type. Earthworks
# stop; pours and roofing are mostly rescheduled; enclosed work is unaffected.
WEATHER_SENSITIVITY: dict[str, float] = {
    "excavation": 1.0,
    "civil": 0.8,
    "landscaping": 0.8,
    "roofing": 0.8,
    "concrete": 0.7,
    "facade": 0.6,
    "piling": 0.5,
    "structural_steel": 0.5,
    "demolition": 0.4,
    "survey": 0.3,
    # mep, fitout, commissioning, design, tunnelling: 0 (enclosed or indoor)
}


# ── lookup ───────────────────────────────────────────────────────────────────

def rain_day_probability(location: str, month: int) -> float | None:
    row = data_layer.climate_month(location, month)
    return float(row["rain_day_prob"]) if row else None


def _monthly(location: str) -> dict[int, float] | None:
    rows = data_layer.climate_months(location)
    return {int(r["month"]): float(r["rain_day_prob"]) for r in rows} if len(rows) == 12 else None


def working_days_by_month(start: date, days: int) -> dict[int, int]:
    """Mon-Fri days in [start, start + days) per calendar month."""
    out: dict[int, int] = defaultdict(int)
    for i in range(max(0, days)):
        d = start + timedelta(days=i)
        if d.weekday() < 5:
            out[d.month] += 1
    return dict(out)


def adjustment(task_type: str, local: dict[int, float], bench: dict[int, float],
               start: date, duration_days: int,
               by_month: dict[int, int] | None = None) -> float:
    """Pure form of rain_adjustment_days for preloaded monthly tables (days)."""
    sensitivity = WEATHER_SENSITIVITY.get(task_type, 0.0)
    if sensitivity == 0:
        return 0.0
    by_month = by_month if by_month is not None else working_days_by_month(start, duration_days)
    return sum(n * sensitivity * (local[m] - bench[m]) for m, n in by_month.items())


def monthly_tables(city: str | None) -> tuple[dict[int, float], dict[int, float]] | None:
    """(city, benchmark) monthly rain-day probabilities, or None if either is missing."""
    local, bench = _monthly(city) if city else None, _monthly(BENCHMARK_LOCATION)
    return (local, bench) if local and bench else None


def rain_adjustment_days(task_type: str, city: str | None, start: date,
                         duration_days: int) -> dict[str, Any]:
    """Expected extra (or fewer) days lost to rain vs the benchmark's climate.

    sum over working days of sensitivity * (P(rain day | city, month)
                                             - P(rain day | Ghent, month))
    Negative means the city is drier than the benchmark over that window.
    """
    sensitivity = WEATHER_SENSITIVITY.get(task_type, 0.0)
    base = {"task_type": task_type, "city": city, "sensitivity": sensitivity,
            "adjustment_days": 0.0, "applied": False}
    if sensitivity == 0:
        return {**base, "reason": "task type not weather-sensitive"}
    local, bench = _monthly(city) if city else None, _monthly(BENCHMARK_LOCATION)
    if local is None or bench is None:
        return {**base, "reason": f"no climate data for {city!r}"}
    by_month = working_days_by_month(start, duration_days)
    extra = adjustment(task_type, local, bench, start, duration_days, by_month)
    return {
        **base,
        "adjustment_days": round(extra, 1),
        "applied": True,
        "expected_rain_days_local": round(sum(n * local[m] for m, n in by_month.items()), 1),
        "expected_rain_days_benchmark": round(sum(n * bench[m] for m, n in by_month.items()), 1),
        "working_days": sum(by_month.values()),
        "source": SOURCE,
    }


# ── build (network) ──────────────────────────────────────────────────────────

_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"


def fetch_daily_precipitation(lat: float, lon: float) -> list[tuple[str, float | None]]:
    import requests
    resp = requests.get(_ARCHIVE_URL, params={
        "latitude": lat, "longitude": lon,
        "start_date": f"{YEARS[0]}-01-01", "end_date": f"{YEARS[1]}-12-31",
        "daily": "precipitation_sum", "timezone": "UTC",
    }, timeout=120)
    resp.raise_for_status()
    daily = resp.json()["daily"]
    return list(zip(daily["time"], daily["precipitation_sum"]))


def monthly_rain_day_probability(daily: list[tuple[str, float | None]]) -> dict[int, float]:
    """Share of days with >= RAIN_DAY_MM, per calendar month (missing days skipped)."""
    rain: dict[int, int] = defaultdict(int)
    total: dict[int, int] = defaultdict(int)
    for day, mm in daily:
        if mm is None:
            continue
        m = int(day[5:7])
        total[m] += 1
        rain[m] += mm >= RAIN_DAY_MM
    return {m: rain[m] / total[m] for m in sorted(total)}


_FIELDS = ["location", "country", "month", "rain_day_prob", "mean_rain_days", "years"]


def build_rows() -> list[dict[str, Any]]:
    rows = []
    for name, (country, lat, lon) in LOCATIONS.items():
        probs = monthly_rain_day_probability(fetch_daily_precipitation(lat, lon))
        for m, p in probs.items():
            days_in_month = calendar.monthrange(2001, m)[1]
            rows.append({"location": name, "country": country, "month": m,
                         "rain_day_prob": round(p, 4),
                         "mean_rain_days": round(p * days_in_month, 1),
                         "years": f"{YEARS[0]}-{YEARS[1]}"})
        print(f"{name}: {sum(r['mean_rain_days'] for r in rows if r['location'] == name):.0f} "
              f"rain days/year", file=sys.stderr)
    return rows


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="import-climate", description=__doc__.split("\n")[0])
    p.add_argument("--out", type=Path, default=OUT_FILE)
    args = p.parse_args(argv)
    rows = build_rows()
    with args.out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
