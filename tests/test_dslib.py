"""DSLIB importer (pure parts) and the committed empirical benchmark."""
import csv
from datetime import date, datetime

import pytest

from core_tools import data_layer, dslib, history


class TestParseDuration:
    @pytest.mark.parametrize("raw,days", [
        ("5d", 5), ("16 d", 16), ("40h", 5), ("808h", 101), ("2w", 10), ("0", 0),
        (3, 3), ("1,5d", 1.5),
    ])
    def test_units(self, raw, days):
        assert dslib.parse_duration_days(raw) == pytest.approx(days)

    @pytest.mark.parametrize("raw", [None, "", "abc", "5 months"])
    def test_unparseable(self, raw):
        assert dslib.parse_duration_days(raw) is None


class TestAddWorkingDays:
    def test_one_day_ends_same_day(self):
        assert dslib.add_working_days(date(2016, 3, 11), 1) == date(2016, 3, 11)  # Fri

    def test_skips_weekend(self):
        # Fri + 5 working days -> next Thu
        assert dslib.add_working_days(date(2016, 3, 11), 5) == date(2016, 3, 17)

    def test_weekend_start_moves_to_monday(self):
        assert dslib.add_working_days(date(2016, 3, 12), 1) == date(2016, 3, 14)

    def test_fractional_rounds_up(self):
        assert dslib.add_working_days(date(2016, 3, 14), 1.5) == date(2016, 3, 15)


class TestClassify:
    @pytest.mark.parametrize("name,task_type", [
        ("Dakisolatie", "roofing"),
        ("F1 san/cv", "mep"),
        ("F1 pleister", "fitout"),
        ("Bekisten plaat koker A", "concrete"),
        ("Binnenwanden", "fitout"),            # not concrete "wanden"
        ("Paalfundering kant spoor B", "piling"),
        ("Staalstructuur sporthal", "structural_steel"),
        ("Afbraak bestaande plafonds", "demolition"),
        ("Uitzetten van de werf", "survey"),
        ("Concrete blocks", "concrete"),       # "lock" must not hit civil
        ("Opkuis", None),
    ])
    def test_keywords(self, name, task_type):
        assert dslib.classify(name) == task_type

    def test_types_are_the_projects_task_types(self):
        with open(dslib.OUT_FILE.parent / "tasks.csv", newline="") as fh:
            task_types = {r["task_type"] for r in csv.DictReader(fh)}
        assert {t for t, _ in dslib.TASK_TYPE_KEYWORDS} <= task_types


HEADER = ("ID", "Name", "Baseline Start", "Baseline End", "Duration", "Actual Start",
          "Actual Duration", "Tracking")


def _row(i, name, b_start, b_end, dur, a_start, a_dur, status="Finished"):
    return (i, name, b_start, b_end, dur, a_start, a_dur, status)


class TestActivitiesFromTracking:
    def test_overrun_and_finish_delay(self):
        rows = [
            (None, "TP Status Date"),
            HEADER,
            _row(0, "Project", datetime(2016, 3, 11), datetime(2016, 7, 29), "101d", None, "101d", None),
            # on time: Fri 11 Mar + 5 wd -> Thu 17 Mar = baseline end
            _row(1, "F1 ventilatie", datetime(2016, 3, 11, 8), datetime(2016, 3, 17, 17), "5d",
                 datetime(2016, 3, 11, 8), "5d"),
            # starts 7 days late and takes 2 extra working days
            _row(2, "F1 pleister", datetime(2016, 3, 18, 8), datetime(2016, 3, 24, 17), "5d",
                 datetime(2016, 3, 25, 8), "7d"),
            # early finish counts as 0, not negative
            _row(3, "Dakwerk", datetime(2016, 4, 1), datetime(2016, 4, 14), "10d",
                 datetime(2016, 4, 1), "5d"),
            _row(4, "Not started", datetime(2016, 5, 1), datetime(2016, 5, 5), "5d", None, "0",
                 "Not Started"),
            _row(5, "Milestone", datetime(2016, 5, 1), datetime(2016, 5, 1), "0d",
                 datetime(2016, 5, 1), "0d"),
        ]
        acts = dslib.activities_from_tracking(rows, "C2016-24", "Construction")
        # pleister: finish delay 11 d (late start + overrun); own overrun = 7 wd
        # (Fri 25 Mar -> Mon 4 Apr) vs 5 wd (-> Thu 31 Mar) = 4 calendar days
        assert [(a.activity_id, a.task_type, a.overrun_days, a.delay_days) for a in acts] == [
            ("1", "mep", 0, 0), ("2", "fitout", 4, 11), ("3", "roofing", 0, 0),
        ]
        assert acts[1].actual_end == date(2016, 4, 4)  # Fri 25 Mar + 7 wd -> Mon 4 Apr


def _act(task_type, overrun, project="C"):
    d = date(2020, 1, 1)
    return dslib.Activity(project, "Construction", "1", "x", task_type, d, d, d, d, 1, 1,
                          overrun, 999)


