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


def _env(wh, **over):
    env = {**os.environ, "WAREHOUSE_PATH": str(wh / "w.duckdb"), "DBT_TARGET_PATH": str(wh / "target"),
           "DBT_LOG_PATH": str(wh / "logs"), "DUCKDB_TEMP_DIR": str(wh / "tmp"),
           "DBT_ENV_SECRET_S3_ACCESS_KEY": "test-key", "DBT_ENV_SECRET_S3_SECRET_KEY": "test-secret"}
    env.pop("S3_ENDPOINT_URL", None)
    env.update(over)
    return env


def build(wh, dt=None, quote=False, check=True, env=None, cmd="build", select=None, **extra):
    """dt is passed unquoted, exactly as the DAG does (dbt parses it as a YAML date); quote=True forces a string."""
    parts = [f"curated_path: {json.dumps(str(wh / 'curated'))}"]
    if dt is not None:
        parts.append(f"dt: {json.dumps(dt) if quote else dt}")
    parts += [f"{k}: {json.dumps(v)}" for k, v in extra.items()]
    argv = [DBT, cmd, "--project-dir", str(wh / "dbt"), "--profiles-dir", str(wh / "dbt"),
            "--vars", "{" + ", ".join(parts) + "}"]
    if select:
        argv += ["--select", select]
    r = subprocess.run(argv, env=_env(wh, **(env or {})), capture_output=True, text=True, cwd=wh)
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
    assert q(wh, "select * from activity_by_hour order by hour") == [[0, 2], [1, 2], [5, 1], [13, 1], [23, 1]]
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
    subprocess.run([PY, "-c", "import duckdb,sys;duckdb.connect(sys.argv[1]).execute(sys.argv[2])",
                    str(wh / "w.duckdb"), "delete from fact_events"], check=True)
    r = build(wh, "2026-01-01", cmd="test", select="row_count_sanity", check=False)
    assert r.returncode != 0 and "row_count_sanity" in r.stdout


def test_older_dt_rerun_is_snapshot_noop_but_replaces_fact(wh):
    build(wh, "2026-01-01")
    build(wh, "2026-01-02")
    # day 1 is re-delivered with an extra event that still carries the OLD name a/x
    write_partition(wh / "curated", "2026-01-01",
                    DAY1 + [("e8", "PushEvent", 1, "alice", 1, "a/x", "2026-01-01T02:00:00")])
    build(wh, "2026-01-01")
    assert q(wh, "select repo_name, is_current from dim_repo where repo_id = 1 order by valid_from") == [
        ["a/x", False], ["a/y", True]]
    assert q(wh, "select count(*) from dim_repo where repo_id = 1 and valid_to is null") == [[1]]
    assert q(wh, "select event_id from fact_events where dt = '2026-01-01' order by 1") == [
        [e] for e in ("e1", "e2", "e3", "e4", "e8")]
    assert q(wh, "select count(*) from fact_events where dt = '2026-01-02'") == [[len(DAY2)]]


def test_dt_is_required(wh):
    r = build(wh, check=False)
    assert r.returncode != 0 and "dt is required" in r.stdout
    assert not (wh / "w.duckdb").exists() or q(wh, "select count(*) from information_schema.tables "
                                                   "where table_name = 'fact_events'") == [[0]]


@pytest.mark.parametrize("bad", ["2026-01-01'; drop table x; --", "2026-13-01", "2026-02-30", "20260101",
                                 "2026-01-01\n", "2026-1-1", ""])
def test_malformed_dt_rejected(wh, bad):
    r = build(wh, bad, quote=True, check=False)
    assert r.returncode != 0 and "invalid dt" in r.stdout


def test_full_rebuild_is_explicit_opt_in(wh):
    build(wh, full_rebuild=True)
    assert q(wh, "select count(*) from fact_events") == [[len(DAY1) + len(DAY2)]]
    assert build(wh, "2026-01-01", full_rebuild=True, check=False).returncode != 0  # ambiguous: dt AND full


def test_full_rebuild_leaves_existing_snapshot_history_alone(wh):
    build(wh, "2026-01-01")
    build(wh, "2026-01-02")
    build(wh, full_rebuild=True)
    assert q(wh, "select repo_name, is_current from dim_repo where repo_id = 1 order by valid_from") == [
        ["a/x", False], ["a/y", True]]
    assert q(wh, "select count(*) from fact_events") == [[len(DAY1) + len(DAY2)]]


def test_missing_s3_credentials_fail_loudly(wh):
    for name in ("DBT_ENV_SECRET_S3_ACCESS_KEY", "DBT_ENV_SECRET_S3_SECRET_KEY"):
        e = _env(wh)
        e.pop(name)
        r = subprocess.run([DBT, "build", "--project-dir", str(wh / "dbt"), "--profiles-dir", str(wh / "dbt"),
                            "--vars", f"{{curated_path: {wh / 'curated'}, dt: 2026-01-01}}"],
                           env=e, capture_output=True, text=True, cwd=wh)
        assert r.returncode != 0 and name in (r.stdout + r.stderr), r.stdout[-1500:]


def test_empty_s3_access_key_fails_loudly(wh):
    r = build(wh, "2026-01-01", env={"DBT_ENV_SECRET_S3_ACCESS_KEY": ""}, check=False)
    assert r.returncode != 0 and "S3_ACCESS_KEY must be non-empty" in r.stdout, r.stdout[-1500:]

def _setting(wh, name, env=None):
    r = subprocess.run([DBT, "show", "--inline", f"select current_setting('{name}') as v",
                        "--project-dir", str(wh / "dbt"), "--profiles-dir", str(wh / "dbt"),
                        "--vars", f"{{curated_path: {wh / 'curated'}, dt: 2026-01-01}}", "--output", "json"],
                       env=_env(wh, **(env or {})), capture_output=True, text=True, cwd=wh)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-1000:]
    return r.stdout

def test_duckdb_memory_limit_is_set_below_the_container_cap_and_configurable(wh):
    # DuckDB's own default is 80% of the container limit and ignores the other processes in the scheduler
    # container; at 24M fact rows that got dbt_build OOM-killed on day 7 of the full run.
    assert "1.8 GiB" in _setting(wh, "memory_limit")  # the 2GB default (DuckDB prints it as 1.8 GiB)
    assert "953.6 MiB" in _setting(wh, "memory_limit", {"DUCKDB_MEMORY_LIMIT": "1000MB"})
