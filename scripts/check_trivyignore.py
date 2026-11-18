#!/usr/bin/env python3
"""Fail on .trivyignore entries that lack a reason or expiry, are expired, or expire too far out.

Entry: `CVE-XXXX-YYYY  # reason; expires=YYYY-MM-DD`. Blank lines and `#` lines are ignored.
`expires == today` is still valid. Expiry is capped at MAX_DAYS ahead so an exception cannot be parked.
"""
import re
import sys
from datetime import date, datetime, timedelta

MAX_DAYS = 90
ENTRY = re.compile(r"^(?P<id>CVE-\d{4}-\d{4,}|GHSA(?:-[a-z0-9]{4}){3}|AVD-[A-Z]+-\d+|[A-Z]{2,4}\d{3,4})\s+#\s*(?P<reason>[^;]*?)\s*;\s*expires=(?P<date>\S*)$")

def check(path: str, today: date) -> list[str]:
    bad = []
    with open(path, encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            m = ENTRY.match(line)
            if not m or not m["reason"]:
                bad.append(f"{n}: expected 'ID  # reason; expires=YYYY-MM-DD': {line}")
                continue
            try:
                d = datetime.strptime(m["date"], "%Y-%m-%d").date()
            except ValueError:
                bad.append(f"{n}: malformed expiry {m['date']!r}: {line}")
                continue
            if d < today:
                bad.append(f"{n}: expired {d}: {line}")
            elif d > today + timedelta(days=MAX_DAYS):
                bad.append(f"{n}: expiry {d} is more than {MAX_DAYS} days away: {line}")
    return bad

if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else ".trivyignore"
    try:
        offenders = check(path, date.today())
    except OSError as e:
        print(f"cannot read {path}: {e}")
        sys.exit(1)
    print("\n".join(offenders))
    sys.exit(1 if offenders else 0)
