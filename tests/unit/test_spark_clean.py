import json
import shutil
from pathlib import Path

import pytest
from pyspark.sql import SparkSession

from spark.clean import ContractViolation, clean, main

FIX = Path(__file__).parent.parent / "fixtures"


def ev(i, **over):
    e = {"id": str(i), "type": "PushEvent", "actor": {"id": i, "login": f"u{i}"},
         "repo": {"id": i, "name": f"o/r{i}"}, "public": True, "payload": {}, "org": {"id": 1},
         "created_at": "2026-01-01T00:00:00Z"}
    e.update(over)
    return e


@pytest.fixture(scope="session")
def spark():
    s = (SparkSession.builder.master("local[2]").appName("t")
         .config("spark.sql.shuffle.partitions", "2")
         .config("spark.ui.enabled", "false").getOrCreate())
    yield s
    s.stop()


@pytest.fixture
def dirs(tmp_path):
    (tmp_path / "in").mkdir()
    return tmp_path


def run(spark, d, lines, **kw):
    (d / "in" / "x.jsonl").write_text(
        "".join((l if isinstance(l, str) else json.dumps(l)) + "\n" for l in lines))
    return clean(spark, str(d / "in"), str(d / "out"), str(d / "q"), "2026-01-01", **kw)


def test_good_fixture_all_kept(spark, dirs):
    shutil.copy(FIX / "events_good.jsonl", dirs / "in")
    r = clean(spark, str(dirs / "in"), str(dirs / "out"), str(dirs / "q"), "2026-01-01")
    assert (r.good, r.rejected, r.extra_field_rows) == (10, 0, 0)
    assert spark.read.parquet(str(dirs / "out")).filter("dt = '2026-01-01'").count() == 10


def test_missing_required_field_quarantined(spark, dirs):
    r = run(spark, dirs, [ev(1), ev(2, repo={"id": 2})], max_reject_rate=1.0)
    assert (r.good, r.rejected) == (1, 1)
    q = spark.read.parquet(str(dirs / "q"))
    assert q.count() == 1 and q.columns[:2] == ["raw", "reason"]


def test_type_change_quarantined(spark, dirs):
    r = run(spark, dirs, [ev(1), ev(2, actor={"id": "abc", "login": "x"})], max_reject_rate=1.0)
    assert (r.good, r.rejected) == (1, 1)


def test_malformed_json_quarantined(spark, dirs):
    r = run(spark, dirs, [ev(1), "{not json"], max_reject_rate=1.0)
    assert (r.good, r.rejected) == (1, 1)


def test_bad_schema_fixture(spark, dirs):
    shutil.copy(FIX / "events_bad_schema.jsonl", dirs / "in")
    r = clean(spark, str(dirs / "in"), str(dirs / "out"), str(dirs / "q"), "2026-01-01",
              max_reject_rate=1.0)
    assert (r.good, r.rejected) == (1, 3)


def test_extra_fields_tolerated_and_counted(spark, dirs):
    r = run(spark, dirs, [ev(1), ev(2, brand_new="x")])
    assert (r.good, r.rejected, r.extra_field_rows) == (2, 0, 1)


def test_duplicate_event_id_deduped(spark, dirs):
    r = run(spark, dirs, [ev(1), ev(1)])
    assert (r.good, r.rejected) == (1, 0)


def test_reject_rate_boundary(spark, dirs):
    ok = [ev(i) for i in range(99)] + ["{bad"]
    assert run(spark, dirs, ok).rejected == 1
    bad = [ev(i) for i in range(98)] + ["{bad", "{bad2"]
    with pytest.raises(ContractViolation):
        run(spark, dirs, bad)


def test_rerun_same_dt_no_duplicates(spark, dirs):
    run(spark, dirs, [ev(1), ev(2)])
    run(spark, dirs, [ev(1), ev(2)])
    assert spark.read.parquet(str(dirs / "out")).count() == 2


def test_empty_input_zero_rows_no_crash(spark, dirs):
    r = run(spark, dirs, [])
    assert (r.good, r.rejected, r.extra_field_rows) == (0, 0, 0)


def n_rows(spark, path, dt="2026-01-01"):
    import os
    d = f"{path}/dt={dt}"
    return spark.read.parquet(d).count() if os.path.isdir(d) else 0


def test_known_keys_only_not_extra(spark, dirs):
    r = run(spark, dirs, [ev(1), ev(2)])
    assert r.extra_field_rows == 0


def test_rerun_clean_clears_stale_quarantine(spark, dirs):
    run(spark, dirs, [ev(1), "{bad"], max_reject_rate=1.0)
    assert n_rows(spark, str(dirs / "q")) == 1
    run(spark, dirs, [ev(1)])
    assert n_rows(spark, str(dirs / "q")) == 0


def test_rerun_empty_input_clears_curated(spark, dirs):
    run(spark, dirs, [ev(1), ev(2)])
    assert n_rows(spark, str(dirs / "out")) == 2
    run(spark, dirs, [])
    assert n_rows(spark, str(dirs / "out")) == 0


def test_rerun_all_rejected_clears_curated(spark, dirs):
    run(spark, dirs, [ev(1)])
    run(spark, dirs, ["{bad"], max_reject_rate=1.0)
    assert n_rows(spark, str(dirs / "out")) == 0


def test_contract_violation_keeps_previous_curated(spark, dirs):
    run(spark, dirs, [ev(1), ev(2)])
    with pytest.raises(ContractViolation):
        run(spark, dirs, [ev(3), "{bad", "{bad2"])
    assert n_rows(spark, str(dirs / "out")) == 2


@pytest.mark.parametrize("over", [
    {"actor": {"id": "123", "login": "x"}},
    {"repo": {"id": "123", "name": "o/r"}},
    {"public": "maybe"},
    {"public": "true"},
    {"id": 5},
])
def test_type_mismatch_quarantined(spark, dirs, over):
    r = run(spark, dirs, [ev(1), ev(2, **over)], max_reject_rate=1.0)
    assert (r.good, r.rejected) == (1, 1)
    assert "type_mismatch" in spark.read.parquet(str(dirs / "q")).first()["reason"]


def test_public_absent_kept(spark, dirs):
    e = ev(1)
    del e["public"]
    assert run(spark, dirs, [e]).good == 1


def test_cli_rejects_bad_dt():
    with pytest.raises(SystemExit) as x:
        main(["--dt", "2026-13-99", "--in", "a", "--out", "b", "--quarantine", "c"])
    assert x.value.code != 0
