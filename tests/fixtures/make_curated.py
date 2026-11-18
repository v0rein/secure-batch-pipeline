"""Writes the tiny curated-Parquet fixtures (same flat columns as spark/clean.py output).

Needs only pyarrow (already in the pipeline image via Airflow). Regenerate: python tests/fixtures/make_curated.py
`dt` is the hive directory name, not a column, exactly as spark/clean.py writes it.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

SCHEMA = pa.schema([
    ("id", pa.string()), ("type", pa.string()),
    ("actor_id", pa.int64()), ("actor_login", pa.string()),
    ("repo_id", pa.int64()), ("repo_name", pa.string()),
    ("public", pa.bool_()), ("created_at", pa.timestamp("us", tz="UTC")),
])

def write_partition(root, dt, rows):
    """rows: (id, type, actor_id, actor_login, repo_id, repo_name, 'YYYY-MM-DDTHH:MM:SS'). Empty rows = empty partition."""
    d = Path(root) / f"dt={dt}"
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob("*.parquet"):
        old.unlink()
    cols = list(zip(*rows)) or [()] * 7
    t = pa.table({
        "id": cols[0], "type": cols[1], "actor_id": cols[2], "actor_login": cols[3],
        "repo_id": cols[4], "repo_name": cols[5], "public": [True] * len(rows),
        "created_at": [datetime.fromisoformat(c).replace(tzinfo=timezone.utc) for c in cols[6]],
    }, schema=SCHEMA)
    pq.write_table(t, d / "part-0.parquet")

DAY1 = [
    ("e1", "PushEvent", 1, "alice", 1, "a/x", "2026-01-01T00:10:00"),
    ("e2", "WatchEvent", 2, "bob", 1, "a/x", "2026-01-01T00:40:00"),
    ("e3", "PushEvent", 2, "bob", 2, "b/z", "2026-01-01T05:00:00"),
    ("e4", "ForkEvent", 3, "carol", 2, "b/z", "2026-01-01T23:59:00"),
]
# repo 1 renamed a/x -> a/y; repo 3 is new
DAY2 = [
    ("e5", "PushEvent", 1, "alice", 1, "a/y", "2026-01-02T01:00:00"),
    ("e6", "IssuesEvent", 4, "dave", 3, "c/w", "2026-01-02T01:30:00"),
    ("e7", "PushEvent", 2, "bob", 2, "b/z", "2026-01-02T13:00:00"),
]

if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "curated"
    write_partition(out, "2026-01-01", DAY1)
    write_partition(out, "2026-01-02", DAY2)