class TestAggregate:
    def test_statistics(self):
        acts = [_act("mep", d, f"P{i % 3}") for i, d in enumerate([0, 0, 0, 0, 0, 2, 4, 6, 8, 100])]
        acts += [_act(None, 50)] + [_act("roofing", 1, f"P{i}") for i in range(3)]
        acts += [_act("facade", 1)] * 10  # enough rows, but from a single project
        rows = dslib.aggregate(acts, min_sample=5, min_projects=3)
        assert rows[0] == {
            "task_type": "mep", "city": "all", "avg_delay_days": 24,
            "delay_frequency_pct": 50.0, "common_causes": "", "season": "all",
            "sample_size": 10, "p90_delay_days": 18, "history_id": "H001",
        }  # aggregates overrun_days (finish delay 999 ignored); p90 = 8 + 0.1*92 -> 18
        # roofing/facade filtered out; the pooled row (last) takes every activity
        assert [r["task_type"] for r in rows] == ["mep", "all"]
        assert rows[1]["sample_size"] == len(acts) and rows[1]["history_id"] == "H002"

    def test_clean_drops_bookkeeping_entries(self):
        d = date(2020, 1, 1)
        def act(planned, ratio):
            return dslib.Activity("C", "s", "1", "x", "mep", d, d, d, d, planned, planned * ratio,
                                  0, 0, ratio)
        kept, dropped = dslib.clean([act(1, 1.0), act(5, 1.2), act(5, 12.0), act(100, 0.05),
                                     act(2, 0.1)])
        assert [a.duration_ratio for a in kept] == [1.2, 0.1] and dropped == 3

    def test_ratio_quantiles(self):
        acts = [dslib.Activity(f"P{i % 5}", "s", "1", "x", "mep", *[date(2020, 1, 1)] * 4,
                               1, 1, 0, 0, r) for i, r in enumerate([0.5, 1, 1, 1, 2] * 4)]
        rows = dslib.ratio_quantiles(acts, min_sample=5, min_projects=5, step=50)
        assert [(r["task_type"], r["quantile"], r["ratio"]) for r in rows] == [
            ("mep", 0, 0.5), ("mep", 50, 1.0), ("mep", 100, 2.0),
            ("all", 0, 0.5), ("all", 50, 1.0), ("all", 100, 2.0)]

    def test_percentile_matches_numpy_linear(self):
        assert dslib.percentile([1, 2, 3, 4], 0.9) == pytest.approx(3.7)


class TestCommittedBenchmark:
    def test_file_shape(self):
        with dslib.OUT_FILE.open(newline="") as fh:
            rows = list(csv.DictReader(fh))
        assert rows and all(r["city"] == "all" for r in rows)
        assert rows[-1]["task_type"] == "all"
        assert all(int(r["sample_size"]) >= dslib.MIN_SAMPLE for r in rows)
        assert len({r["task_type"] for r in rows}) == len(rows)

    def test_lookup_from_any_city(self):
        res = history.get_history_delays("concrete", "Brisbane")
        assert res["found"] and res["source"].startswith("DSLIB")
        assert res["common_causes"] == []
        assert res["sample_size"] >= dslib.MIN_SAMPLE

    def test_v1_sample_is_archived_not_loaded(self):
        assert (dslib.OUT_FILE.parent / "archive" / "historical_delays_v1_sample.csv").exists()
        assert data_layer.historical_delay("concrete", "Sydney") is None


class TestClimate:
    def test_working_days_by_month(self):
        from core_tools import climate
        # Thu 30 Jan 2025 for 5 days: Thu, Fri (Jan), Sat, Sun, Mon 3 Feb
        assert climate.working_days_by_month(date(2025, 1, 30), 5) == {1: 2, 2: 1}

    def test_adjustment_is_sensitivity_times_rain_day_difference(self):
        from core_tools import climate
        start, days = date(2025, 7, 1), 31   # July 2025: 23 working days
        res = climate.rain_adjustment_days("excavation", "Perth", start, days)
        local = climate.rain_day_probability("Perth", 7)
        bench = climate.rain_day_probability(climate.BENCHMARK_LOCATION, 7)
        assert res["working_days"] == 23
        assert res["adjustment_days"] == pytest.approx(23 * 1.0 * (local - bench), abs=0.05)

    def test_unknown_city_is_not_adjusted(self):
        from core_tools import climate
        res = climate.rain_adjustment_days("excavation", "Atlantis", date(2025, 7, 1), 30)
        assert res["applied"] is False and res["adjustment_days"] == 0

    def test_project_cities_have_climate_data(self):
        from core_tools import climate
        with open(dslib.OUT_FILE.parent / "projects.csv", newline="") as fh:
            cities = {r["city"] for r in csv.DictReader(fh)}
        assert cities <= set(climate.LOCATIONS)
