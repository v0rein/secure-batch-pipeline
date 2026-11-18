import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("airflow", reason="DAG tests run inside the pipeline image")
from airflow.dag_processing.dagbag import DagBag  # noqa: E402

DAGS = Path(__file__).resolve().parents[2] / "dags"

def load(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    bag = DagBag(dag_folder=str(DAGS))
    assert not bag.import_errors, bag.import_errors
    return bag.dags.get("gharchive_daily")

def test_dag_imports_clean_with_expected_tasks(monkeypatch):
    dag = load(monkeypatch)
    assert dag is not None
    assert {t.task_id for t in dag.tasks} == {"ingest", "spark_clean", "dbt_build"}

def test_task_order(monkeypatch):
    dag = load(monkeypatch)
    assert dag.get_task("ingest").downstream_task_ids == {"spark_clean"}
    assert dag.get_task("spark_clean").downstream_task_ids == {"dbt_build"}
    assert dag.get_task("dbt_build").downstream_task_ids == set()

def test_backfill_runs_serially_in_order(monkeypatch):
    dag = load(monkeypatch)
    assert dag.max_active_runs == 1
    assert dag.catchup is True
    assert all(t.depends_on_past for t in dag.tasks)

def test_demo_window_is_one_day(monkeypatch):
    dag = load(monkeypatch, MODE="demo", DEMO_DATE="2026-01-15")
    assert dag.start_date == datetime(2026, 1, 15, tzinfo=timezone.utc)
    assert dag.end_date == datetime(2026, 1, 15, tzinfo=timezone.utc)

def test_full_window_is_seven_days(monkeypatch):
    dag = load(monkeypatch, MODE="full", DEMO_DATE="2026-01-15")
    assert dag.end_date == datetime(2026, 1, 21, tzinfo=timezone.utc)

def test_unknown_mode_rejected(monkeypatch):
    monkeypatch.setenv("MODE", "bogus")
    bag = DagBag(dag_folder=str(DAGS))
    assert bag.import_errors

def test_hours_per_mode():
    spec = importlib.util.spec_from_file_location("gh_dag", DAGS / "gharchive_daily.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.hours_for("demo") == range(0, 6)
    assert mod.hours_for("full") == range(0, 24)
