"""Premises that .trivyignore reasons rely on. If one breaks, the matching exceptions are no longer justified."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

def test_postgres_runs_as_uid_70_without_added_capabilities():
    pg = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["postgres"]
    assert pg.get("user") == "70:70", (
        "the 26 gosu entries in .trivyignore (Go stdlib CVEs) rely on the postgres container never running as root, "
        "so the entrypoint never calls gosu; remove those entries or restore user 70:70")
    assert "cap_add" not in pg, "the gosu .trivyignore entries assume postgres needs no added capabilities"
    assert pg.get("cap_drop") == ["ALL"]

def test_spark_ui_is_disabled():
    src = (ROOT / "spark" / "clean.py").read_text(encoding="utf-8")
    assert '.config("spark.ui.enabled", "false")' in src, (
        "the jetty exceptions in .trivyignore (CVE-2026-2332, CVE-2026-10050) assume no Jetty server starts; "
        "spark.ui.enabled must stay false in spark/clean.py")
