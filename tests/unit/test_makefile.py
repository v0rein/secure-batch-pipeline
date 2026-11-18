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
