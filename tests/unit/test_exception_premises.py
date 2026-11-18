"""Premises that .trivyignore reasons rely on. If one breaks, the matching exceptions are no longer justified."""
import ast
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

def _config_calls(src):
    """(key, value) of every `.config("key", "value")` call with two string constants, found in the parsed source."""
    out = []
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "config" and len(n.args) == 2 \
                and all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in n.args):
            out.append((n.args[0].value, n.args[1].value))
    return out

def test_spark_ui_is_disabled():
    # Parsed with ast, so a commented-out or string-embedded line does not count.
    calls = _config_calls((ROOT / "spark" / "clean.py").read_text(encoding="utf-8"))
    assert ("spark.ui.enabled", "false") in calls and not [c for c in calls if c[0] == "spark.ui.enabled" and c[1] != "false"], (
        "the jetty exceptions in .trivyignore (CVE-2026-2332, CVE-2026-10050) assume no Jetty server starts; "
        "spark.ui.enabled must stay false in spark/clean.py")

def test_the_ast_check_ignores_comments_and_strings():
    assert _config_calls('# .config("spark.ui.enabled", "false")\nx = \'.config("spark.ui.enabled", "false")\'\n') == []
    assert _config_calls('b.config("spark.ui.enabled", "true")') == [("spark.ui.enabled", "true")]
