"""Tests for core_tools business logic — no external API calls."""
import pytest
from core_tools import schedule, history, compliance, defects, data_layer


class TestDataLayer:
    def test_list_project_ids(self):
        ids = data_layer.list_project_ids()
        assert len(ids) == 10 and ids[0] == "PRJ-001"

    def test_get_project_returns_plain_values(self):
        p = data_layer.get_project("PRJ-001")
        assert p["project_name"] == "Harbour View Apartments"
        assert p["start_date"] == "2024-01-15"          # date -> ISO string
        assert isinstance(p["budget_aud"], float)        # Decimal -> float

    def test_get_unknown_project_is_none(self):
        assert data_layer.get_project("PRJ-999") is None

    def test_tasks_for_project_filters_in_db(self):
        rows = data_layer.tasks_for_project("PRJ-001")
        assert len(rows) == 8 and {r["project_id"] for r in rows} == {"PRJ-001"}

    def test_search_regulations_treats_wildcards_literally(self):
        assert data_layer.search_regulations("%") == []
        underscore = data_layer.search_regulations("_")  # matches e.g. "fire_safety", not everything
        assert underscore and all(
            "_" in (r["regulation_code"] + r["regulation_name"] + r["category"])
            for r in underscore
        )

    def test_missing_sqlite_db_gives_actionable_error(self, monkeypatch, tmp_path):
        from core_tools import db
        monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'missing.db'}")
        with pytest.raises(db.DatabaseNotInitialised, match="construction-db init"):
            data_layer.ratio_quantiles("piling")  # benchmarks live in this service's database


class TestSchedule:
    def test_get_schedule_valid_project(self):
        result = schedule.get_schedule_data("PRJ-001")
        assert result["project_id"] == "PRJ-001"
        assert result["total_tasks"] == 8
        assert "tasks" in result
        assert result["overdue_tasks"] >= 0

    def test_get_schedule_unknown_project(self):
        result = schedule.get_schedule_data("PRJ-999")
        assert "error" in result

    def test_analyze_gap_valid_task(self):
        result = schedule.analyze_progress_gap("T003")
        assert result["task_id"] == "T003"
        assert "gap_pct" in result
        assert "delay_days_estimate" in result
        # computed by CPM: T003 has 48 days of float before its planned successor start
        assert result["is_critical_path"] is False

    def test_analyze_gap_unknown_task(self):
        result = schedule.analyze_progress_gap("T999")
        assert "error" in result

    def test_overdue_detection(self):
        result = schedule.get_schedule_data("PRJ-001")
        overdue_tasks = [t for t in result["tasks"] if t["overdue"]]
        assert len(overdue_tasks) > 0

    def test_critical_path_flagged(self):
        result = schedule.get_schedule_data("PRJ-001")
        critical = [t for t in result["tasks"] if t["is_critical_path"]]
        assert len(critical) > 0


class TestHistory:
    def test_known_type_and_city(self):
        result = history.get_history_delays("piling", "Sydney")
        assert result["found"] is True
        assert result["avg_delay_days"] > 0
        assert result["delay_frequency_pct"] > 0
        assert result["sample_size"] >= 20
        assert result["source"].startswith("DSLIB")

    def test_unknown_type(self):
        result = history.get_history_delays("unknown_task_type")
        assert result["found"] is True and result["pooled"] is True
        assert result["sample_size"] > 1000  # the pooled "all activities" benchmark

    def test_known_type_is_not_pooled(self):
        assert history.get_history_delays("concrete")["pooled"] is False

    def test_seasonal_weather_adjustment(self):
        # Brisbane is wetter in Feb than in Aug; both are drier than Ghent
        feb = history.get_history_delays("excavation", "Brisbane", start="2024-02-01", duration_days=28)
        aug = history.get_history_delays("excavation", "Brisbane", start="2024-08-01", duration_days=28)
        a_feb, a_aug = feb["weather_adjustment"], aug["weather_adjustment"]
        assert a_feb["applied"] and a_aug["applied"]
        assert a_feb["adjustment_days"] > a_aug["adjustment_days"]
        assert aug["p90_adjusted_days"] <= feb["p90_adjusted_days"]

    def test_indoor_work_not_adjusted(self):
        r = history.get_history_delays("fitout", "Brisbane", start="2024-02-01", duration_days=28)
        assert r["weather_adjustment"]["applied"] is False
        assert r["p90_adjusted_days"] == r["p90_delay_days"]

    def test_city_fallback(self):
        result = history.get_history_delays("piling", "Darwin")
        assert result["found"] is True

    def test_benchmark_is_city_independent(self):
        sydney = history.get_history_delays("concrete", "Sydney")
        melbourne = history.get_history_delays("concrete", "Melbourne")
        assert sydney["found"] and melbourne["found"]
        assert sydney["p90_delay_days"] == melbourne["p90_delay_days"]


class TestCompliance:
    def test_check_compliance_valid(self):
        result = compliance.check_compliance("PRJ-002")
        assert result["project_id"] == "PRJ-002"
        assert result["compliance_risk"] in ("LOW", "MEDIUM", "HIGH")
        assert result["non_compliant"] >= 1

    def test_non_compliant_project_is_high_risk(self):
        result = compliance.check_compliance("PRJ-002")
        assert result["compliance_risk"] == "HIGH"

    def test_unknown_project(self):
        result = compliance.check_compliance("PRJ-999")
        assert "error" in result

    def test_lookup_regulation_finds_results(self):
        results = compliance.lookup_regulation("fire")
        assert len(results) > 0
        for r in results:
            assert "regulation_code" in r

    def test_lookup_regulation_no_match(self):
        results = compliance.lookup_regulation("xyzzy_nonexistent")
        assert results == []

    def test_lookup_regulation_returns_no_project_data(self):
        # Not project-scoped in authz, so it must not leak other projects' status.
        # "fire" matches regulations recorded on several projects.
        results = compliance.lookup_regulation("fire")
        assert results
        for r in results:
            assert set(r) == {"regulation_code", "regulation_name", "category"}
        codes = [r["regulation_code"] for r in results]
        assert len(codes) == len(set(codes)), "one row per regulation, not per project"


class TestDefects:
    def test_find_by_type_structural(self):
        results = defects.find_by_type("PRJ-001", "structural")
        assert len(results) > 0
        for d in results:
            assert d["defect_id"].startswith("D")
            assert "severity" in d

    def test_find_by_type_no_match(self):
        results = defects.find_by_type("PRJ-999", "structural")
        assert results == []

    def test_get_all_for_project(self):
        result = defects.get_all_for_project("PRJ-003")
        assert result["total"] > 0
        assert "by_severity" in result

    def test_critical_defects_exist(self):
        result = defects.get_all_for_project("PRJ-003")
        assert result["by_severity"].get("critical", 0) >= 1


def test_benchmark_for_task_matches_risk_rules():
    """The agents' benchmark tool must report the same P90 the risk rules grade with."""
    from core_tools import history, risk
    for project_id in ("PRJ-002", "PRJ-005", "PRJ-010"):
        for f in risk.assess_project(project_id)["findings"]:
            p90 = f["evidence"].get("historical_p90_overrun_days") if f["source"] == "schedule" else None
            if p90 is None:
                continue
            assert history.benchmark_for_task(f["task_id"])["p90_adjusted_days"] == p90


def test_benchmark_for_unknown_task():
    from core_tools import history
    assert "error" in history.benchmark_for_task("T999")
