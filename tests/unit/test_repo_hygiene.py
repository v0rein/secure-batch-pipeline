from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP = {".git", ".superpowers", ".venv", "node_modules", ".terraform", "target"}
PATTERNS = ("*.sh", "Dockerfile*", "Makefile", "*.yml", "*.yaml", "entrypoint*")

def _scanned():
    seen = set()
    for pat in PATTERNS:
        for p in ROOT.rglob(pat):
            if p.is_file() and p not in seen and not SKIP & set(p.relative_to(ROOT).parts):
                seen.add(p)
                yield p

def test_shell_scripts_are_lf():
    files = list(_scanned())
    assert files, "no scanned files found (guard against vacuous pass)"
    bad = [str(p.relative_to(ROOT)) for p in files if b"\r\n" in p.read_bytes()]
    assert not bad, f"CRLF found in: {bad}"
