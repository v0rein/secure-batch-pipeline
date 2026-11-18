import re
from pathlib import Path

MAKEFILE = (Path(__file__).resolve().parents[2] / "Makefile").read_text()

def _prereqs(target):
    m = re.search(rf"^{target}:(.*)$", MAKEFILE, re.M)
    assert m, f"no {target} target"
    return m.group(1).split()

def test_demo_and_full_reset_state_first():
    # A succeeded run for DEMO_DATE is never re-run, so a mode switch must start from `down -v`.
    for t in ("demo", "full"):
        assert "down" in _prereqs(t)
    assert re.search(r"^down:\n\tdocker compose down -v$", MAKEFILE, re.M)

def test_env_recipe_is_atomic_and_generates_secrets():
    for k in ("AIRFLOW_FERNET_KEY", "AIRFLOW_API_SECRET", "AIRFLOW_JWT_SECRET", "AIRFLOW_ADMIN_PASSWORD"):
        assert k in MAKEFILE
    assert "mv $$t .env" in MAKEFILE

def test_make_test_runs_dashboard_stage_and_shows_skips():
    # The dashboard tests skip in the pipeline image; green there must not hide that they ran elsewhere.
    assert "test-dashboard" in _prereqs("test")
    assert re.search(r"^test-dashboard:\n\tdocker build --target test -f docker/dashboard/Dockerfile \.$", MAKEFILE, re.M)
    assert re.search(r"pytest tests/ -q -rs$", MAKEFILE, re.M)

def test_env_recipe_randomises_s3_and_postgres_credentials():
    # The fixed dev values in .env.example are public; the generated .env must not carry them.
    assert "grep -vE '^(S3_ACCESS_KEY|S3_SECRET_KEY|POSTGRES_PASSWORD)='" in MAKEFILE
    for k in ("S3_ACCESS_KEY", "S3_SECRET_KEY", "POSTGRES_PASSWORD"):
        assert re.search(rf'echo "{k}=', MAKEFILE), k
