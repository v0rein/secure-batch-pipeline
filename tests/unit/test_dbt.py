import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.fixtures.make_curated import DAY1, DAY2, write_partition

ROOT = Path(__file__).resolve().parents[2]
DBT = "/opt/dbt-venv/bin/dbt"
PY = "/opt/dbt-venv/bin/python"

pytestmark = pytest.mark.skipif(not Path(DBT).exists(), reason="dbt venv only exists in the pipeline image")


@pytest.fixture
def wh(tmp_path):
    """Isolated project copy, curated fixtures and warehouse per test."""
    shutil.copytree(ROOT / "dbt", tmp_path / "dbt")
    shutil.copytree(ROOT / "tests/fixtures/curated", tmp_path / "curated")
    return tmp_path


def build(wh, dt=None, check=True):
    env = {**os.environ, "WAREHOUSE_PATH": str(wh / "w.duckdb"), "DBT_TARGET_PATH": str(wh / "target"),
           "DBT_LOG_PATH": str(wh / "logs"), "DUCKDB_TEMP_DIR": str(wh / "tmp")}
    vars_ = {"curated_path": str(wh / "curated")}
    cmd = [DBT, "build", "--project-dir", str(wh / "dbt"), "--profiles-dir", str(wh / "dbt")]
    if dt:
        # exactly how the DAG passes it: unquoted, so dbt parses it as a YAML date
        cmd += ["--vars", f"{{curated_path: {vars_['curated_path']}, dt: {dt}}}"]
    else:
        cmd += ["--vars", json.dumps(vars_)]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, cwd=wh)
    if check:
        assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    return r


def q(wh, sql):
    code = ("import duckdb,sys,json;c=duckdb.connect(sys.argv[1],read_only=True);"
            "print(json.dumps(c.execute(sys.argv[2]).fetchall(),default=str))")
    r = subprocess.run([PY, "-c", code, str(wh / "w.duckdb"), sql], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_build_passes_on_fixture(wh):
    build(wh, "2026-01-01")
    r2 = build(wh, "2026-01-02")
    # every dbt test ran (not skipped by a bare `dbt build` having nothing to test)
    assert "PASS=" in r2.stdout and "ERROR=0" in r2.stdout
    assert q(wh, "select count(*) from fact_events") == [[len(DAY1) + len(DAY2)]]
    assert q(wh, "select * from events_by_type_day where dt = '2026-01-01' order by event_type") == [
        ["2026-01-01", "ForkEvent", 1], ["2026-01-01", "PushEvent", 2], ["2026-01-01", "WatchEvent", 1]]
    assert q(wh, "select * from activity_by_hour order by hour")[0] == [0, 2]
    assert q(wh, "select * from top_repos order by n desc, repo_name limit 1") == [["a/y", 3]] or \
        q(wh, "select * from top_repos order by n desc, repo_name limit 1") == [["b/z", 3]]


def test_rerun_same_dt_no_duplicates(wh):
    build(wh, "2026-01-01")
    build(wh, "2026-01-02")
    before = q(wh, "select count(*) from fact_events")
    snap_before = q(wh, "select count(*) from dim_repo_snapshot")
    build(wh, "2026-01-02")
    build(wh, "2026-01-02")
    assert q(wh, "select count(*) from fact_events") == before == [[len(DAY1) + len(DAY2)]]
    assert q(wh, "select count(*) from dim_repo_snapshot") == snap_before


def test_scd2_repo_rename(wh):
    build(wh, "2026-01-01")
    assert q(wh, "select repo_name, valid_to is null from dim_repo where repo_id = 1") == [["a/x", True]]
    build(wh, "2026-01-02")
    rows = q(wh, "select repo_name, is_current from dim_repo where repo_id = 1 order by valid_from")
    assert rows == [["a/x", False], ["a/y", True]]
    assert q(wh, "select count(*) from dim_repo where repo_id = 1 and valid_to is null") == [[1]]
    # rebuilding the day that holds the rename adds no history
    build(wh, "2026-01-02")
    assert q(wh, "select count(*) from dim_repo where repo_id = 1") == [[2]]


def test_empty_partition_does_not_fail(wh):
    build(wh, "2026-01-01")
    write_partition(wh / "curated", "2026-01-03", [])
    build(wh, "2026-01-03")
    assert q(wh, "select count(*) from fact_events where dt = '2026-01-03'") == [[0]]
    assert q(wh, "select count(*) from fact_events") == [[len(DAY1)]]


def test_rerun_with_partition_now_empty_removes_stale_rows(wh):
    build(wh, "2026-01-01")
    build(wh, "2026-01-02")
    write_partition(wh / "curated", "2026-01-02", [])
    build(wh, "2026-01-02")
    assert q(wh, "select count(*) from fact_events where dt = '2026-01-02'") == [[0]]


def test_unknown_event_type_loads_and_keeps_relationships(wh):
    write_partition(wh / "curated", "2026-01-03",
                    [("e9", "BrandNewEvent", 9, "zed", 9, "z/z", "2026-01-03T00:00:00")])
    r = build(wh, "2026-01-03")  # accepted_values is warn-only; relationships must still pass
    assert "WARN" in r.stdout
    assert ["BrandNewEvent"] in q(wh, "select event_type from dim_event_type")
    assert q(wh, "select count(*) from fact_events") == [[1]]


def test_row_count_sanity_fails_when_fact_empty(wh):
    build(wh, "2026-01-01")
    env = {**os.environ, "WAREHOUSE_PATH": str(wh / "w.duckdb"), "DBT_TARGET_PATH": str(wh / "target"),
           "DBT_LOG_PATH": str(wh / "logs"), "DUCKDB_TEMP_DIR": str(wh / "tmp")}
    sql = "delete from fact_events"
    subprocess.run([PY, "-c", "import duckdb,sys;duckdb.connect(sys.argv[1]).execute(sys.argv[2])",
                    str(wh / "w.duckdb"), sql], check=True)
    r = subprocess.run([DBT, "test", "--select", "row_count_sanity", "--project-dir", str(wh / "dbt"),
                        "--profiles-dir", str(wh / "dbt"), "--vars",
                        f"{{curated_path: {wh / 'curated'}, dt: 2026-01-01}}"],
                       env=env, capture_output=True, text=True, cwd=wh)
    assert r.returncode != 0 and "row_count_sanity" in r.stdout
