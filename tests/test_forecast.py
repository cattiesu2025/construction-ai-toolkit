"""Monte Carlo forecast (core_tools.forecast) and the DSLIB backtest parsers."""
from datetime import date

import pytest

from core_tools import authz, forecast
from core_tools.dslib_backtest import parse_lag_days, parse_predecessors

D = date(2025, 1, 6)  # Monday
FLAT = forecast.RatioSampler({"all": [(0.0, 1.0), (1.0, 1.0)]})   # every ratio = 1
SPREAD = forecast.RatioSampler({"all": [(0.0, 0.5), (0.5, 1.0), (1.0, 2.0)]})


def _t(tid, start, days, **kw):
    return forecast.SimTask(task_id=tid, task_type="x", planned_start=start, planned_days=days, **kw)


class TestSampler:
    def test_interpolates_between_quantiles(self):
        assert SPREAD.sample("x", 0.25) == pytest.approx(0.75)
        assert SPREAD.sample("x", 0.75) == pytest.approx(1.5)
        assert SPREAD.sample("x", 0.0) == 0.5 and SPREAD.sample("x", 1.0) == 2.0

    def test_unknown_type_uses_pooled(self):
        s = forecast.RatioSampler({"all": [(0, 1.0), (1, 1.0)], "mep": [(0, 3.0), (1, 3.0)]})
        assert s.sample("mep", 0.5) == 3.0 and s.sample("roofing", 0.5) == 1.0

    def test_needs_pooled_row(self):
        with pytest.raises(ValueError):
            forecast.RatioSampler.from_rows([{"task_type": "mep", "quantile": 0, "ratio": 1.0}])


class TestSimulate:
    def test_flat_ratios_reproduce_the_plan(self):
        tasks = [_t("A", D, 10), _t("B", D, 5)]
        r = forecast.simulate(tasks, [("A", "B")], D, FLAT, runs=50)
        assert r["project_finish"]["p10"] == r["project_finish"]["p90"] == "2025-01-21"
        assert {t["task_id"]: t["criticality_index"] for t in r["tasks"]} == {"A": 1.0, "B": 1.0}

    def test_finished_tasks_keep_actual_dates(self):
        tasks = [_t("A", D, 10, actual_start=D, actual_end=date(2025, 1, 20), progress=100),
                 _t("B", D, 5)]
        r = forecast.simulate(tasks, [("A", "B")], date(2025, 1, 20), FLAT, runs=10)
        a = next(t for t in r["tasks"] if t["task_id"] == "A")
        assert a["status"] == "done" and a["finish_p50"] == "2025-01-20"
        assert r["project_finish"]["p50"] == "2025-01-25"

    def test_in_progress_history_vs_current_pace(self):
        # 20-day task, 10 days in, only 25% done -> observed pace 2x slower
        t = _t("A", D, 20, actual_start=D, progress=25)
        as_of = date(2025, 1, 16)
        hist = forecast.simulate([t], [], as_of, FLAT, runs=5, pace="history")
        cur = forecast.simulate([t], [], as_of, FLAT, runs=5, pace="current")
        assert hist["finish_days"][0] == 15   # 75% of 20 days
        assert cur["finish_days"][0] == 30    # 75% of 20 days at 2x

    def test_relations_ss_ff_and_lag(self):
        tasks = [_t("A", D, 10), _t("B", D, 4), _t("C", D, 4), _t("D", D, 4)]
        edges = [("A", "B", "SS", 3), ("A", "C", "FF", 0), ("A", "D", "FS", 2)]
        r = {t["task_id"]: t["finish_p50"] for t in
             forecast.simulate(tasks, edges, D, FLAT, runs=5)["tasks"]}
        assert r["B"] == "2025-01-13"   # starts A + 3
        assert r["C"] == "2025-01-16"   # finishes with A
        assert r["D"] == "2025-01-22"   # A finish + 2 + 4

    def test_seed_makes_it_deterministic(self):
        tasks = [_t("A", D, 10), _t("B", D, 10)]
        a = forecast.simulate(tasks, [("A", "B")], D, SPREAD, runs=200, seed=7)
        b = forecast.simulate(tasks, [("A", "B")], D, SPREAD, runs=200, seed=7)
        assert a == b
        assert a["project_finish"]["p10"] < a["project_finish"]["p90"]

    def test_on_date_probabilities(self):
        tasks = [_t("A", D, 10), _t("B", D, 10)]
        r = forecast.simulate(tasks, [("A", "B")], D, SPREAD, runs=500, on_date=date(2025, 1, 14))
        for t in r["tasks"]:
            assert 0 <= t["p_in_progress_on_date"] + t["p_done_by_date"] <= 1
        a = next(t for t in r["tasks"] if t["task_id"] == "A")
        assert a["p_in_progress_on_date"] > 0.5   # A usually still running on day 8

    def test_weather_adds_days(self):
        r = forecast.simulate([_t("A", D, 10)], [], D, FLAT, runs=5,
                              weather=lambda tt, s, n: 3.0)
        assert r["finish_days"][0] == 13


class TestForecastProject:
    def test_sample_project(self, monkeypatch):
        monkeypatch.setenv("AS_OF_DATE", "2024-07-15")
        r = forecast.forecast_project("PRJ-001", on_date="2024-10-01", runs=300)
        p = r["project_finish"]
        assert p["p10"] <= p["p50"] <= p["p80"] <= p["p90"]
        assert 0 <= r["prob_finish_by_planned"] <= 1 and r["weather_adjusted"]
        assert r["pace"] == "history" and "finish_days" not in r
        assert r["on_date"]["most_likely_in_progress"]
        assert r == forecast.forecast_project("PRJ-001", on_date="2024-10-01", runs=300)

    def test_unknown_project(self):
        assert "error" in forecast.forecast_project("PRJ-999")

    def test_access_policy(self):
        assert "forecast_project" in authz.ROLE_TOOLS["pm"]
        assert "forecast_project" not in authz.ROLE_TOOLS["worker"]  # shows every crew's tasks
        assert authz.TOOL_SCOPE["forecast_project"] == "project"


class TestBacktestParsers:
    @pytest.mark.parametrize("text,days", [("", 0), ("+1d", 1), ("-1w", -7), ("-1w 1d", -8),
                                           ("+16h", 3), ("+2w", 14)])
    def test_lag(self, text, days):
        assert parse_lag_days(text) == days

    def test_predecessors(self):
        assert parse_predecessors("1FS;25SS+2d;7FF-1w") == [
            ("1", "FS", 0), ("25", "SS", 3), ("7", "FF", -7)]
        assert parse_predecessors(None) == []
