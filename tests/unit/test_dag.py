import importlib.util
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# Skip only on a host without Airflow (set HOST_RUN=1); inside the image a broken import must fail.
if os.environ.get("HOST_RUN") == "1":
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
    assert dag.schedule == "@daily"
    assert dag.max_active_runs == 1
    assert dag.catchup is True
    assert all(t.depends_on_past for t in dag.tasks)

def test_hung_task_cannot_block_forever(monkeypatch):
    dag = load(monkeypatch)
    assert dag.dagrun_timeout is not None
    assert all(t.execution_timeout is not None for t in dag.tasks)
    assert all(t.execution_timeout <= timedelta(hours=1) for t in dag.tasks)

def test_spark_clean_command(monkeypatch):
    cmd = load(monkeypatch).get_task("spark_clean").bash_command
    assert "python -m spark.clean" in cmd
    assert "--dt {{ ds }}" in cmd
    assert "--in s3a://raw/dt={{ ds }}/" in cmd
    assert "--out s3a://curated" in cmd
    assert "--quarantine s3a://quarantine" in cmd

def test_dbt_command(monkeypatch):
    cmd = load(monkeypatch).get_task("dbt_build").bash_command
    assert "dbt build" in cmd
    assert "--project-dir /opt/pipeline/dbt" in cmd
    assert "--profiles-dir /opt/pipeline/dbt" in cmd
    assert "--vars '{dt: {{ ds }}}'" in cmd

def test_demo_window_is_one_day(monkeypatch):
    dag = load(monkeypatch, MODE="demo", DEMO_DATE="2026-01-15")
    assert dag.start_date == datetime(2026, 1, 15, tzinfo=timezone.utc)
    assert dag.end_date == datetime(2026, 1, 15, tzinfo=timezone.utc)

def test_full_window_is_seven_days(monkeypatch):
    dag = load(monkeypatch, MODE="full", DEMO_DATE="2026-01-15")
    assert dag.end_date == datetime(2026, 1, 21, tzinfo=timezone.utc)

def test_unknown_mode_rejected(monkeypatch):
    monkeypatch.setenv("MODE", "bogus")
    assert DagBag(dag_folder=str(DAGS)).import_errors

def test_hours_per_mode():
    spec = importlib.util.spec_from_file_location("gh_dag", DAGS / "gharchive_daily.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.hours_for("demo") == range(0, 6)
    assert mod.hours_for("full") == range(0, 24)
