import os

import pytest

# The dashboard image (docker/dashboard/Dockerfile, target `test`) sets DASHBOARD_STRICT=1: there a broken
# import must fail, never skip. Elsewhere (the Airflow pipeline image has no duckdb) the file skips, with a
# reason shown by `-rs` in `make test`; `make test-dashboard` is what really runs it.
if os.environ.get("DASHBOARD_STRICT") != "1":
    pytest.importorskip("duckdb", reason="duckdb not installed: run `make test-dashboard`")
    pytest.importorskip("pandas", reason="pandas not installed: run `make test-dashboard`")
import duckdb  # noqa: E402

from dashboard import queries  # noqa: E402


def _make(path, rows=True):
    con = duckdb.connect(str(path))
    con.execute("create table events_by_type_day (dt date, event_type varchar, n bigint)")
    con.execute("create table top_repos (repo_name varchar, n bigint)")
    con.execute("create table activity_by_hour (hour integer, n bigint)")
    if rows:
        con.execute("""insert into events_by_type_day values
            ('2026-01-16','PushEvent',5), ('2026-01-15','WatchEvent',2), ('2026-01-15','PushEvent',7)""")
        con.execute("insert into top_repos values ('b/b',3), ('a/a',3), ('c/c',9), ('d/d',1)")
        con.execute("insert into activity_by_hour values (5,1), (0,4), (2,3)")
    con.close()


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "w.duckdb"
    _make(p)
    con = queries.connect(str(p))
    yield con
    con.close()


@pytest.fixture
def empty_db(tmp_path):
    p = tmp_path / "e.duckdb"
    _make(p, rows=False)
    con = queries.connect(str(p))
    yield con
    con.close()


def test_events_by_type_columns_and_order(db):
    df = queries.events_by_type(db)
    assert list(df.columns) == ["dt", "event_type", "n"]
    assert list(zip(df.event_type, df.n)) == [("PushEvent", 7), ("WatchEvent", 2), ("PushEvent", 5)]


def test_top_repos_order_and_limit(db):
    df = queries.top_repos(db)
    assert list(df.columns) == ["repo_name", "n"]
    assert list(df.repo_name) == ["c/c", "a/a", "b/b", "d/d"]
    assert list(queries.top_repos(db, limit=2).repo_name) == ["c/c", "a/a"]


def test_activity_by_hour_order(db):
    df = queries.activity_by_hour(db)
    assert list(df.columns) == ["hour", "n"]
    assert list(df.hour) == [0, 2, 5]


@pytest.mark.parametrize("fn,cols", [
    (queries.events_by_type, ["dt", "event_type", "n"]),
    (queries.top_repos, ["repo_name", "n"]),
    (queries.activity_by_hour, ["hour", "n"]),
])
def test_empty_tables_give_empty_frames(empty_db, fn, cols):
    df = fn(empty_db)
    assert df.empty and list(df.columns) == cols


def test_connect_is_read_only(tmp_path):
    p = tmp_path / "w.duckdb"
    _make(p)
    con = queries.connect(str(p))
    with pytest.raises(duckdb.Error):
        con.execute("create table x (a int)")
    con.close()
