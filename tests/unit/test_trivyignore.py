import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_trivyignore import check  # noqa: E402

TODAY = date(2026, 11, 18)

def _file(tmp_path, text):
    p = tmp_path / ".trivyignore"
    p.write_text(text, encoding="utf-8")
    return str(p)

def _line(delta_days, cve="CVE-2026-0001", reason="no fix upstream"):
    return f"{cve}  # {reason}; expires={TODAY + timedelta(days=delta_days)}\n"

def test_valid_future_entry_passes(tmp_path):
    assert check(_file(tmp_path, _line(30)), TODAY) == []

def test_blank_lines_and_comments_ignored(tmp_path):
    assert check(_file(tmp_path, "# header\n\n   \n  # indented comment\n" + _line(1)), TODAY) == []

def test_empty_file_passes(tmp_path):
    assert check(_file(tmp_path, ""), TODAY) == []

def test_expired_entry_flagged(tmp_path):
    assert len(check(_file(tmp_path, _line(-1)), TODAY)) == 1

def test_expires_today_is_still_valid(tmp_path):
    assert check(_file(tmp_path, _line(0)), TODAY) == []

def test_ninety_days_ok_ninety_one_flagged(tmp_path):
    assert check(_file(tmp_path, _line(90)), TODAY) == []
    assert len(check(_file(tmp_path, _line(91)), TODAY)) == 1

@pytest.mark.parametrize("text", [
    "CVE-2026-0001\n",                                    # bare
    "CVE-2026-0001  # no expiry here\n",                  # reason only
    "CVE-2026-0001  # expires=2026-12-01\n",              # no reason (the comment is only the expiry)
    "CVE-2026-0001  # ; expires=2026-12-01\n",            # empty reason
    "CVE-2026-0001  # reason; expires=2026-13-45\n",      # impossible date
    "CVE-2026-0001  # reason; expires=18-11-2026\n",      # wrong format
    "CVE-2026-0001  # reason; expires=\n",                # empty date
    "CVE-2026-0001  # reason; expires=2026-12-01 junk\n",
    "not-a-cve  # reason; expires=2026-12-01\n",
    "CVE-2026-0001 CVE-2026-0002  # reason; expires=2026-12-01\n",  # two ids on one line
    "CVE-2026-0001  # reason; expires=2026-12-01; expires=2099-01-01\n",
])
def test_malformed_entries_flagged(tmp_path, text):
    assert len(check(_file(tmp_path, text), TODAY)) == 1

def test_other_id_styles_accepted(tmp_path):
    for i in ("GHSA-abcd-efgh-ijkl", "DS002", "AVD-DS-0002"):
        assert check(_file(tmp_path, _line(5, cve=i)), TODAY) == [], i

def test_offender_text_names_line_number(tmp_path):
    out = check(_file(tmp_path, "# c\n" + _line(5) + _line(-3, cve="CVE-2026-0002")), TODAY)
    assert len(out) == 1 and out[0].startswith("3:") and "CVE-2026-0002" in out[0]

def _cli(path):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "check_trivyignore.py"), str(path)],
                          capture_output=True, text=True)

def test_cli_exit_codes(tmp_path):
    ok = _cli(_file(tmp_path, "# nothing\n"))
    assert ok.returncode == 0
    bad = _cli(_file(tmp_path, "CVE-2026-0001\n"))
    assert bad.returncode == 1 and "CVE-2026-0001" in bad.stdout

def test_cli_missing_file_fails(tmp_path):
    assert _cli(tmp_path / "nope").returncode == 1

def test_committed_trivyignore_is_valid():
    # Independent of the real date, so an expiry passing does not turn `make test` and the `tests` job red: the CI
    # `trivyignore` job (scripts/check_trivyignore.py with today's date) is the expiry gate. Here "today" is the day
    # before the earliest expiry in the file, which still checks format, reasons and the 90-day spread.
    import re
    text = (ROOT / ".trivyignore").read_text(encoding="utf-8")
    dates = [date.fromisoformat(d) for d in re.findall(r"expires=(\d{4}-\d{2}-\d{2})", text)]
    assert dates
    assert check(str(ROOT / ".trivyignore"), min(dates) - timedelta(days=1)) == []
