"""Build the historical delay benchmark from DSLIB (real-life project tracking data).

DSLIB is the empirical project library of the Operations Research & Scheduling
group at Ghent University: baseline schedules plus periodic tracking data for
231 real projects, mostly Belgian construction. Primary reference:

    Batselier, J. & Vanhoucke, M. (2015). Construction and evaluation framework
    for a real-life project database. International Journal of Project
    Management, 33(3), 697-710. https://doi.org/10.1016/j.ijproman.2014.09.004

Download the latest release zip from
https://github.com/MarioVanhoucke/DSLIB-Dynamic-Scheduling-Empirical-Project-Library/releases/latest
and unpack it. Then:

    uv run --with openpyxl import-dslib "path/to/DSLIB 3.4"

What it does
  1. Reads DSLIB_Analysis_Sheet.xlsx and keeps construction projects whose
     tracking data is rated authentic (green, "G") in the Batselier & Vanhoucke
     classification. Projects with simulated or partial tracking are skipped,
     so the statistics come from real progress only.
  2. Drops bookkeeping entries (planned under 2 working days, or actual/planned
     outside 0.1-10x: placeholders and activities ticked off without a real
     duration). For every remaining finished leaf activity in a project's
     last tracking period it
     measures the activity's own duration overrun:
         overrun = max(0, actual span - planned span), calendar days,
     with both spans laid on a Mon-Fri calendar from the actual start. This
     leaves out slip inherited from late predecessors (a late start), which
     the CPM cascade rule judges separately; the risk rubric compares the
     same quantity for an in-progress task (projected duration - planned
     duration). The finish delay (actual - baseline finish) is kept per
     activity for reference only.
  3. Maps activity names (Dutch, French or English) to this project's task
     types by keyword and aggregates per task type into rows with the
     historical_delays schema (city "all", season "all"). The column names
     predate DSLIB: *_delay_days hold overrun days. A pooled task_type "all"
     row (every finished activity) backs up types with too little data.
  4. Writes the full distribution of actual / planned duration per task type
     (quantiles 0, 5, ..., 100; plus "all") for the Monte Carlo forecast in
     core_tools.forecast.

Only the aggregates are written into the repository. DSLIB has no licence
file; it asks to be cited, so we publish derived statistics with the citation
and keep the raw activity data out of git (use --activities-out to inspect it).
"""
from __future__ import annotations

import argparse
import csv
import math
import re
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

CITY = "all"               # DSLIB is one benchmark, not per city or season
SEASON = "all"
HISTORY_ID_PREFIX = "H"
COMMON_CAUSES = ""         # DSLIB records progress, not delay causes
MIN_SAMPLE = 20            # task types with fewer activities are left out
MIN_PROJECTS = 5           # ... or drawn from fewer projects
# Cleaning (see clean()): bookkeeping entries, not real durations.
MIN_PLANNED_WORKING_DAYS = 2.0   # <= 1-day placeholders ("meerwerk", 1 h) explode the ratio
RATIO_BOUNDS = (0.1, 10.0)       # e.g. 193 days planned, ticked off after 1 day
HOURS_PER_DAY = 8.0

OUT_FILE = Path(__file__).parents[4] / "data" / "historical_delays.csv"
QUANTILES_FILE = OUT_FILE.parent / "duration_ratio_quantiles.csv"
QUANTILE_STEP = 5
ALL_TYPES = "all"

