"""Rule backtest on DSLIB-shaped snapshots (no DSLIB files needed)."""
from datetime import date, timedelta

from core_tools import dslib_backtest, forecast, rule_backtest as rb
from core_tools.schedule import progress_metrics

D0 = date(2024, 1, 1)
STATUS = date(2024, 1, 21)


def _snap(a_progress: float, a_end_actual: date, b_planned_start_day: int = 10,
          b_days: int = 10, extra_tail: bool = False) -> dslib_backtest.Snapshot:
    """A (in progress, 20 planned days) -> B (not started); optional parallel C sets the end."""
    a = forecast.SimTask("A", "concrete", D0, 20, actual_start=D0, progress=a_progress)
    b = forecast.SimTask("B", "fitout", D0 + timedelta(days=20), b_days)
    tasks = [a, b]
    if extra_tail:   # a long parallel task that drives the project end instead of A -> B
        tasks.append(forecast.SimTask("C", "mep", D0, 200, actual_start=D0, progress=10))
    finish = D0 + timedelta(days=20 + b_days)
    return dslib_backtest.Snapshot(
        project="P1", status_date=STATUS, fraction=0.5, tasks=tasks,
        edges=[("A", "B", "FS", 0)], planned_finish=finish, actual_finish=finish,
        project_start=D0, actual_ends={"A": a_end_actual, "B": finish, "C": finish})


def test_is_late_uses_a_tolerance():
    assert not rb.is_late(date(2024, 1, 12), date(2024, 1, 10), 30)   # 2 d on 30 d: within 10%
    assert rb.is_late(date(2024, 1, 15), date(2024, 1, 10), 30)


def test_confusion_counts():
    c = rb._confusion([True, True, False, False], [True, False, True, False])
    assert (c["tp"], c["fp"], c["fn"], c["tn"]) == (1, 1, 1, 1)
    assert c["precision"] == 0.5 and c["recall"] == 0.5 and c["alert_rate"] == 0.5


def test_progress_metrics_matches_velocity_projection():
    m = progress_metrics(D0, D0 + timedelta(days=20), D0, 50, STATUS)
    assert m["expected_pct"] == 100.0 and m["gap_pct"] == 50.0
    assert m["projected_end"] == STATUS + timedelta(days=20) and m["delay_days"] == 20


def test_slow_task_on_the_path_to_the_end_is_high_cascade():
    sn = _snap(a_progress=50, a_end_actual=D0 + timedelta(days=45))
    a = sn.tasks[0]
    planned_end = D0 + timedelta(days=20)
    assert rb.cascade_risk(sn, a, STATUS + timedelta(days=20), planned_end, ["B"]) == "HIGH"
    rows = rb.grade_snapshot(sn, {"concrete": 5, "all": 5})
    assert rows[0]["severity"] == "HIGH" and rows[0]["late"] and rows[0]["overdue"]


def test_slip_absorbed_by_float_is_not_high():
    sn = _snap(a_progress=50, a_end_actual=D0 + timedelta(days=45), extra_tail=True)
    a = sn.tasks[0]
    risk_ = rb.cascade_risk(sn, a, STATUS + timedelta(days=20), D0 + timedelta(days=20), ["B"])
    assert risk_ in ("LOW", "ABSORBED")


def test_on_plan_task_is_absorbed():
    sn = _snap(a_progress=100 * 20 / 20, a_end_actual=D0 + timedelta(days=20))
    a = sn.tasks[0]
    assert rb.cascade_risk(sn, a, D0 + timedelta(days=20), D0 + timedelta(days=20), ["B"]) == "ABSORBED"


def test_stale_tracking_rows_are_skipped():
    # The final record has A finished before the snapshot: the tracking sheet was stale.
    sn = _snap(a_progress=30, a_end_actual=STATUS - timedelta(days=1))
    assert rb.grade_snapshot(sn, {"all": 5}) == []