# First match wins, so specific types come before broad ones (fitout appears
# twice: partition walls must beat the concrete "wanden"/"structuur" terms). Patterns are
# matched against the lower-cased activity name with word-ish boundaries kept
# loose on purpose: Dutch compounds ("funderingsplaat", "dakisolatie").
TASK_TYPE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("survey", ("survey", "landmeet", "uitzet", "plaatsbeschrijving", "sondering",
                "grondonderzoek", "inplanting")),
    ("design", ("design", "ontwerp", "engineering", "studie", "tekening", "plans ",
                "permit", "vergunning")),
    ("demolition", ("demol", "afbraak", "afbreken", "opbraak", "sloop", "slopen", "breekwerk",
                    "strip out", "asbest")),
    ("tunnelling", ("tunnel",)),
    ("piling", ("pile", "piling", "palen", "paal", "damwand", "sheet pil", "secant",
                "diepwand", "micropal")),
    ("excavation", ("excavat", "graafwerk", "uitgraving", "ontgraving", "grondwerk",
                    "earthwork", "bemaling", "dewater", "trench", "sleuf", "terrassement",
                    "beschoeiing")),
    ("structural_steel", ("steel structure", "structural steel", "staalbouw",
                          "staalstructuur", "staalconstructie", "metaalstructuur",
                          "steel frame", "charpente")),
    ("roofing", ("roof", "dak", "dakwerk", "dakbedekking", "zinkwerk", "goot",
                 "toiture", "spanten")),
    ("facade", ("facade", "façade", "gevel", "metselwerk", "parament", "cladding",
                "buitenschrijnwerk", "ramen", "window", "glazing", "beglazing",
                "gevelsteen", "curtain wall", "crepi", "dorpel", "voegwerk", "glas ")),
    ("mep", ("electr", "elektr", "hvac", "ventilat", "sanitair", "sanitary", "san/cv",
             "plumbing", "loodgiet", "verwarming", "heating", "cv ", "c.v.", "koeling",
             "mechanical", "technieken", "technics", " lift", "sprinkler", "riolering",
             "sewer", "domotica", "bekabeling", "cabling", "data ", "installatie",
             "convector", "verlichting", "lighting", "aansluiting water", "regenwater",
             "afvoer", "wp ", "warmtepomp")),
    ("fitout", ("binnenwand", "verplaatsbare wand", "systeemwand", "tapijt", "carpet",
                "plakwerk", "bezettingswerk", "binnenschr", "luchtdicht")),
    ("concrete", ("concrete", "beton", "fundering", "foundation", "slab", "vloerplaat",
                  "chape", "gewapend", "formwork", "bekisting", "wapening", "ruwbouw",
                  "structural work", "chape", "kolommen", "columns", "balken", "welfsel",
                  "predal", "prefab", "gietvloer", "dekvloer", "bekist", "ontkist", "wapenen",
                  "uitharden", "koker", "randbalk", "tussenbordes", "gewelf", "structuur")),
    ("fitout", ("fit-out", "fitout", "fit out", "afwerking", "finishing", "pleister",
                "plaster", "schilder", "paint", "tegel", "tiling", "tile", "vloer",
                "floor", "binnenschrijnwerk", "deuren", "doors", "keuken", "kitchen",
                "plafond", "ceiling", "gyproc", "gipskarton", "partition", "isolat",
                "insulation", "trap", "stairs", "meubilair", "furniture", "carpentry",
                "schrijnwerk", "parket", "behang", "silicon", "joint")),
    ("landscaping", ("landscap", "omgevingswerk", "omgevingsaanleg", "tuin", "garden",
                     "beplanting", "planting", "groen", "verharding", "paving",
                     "bestrating", "klinker", "oprit", "terras", "buitenaanleg")),
    ("civil", ("road", "wegenis", " weg ", "asfalt", "asphalt", "railway", " rail", "spoor", "bridge", "brug",
               "kade", "quay", "sluis", " lock ", "culvert", "duiker", "kunstwerk",
               "signal", "catenary", "bovenleiding", "pipeline", "leiding", "drainage",
               "afwatering", "riool")),
    ("commissioning", ("commission", "oplevering", "handover", "keuring", "inspection",
                       "test", "proef", "proeven", "opstart", "start-up", "startup", "ingebruikname")),
]


def classify(name: str) -> str | None:
    """Map an activity name to one of the project's task types, or None."""
    text = f" {name.lower().strip()} "
    for task_type, keywords in TASK_TYPE_KEYWORDS:
        if any(k in text for k in keywords):
            return task_type
    return None


_DURATION = re.compile(r"^\s*(-?\d+(?:[.,]\d+)?)\s*([a-z]*)\s*$", re.I)


def parse_duration_days(value: Any) -> float | None:
    """ProTrack durations ('5d', '40h', '2w', '0') -> working days."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = _DURATION.match(str(value))
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    unit = m.group(2).lower()
    if unit in ("", "d", "day", "days"):
        return n
    if unit in ("h", "hr", "hrs", "hour", "hours"):
        return n / HOURS_PER_DAY
    if unit in ("w", "wk", "week", "weeks"):
        return n * 5
    if unit in ("m", "min", "mins"):
        return n / (60 * HOURS_PER_DAY)
    return None


def add_working_days(start: date, working_days: float) -> date:
    """Date of the last working day of an activity that starts on `start` and
    lasts `working_days` Mon-Fri days (a 1-day activity ends the day it starts)."""
    days = max(1, math.ceil(working_days - 1e-9))
    current = start
    while current.weekday() >= 5:
        current += timedelta(days=1)
    remaining = days - 1
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


@dataclass
class Activity:
    project_code: str
    sector: str
    activity_id: str
    name: str
    task_type: str | None
    baseline_start: date
    baseline_end: date
    actual_start: date
    actual_end: date
    planned_working_days: float
    actual_working_days: float
    overrun_days: int  # max(0, actual span - planned span), calendar days
    delay_days: int    # max(0, actual_end - baseline_end), reference only
    duration_ratio: float = 1.0  # actual span / planned span (calendar days)


def activities_from_tracking(rows: Iterable[tuple], project_code: str,
                             sector: str) -> list[Activity]:
    """Finished leaf activities from a tracking-period sheet's rows.

    Rows are the sheet's values; the header row has 'ID' in column A and
    'Actual Start' somewhere. Summary rows (WBS parents) have no Tracking status.
    """
    header: dict[str, int] | None = None
    out: list[Activity] = []
    for row in rows:
        if header is None:
            if row and row[0] == "ID" and "Actual Start" in row:
                header = {str(v): i for i, v in enumerate(row) if v is not None}
            continue

        def col(name: str) -> Any:
            i = header.get(name)
            return row[i] if i is not None and i < len(row) else None

        if col("ID") is None or col("Tracking") != "Finished":
            continue
        b_start, b_end = _as_date(col("Baseline Start")), _as_date(col("Baseline End"))
        a_start = _as_date(col("Actual Start"))
        planned = parse_duration_days(col("Duration"))
        actual = parse_duration_days(col("Actual Duration"))
        if not (b_start and b_end and a_start) or planned is None or actual is None:
            continue
        if planned <= 0 or actual <= 0:   # milestones carry no duration signal
            continue
        a_end = add_working_days(a_start, actual)
        planned_end_from_actual = add_working_days(a_start, planned)
        name = str(col("Name") or "").strip()
        out.append(Activity(
            project_code=project_code, sector=sector, activity_id=str(col("ID")),
            name=name, task_type=classify(name),
            baseline_start=b_start, baseline_end=b_end,
            actual_start=a_start, actual_end=a_end,
            planned_working_days=planned, actual_working_days=actual,
            overrun_days=max(0, (a_end - planned_end_from_actual).days),
            delay_days=max(0, (a_end - b_end).days),
            duration_ratio=round(((a_end - a_start).days + 1)
                                 / ((planned_end_from_actual - a_start).days + 1), 4),
        ))
    return out


def clean(activities: Iterable[Activity]) -> tuple[list[Activity], int]:
    """Activities with a usable duration record, and how many were dropped."""
    kept, dropped = [], 0
    lo, hi = RATIO_BOUNDS
    for a in activities:
        if a.planned_working_days < MIN_PLANNED_WORKING_DAYS or not lo <= a.duration_ratio <= hi:
            dropped += 1
        else:
            kept.append(a)
    return kept, dropped


def percentile(values: list[int], q: float) -> float:
    """Linear-interpolated percentile (same as numpy's default)."""
    if not values:
        raise ValueError("percentile of empty list")
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def aggregate(activities: Iterable[Activity], min_sample: int = MIN_SAMPLE,
              min_projects: int = MIN_PROJECTS) -> list[dict[str, Any]]:
    """One historical_delays row per task type, from duration overruns.

    avg_delay_days      mean overrun of the activities that overran (matches
                        the "X% overran, averaging N days" reading in history.py)
    delay_frequency_pct share of activities that took longer than planned
    p90_delay_days      90th percentile overrun over all activities (on time = 0)
    """
    by_type: dict[str, list[int]] = defaultdict(list)
    projects: dict[str, set[str]] = defaultdict(set)
    for a in activities:
        for key in ((a.task_type, ALL_TYPES) if a.task_type else (ALL_TYPES,)):
            by_type[key].append(a.overrun_days)
            projects[key].add(a.project_code)
    rows = []
    for task_type in sorted(by_type, key=lambda t: (t == ALL_TYPES, t)):
        delays = by_type[task_type]
        if len(delays) < min_sample or len(projects[task_type]) < min_projects:
            continue
        late = [d for d in delays if d > 0]
        rows.append({
            "task_type": task_type,
            "city": CITY,
            "avg_delay_days": round(sum(late) / len(late)) if late else 0,
            "delay_frequency_pct": round(100 * len(late) / len(delays), 1),
            "common_causes": COMMON_CAUSES,
            "season": SEASON,
            "sample_size": len(delays),
            "p90_delay_days": math.ceil(percentile(delays, 0.9)),
        })
    for i, row in enumerate(rows, 1):
        row["history_id"] = f"{HISTORY_ID_PREFIX}{i:03d}"
    return rows


def ratio_quantiles(activities: Iterable[Activity], min_sample: int = MIN_SAMPLE,
                    min_projects: int = MIN_PROJECTS,
                    step: int = QUANTILE_STEP) -> list[dict[str, Any]]:
    """Quantiles of actual/planned duration per task type, plus pooled "all"."""
    by_type: dict[str, list[float]] = defaultdict(list)
    projects: dict[str, set[str]] = defaultdict(set)
    for a in activities:
        for key in ((a.task_type, ALL_TYPES) if a.task_type else (ALL_TYPES,)):
            by_type[key].append(a.duration_ratio)
            projects[key].add(a.project_code)
    rows = []
    for task_type in sorted(by_type, key=lambda t: (t == ALL_TYPES, t)):
        ratios = by_type[task_type]
        if len(ratios) < min_sample or len(projects[task_type]) < min_projects:
            continue
        for q in range(0, 101, step):
            rows.append({"task_type": task_type, "quantile": q,
                         "ratio": round(percentile(ratios, q / 100), 4),
                         "sample_size": len(ratios), "projects": len(projects[task_type])})
    return rows


# ── Excel I/O (needs openpyxl, only when importing) ─────────────────────────

def _openpyxl():
    try:
        import openpyxl
    except ImportError:  # pragma: no cover - depends on the environment
        sys.exit("openpyxl is needed to read DSLIB: uv run --with openpyxl import-dslib ...")
    return openpyxl


def eligible_projects(analysis_sheet: Path) -> dict[str, str]:
    """{project code: sector} for construction projects with authentic tracking."""
    wb = _openpyxl().load_workbook(analysis_sheet, read_only=True, data_only=True)
    out = {}
    for row in wb["DSLIB"].iter_rows(min_row=4, values_only=True):
        code, sector, tracking = row[0], row[3], row[9]
        if code and "construction" in str(sector).lower() and tracking == "G":
            out[str(code).strip()] = str(sector).strip()
    wb.close()
    return out


def _last_tracking_sheet(wb) -> Any | None:
    tps = []
    for ws in wb.worksheets:
        m = re.fullmatch(r"(?:Project Control - )?TP(\d+)", ws.title.strip())
        if m:
            tps.append((int(m.group(1)), ws))
    return max(tps, key=lambda t: t[0])[1] if tps else None


def load_activities(dslib_dir: Path) -> tuple[list[Activity], list[str]]:
    """All finished activities of eligible projects, plus warnings."""
    projects = eligible_projects(dslib_dir / "DSLIB_Analysis_Sheet.xlsx")
    files = {p.name.split(" ", 1)[0]: p for p in (dslib_dir / "Excel").glob("*.xlsx")
             if not p.name.startswith(("~", "."))}
    openpyxl = _openpyxl()
    activities, warnings = [], []
    for code, sector in sorted(projects.items()):
        path = files.get(code)
        if path is None:
            warnings.append(f"{code}: no Excel file")
            continue
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = _last_tracking_sheet(wb)
        if ws is None:
            warnings.append(f"{code}: no tracking period sheet")
        else:
            acts = activities_from_tracking(ws.iter_rows(values_only=True), code, sector)
            if not acts:
                warnings.append(f"{code}: no finished activities in {ws.title}")
            activities.extend(acts)
        wb.close()
    return activities, warnings


_FIELDS = ["history_id", "task_type", "city", "avg_delay_days", "delay_frequency_pct",
           "common_causes", "season", "sample_size", "p90_delay_days"]


def write_rows(rows: list[dict[str, Any]], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="import-dslib", description=__doc__.split("\n")[0])
    p.add_argument("dslib_dir", type=Path, help="unpacked DSLIB release folder")
    p.add_argument("--out", type=Path, default=OUT_FILE)
    p.add_argument("--quantiles-out", type=Path, default=QUANTILES_FILE)
    p.add_argument("--activities-out", type=Path,
                   help="also write the activity-level rows (kept out of git)")
    p.add_argument("--min-sample", type=int, default=MIN_SAMPLE)
    p.add_argument("--min-projects", type=int, default=MIN_PROJECTS)
    args = p.parse_args(argv)

    raw, warnings = load_activities(args.dslib_dir)
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    activities, dropped = clean(raw)
    rows = aggregate(activities, args.min_sample, args.min_projects)
    write_rows(rows, args.out)
    quantiles = ratio_quantiles(activities, args.min_sample, args.min_projects)
    with args.quantiles_out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["task_type", "quantile", "ratio", "sample_size",
                                           "projects"], lineterminator="\n")
        w.writeheader()
        w.writerows(quantiles)

    if args.activities_out:
        with args.activities_out.open("w", newline="", encoding="utf-8") as fh:
            fields = list(asdict(activities[0])) if activities else []
            w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
            w.writeheader()
            w.writerows(asdict(a) for a in activities)

    classified = sum(1 for a in activities if a.task_type)
    print(f"{len({a.project_code for a in activities})} projects, {len(activities)} "
          f"finished activities ({dropped} bookkeeping entries dropped), {classified} classified "
          f"({100 * classified / max(1, len(activities)):.0f}%) -> {len(rows)} task types")
    print(f"wrote {args.out} and {args.quantiles_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
