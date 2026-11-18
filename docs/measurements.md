# Measurements

Measured numbers for the pipeline, taken on one machine. They are results of single runs, not benchmarks. Conditions are stated per section. Cold image build time was never measured.

## Demo run (6 hours)

Conditions: Windows 11, 16 GB RAM, 20 logical CPUs, Docker Desktop VM with 7.6 GiB RAM, `MODE=demo`, `DEMO_DATE=2026-01-15` (a Thursday), hours 0 to 5, `SPARK_CORES=2`, SeaweedFS as S3. Runs A and B used `SPARK_DRIVER_MEMORY=4g` and no container memory limits (the first version of the stack). Run C uses the current defaults (2g heap, memory caps, no Spark cache). Images were already built (see below). Each run started from `docker compose down -v`:

| Step | Run A | Run B |
|---|---|---|
| Stack up (`up -d --build --wait`, images cached) | about 55 s | 56 s (to DAG unpaused) |
| `ingest` (6 files, 224.6 MB gzip) | 36.5 s | 24.4 s |
| `spark_clean` | 84.8 s | 79.3 s |
| `dbt_build` (41 nodes incl. tests, all pass) | 12.3 s | 11.3 s |
| DAG run total | 136 s | 125 s |
| Stack start to DAG success | not timed | 181 s |

Run C (current defaults, same date and hours): `ingest` 37.2 s, `spark_clean` 77.7 s, `dbt_build` 7.3 s, same counts, dbt PASS=41, and the warehouse fingerprint is identical to runs A and B.

The 15-minute target is met with a wide margin. Run A and B differ in ingest time because the network download varies.

| Count | Value |
|---|---|
| Rows read by `spark_clean` | 874,368 |
| Good (curated) | 874,353 |
| Rejected (quarantine) | 15 (0.0017%) |
| `fact_events` | 874,353 (all event ids distinct) |
| `dim_repo` | 303,310 (all current; one dated run, so no history yet) |
| `dim_actor` | 181,011 |
| `dim_event_type` | 16 |
| Curated parquet | 36.9 MB (two files, 36,930,187 bytes) |

Memory (`docker stats`, 5 s samples, MiB): the scheduler container, which runs Spark and dbt, peaked at 5,570 MiB (A), 5,765 MiB (B) and 3,324 MiB (C). All containers together peaked at 6,495 MiB (A), 6,646 MiB (B) and 4,960 MiB (C), of the 7.6 GiB (7,782 MiB) VM.

Image build time is not part of these numbers: the images were cached when measured. A cold build was not measured in this task.

### Why 6 hours and this date

HEAD requests on GH Archive (compressed size of all 24 files of a day):

| Date | Day size | Hours 0-5 |
|---|---|---|
| 2026-01-15 (chosen) | 918 MB | 225 MB |
| 2026-01-14 | 953 MB | 239 MB |
| 2026-02-18 | 954 MB | 251 MB |
| 2026-03-18 | 784 MB | 233 MB |
| 2026-06-17 | 535 MB | 146 MB |
| 2026-09-16 | 833 MB | 271 MB |
| 2026-11-10 to 2026-11-17 | not summed; hours 0, 6, 12 and 18 sampled: 2.4 to 7.0 MB per file | |

Volume varies a lot by date (the sampled November files are 2.4 to 7.0 MB each against 34 to 39 MB for the same hours in January, so roughly 5 to 16 times smaller), so the demo date is fixed in `.env.example` rather than computed. January 2026 days are within 4% of each other (all seven days of the full run are 815 to 934 MB); 2026-01-15 was already verified end to end, so it stays.

### One full 24-hour day (measured)

The same date, all 24 files, run by hand inside the scheduler container (the same commands the DAG tasks run) with the current defaults (`SPARK_DRIVER_MEMORY=2g`, `SPARK_CORES=2`, scheduler capped at 4 GiB), on the 7.6 GiB Docker VM:

| Step | Result |
|---|---|
| Download 24 files, 918.4 MB gzip (`ingest`) | 79 to 87 s in earlier attempts (the last run found the files already in S3) |
| `spark_clean` | 255 s; 3,419,124 rows read, 3,419,047 good, 75 rejected (0.0022%), 2 duplicate ids dropped |
| `dbt build` | 9 s, PASS=41 |
| Curated Parquet | 163.1 MB in 5 files |
| `fact_events` | 3,419,047 rows, all ids distinct |
| `dim_actor` / `dim_repo` | 615,980 / 840,063 (see the note below) |
| Peak memory (`docker stats`, 7 s samples) | scheduler container 3,418 MiB, then 3,695 MiB on a repeat run, of its 4 GiB (4,096 MiB) cap, so about 10 to 17% headroom; the cgroup `memory.peak` was 3.74 GB (it includes page cache). All containers 4,929 MiB, then 5,102 MiB, of 7.6 GiB |

So one day is about 3.4 million events and about 6 minutes end to end (about 80 s download plus 255 to 282 s for `spark_clean` plus 9 to 10 s for dbt), and it fits on an 8 GB Docker VM with the caps. Hours 0 to 5 alone are 0.87 million rows, which is the demo; the "millions of rows per run" in the spec is reached by `MODE=full` (3.4 million per day), not by `make demo`.

In an earlier test, hours 0 to 5 and then the full day were loaded into the same date, and `dim_repo` had 323 more rows than distinct repos (840,386 against 840,063), which fits a rename after hour 5 opening a second version. That stack was torn down before the rows were inspected. On a fresh stack with only the 24-hour load, `dim_repo` has 840,063 rows, 840,063 distinct repos and 840,063 current rows, so a normal single run adds no extra versions.

What went wrong before the fix (the dashboard was capped at 256 MiB in the first version of the caps; it hit that cap during ad-hoc `count(distinct)` scans run inside it, and a dashboard-only measurement showed 77 MiB idle and 208 MiB peak over 20 page loads, so the cap is now 384m): the first full-day `spark_clean` (4 GB heap, no container caps, and it cached the whole parsed frame) crashed the Docker engine twice. After the change, a first attempt on this VM was killed by the 4 GiB container cap (`oom_kill` in the cgroup events) and the engine stayed up; two Spark jobs had been started in that container at once by mistake, which is the probable cause, but it was not proven. The clean single run above is the second attempt. Changes: per-container `mem_limit` equal to `memswap_limit`, no `cache()` of the parsed frame (the input is parsed three times instead), `spark.driver.maxResultSize=256m`, bounded direct memory and `-XX:+ExitOnOutOfMemoryError`.

### Spark UDF share

`spark.contract.type_mismatches` is a Python UDF. Measured on the same six files in the running stack (before the cache was removed): 61.5 s with the UDF, 61.6 s with the UDF replaced by a null literal. At this volume the UDF is not the cost. The rest is likely gzip decompression (each `.gz` is a single task), two `from_json` passes and the parquet write; that split was not profiled. A native-expression replacement is not justified by these numbers.

## Idempotence evidence

Re-running the same date (`airflow tasks clear gharchive_daily -s 2026-01-15 -e 2026-01-15`) on SeaweedFS, twice, in two separate stack lifetimes:

- `ingest` finished in 1 to 2 s: `head_object` found all six keys and skipped the download.
- `spark_clean` overwrote the existing `dt=2026-01-15` prefix through S3A: same three objects in `curated` and in `quarantine`, new modification times, same counts (good 874,353, rejected 15).
- `dbt_build` passed 41 of 41 again.
- Limit: rerunning the same `dt` with different, larger input (for example a late-arriving hour) can change which name wins for a repo and open a new SCD2 version. The pipeline avoids this because `make demo` and `make full` start from `down -v` and each date runs once.
- A fingerprint taken before and after (row counts, distinct ids, and a hash sum over `fact_events` and `dim_repo_snapshot`, plus the mart sums) was identical: no duplicate events, no new `dim_repo` history rows.

## Full run (measured)

Command: `make full` (run as its recipe commands: `down -v`, `MODE=full docker compose up -d --build --wait`, unpause). Seven daily DAG runs, 2026-01-15 to 2026-01-21 (Thursday to Wednesday), 24 hourly files each, run serially (`max_active_runs=1`, `depends_on_past`) in the Airflow containers with the defaults in `.env.example`: 2g Spark heap, 2 cores, scheduler capped at 4 GiB. Machine: Windows 11, 16 GB RAM, Docker VM 7.6 GiB. All 168 files exist (HEAD requests); 6.24 GB compressed in total.

| Day | Files (MB gzip) | Rows read | Good | Rejected | `ingest` | `spark_clean` | `dbt_build` |
|---|---|---|---|---|---|---|---|
| 01-15 Thu | 918 | 3,419,124 | 3,419,047 | 75 | 83 s | 282 s | 10 s |
| 01-16 Fri | 934 | 3,583,858 | 3,583,772 | 86 | 90 s | 270 s | 11 s |
| 01-17 Sat | 815 | 3,579,582 | 3,579,496 | 86 | 74 s | 266 s | 14 s |
| 01-18 Sun | 834 | 3,544,554 | 3,544,460 | 94 | 124 s | 275 s | 15 s |
| 01-19 Mon | 917 | 3,555,867 | 3,555,802 | 65 | 132 s | 323 s | 19 s |
| 01-20 Tue | 917 | 3,513,035 | 3,512,840 | 72 | 71 s | 315 s | 18 s |
| 01-21 Wed | 898 | 3,431,256 | 3,431,164 | 92 | 73 s | 263 s | 23 s (after the fix below) |
| Total | 6,235 | 24,627,276 | 24,626,581 | 570 | | | |

The per-day sizes add up to 6,233 MB because each is rounded; 6,235 MB (6.24 GB) is the total of the unrounded sizes. The day-15 `spark_clean` time is 282 s in the DAG run here and 255 s in the by-hand run of the same day in the section above: same code and data, different run, so expect a spread of about 10%.

Per day: 3.4 to 3.6 million events, so `MODE=full` is the mode that reaches "millions of rows per run" (about 24.6 million in total); `make demo` loads 0.87 million. Rejected rows are 0.0023% of the total; no day came near the 1% limit. Days 15 and 20 also dropped 2 and 123 duplicate event ids. dbt passed 41 of 41 nodes on every day.

Wall time: the DAG was unpaused at 04:50:21 UTC. Days 1 to 6 finished at 05:30:35 (40 min 14 s, about 6.7 min a day). Day 7 ran through spark_clean by 05:36:12 and then its `dbt_build` was killed twice (see below); after the fix the rerun of that one task finished at 05:44:42. So the whole run took 54 min 21 s from unpause, including the failure and its diagnosis. Without the failure it would have been about 46 min (estimate: day 7's dbt takes 23 s). Image builds are not included. The `ingest` step is network-bound and varied from 71 to 132 s.

Warehouse after 7 days: `fact_events` 24,626,581 rows (all event ids distinct, per-day counts equal the Spark good counts), `dim_actor` 2,297,852, `dim_event_type` 16, `dim_repo` 3,321,460 rows for 3,310,721 repos (3,310,721 current), `warehouse.duckdb` 973 MB, SeaweedFS volume 6.9 GB (raw gzip, curated Parquet and quarantine).

### What failed, and the fix

On day 7 `dbt_build` was killed with exit code -9 on both tries, at the same model (`top_repos`, node 37 of 40). Cause: DuckDB's default memory limit is 80% of the container limit (3.1 GiB of the 4 GiB scheduler cap) and does not account for the Airflow processes sharing that container, so at 24.6 million fact rows it hit the cap and the kernel killed it (cgroup `oom_kill` went from 2 to 3 when it was reproduced by hand, exit 137). Days 1 to 6 passed because the tables were smaller. The same query with `memory_limit=1GB` ran in 1.8 s using 1.8 GiB of the container. The fix: `dbt/profiles.yml` sets `memory_limit` from `DUCKDB_MEMORY_LIMIT` (default 2GB) and compose points `DUCKDB_TEMP_DIR` at the warehouse volume instead of the tmpfs `/tmp`, which counts as container memory. A unit test covers the setting. Only the failed task was cleared and rerun by the DAG: `dbt_build` took 23 s and passed 41 of 41 with no OOM. Spark never failed.

### Memory

`docker stats` every 10 s over the 60-minute window (299 samples; includes the OOM episode), peak MiB: scheduler 3,956 of its 4,096 cap (Spark phases reached about 3.8 GiB); SeaweedFS 1,482 of 1,536; dag-processor 342 of 512; webserver 291 of 512; dashboard 188 of 384 (148 MiB over 20 page loads on the 7-day warehouse); Postgres 64 of 192. All containers together peaked at 5,939 MiB of the 7.6 GiB VM. No container was OOM-killed except the failed dbt process inside the scheduler on day 7. Two caveats: SeaweedFS and the dashboard report cgroup usage that includes reclaimable file cache (SeaweedFS `memory.peak` 1.54 GiB with it reached its memory limit 79,207 times and was reclaimed, never killed; the dashboard's cache is file pages of the 973 MB warehouse, which was not confirmed further), so their headroom is thinner than the `docker stats` figures suggest; and the scheduler headroom is thin. Precisely: the 3,956 MiB peak (of 4,096, 140 MiB or about 3% free) happened in the window that includes the day-7 `dbt_build` OOM episode, so it is not a Spark number; the Spark phases alone reached about 3.8 GiB (about 5% free). The memory of the post-fix rerun of that dbt task (DuckDB capped at 2 GB) was not captured, so the peak after the fix is unmeasured. A bigger VM and a higher `SCHEDULER_MEM_LIMIT` is the safe way to go further.

### SCD2 result

`dim_repo` shows rename history across the 7 days on the first attribute, `repo_name`, so no other attribute was needed: 10,523 repos (0.32%) have more than one version. 3,300,198 repos have 1 version, 10,312 have 2, 206 have 3 and 5 have 4. Illustrative renames (names changed; the real repositories are not listed): `owner-a/dotfiles` to `owner-a/.dotfiles`; `owner-b/project` to `owner-b/project-renamed`; `owner-c/app` to `org-c/app` (a move to another owner). A repo only gets a new version if it shows up in a later day with a different name, and `valid_from` is the wall-clock time of the dbt run (see above), not event time.

### Out-of-order protection

After the 7 days, only `dbt_build` of 2026-01-17 (day 3) was cleared and rerun by the DAG (15 s, PASS=41). Before and after were identical: `fact_events` total 24,626,581 and the dt=2026-01-17 slice 3,579,496 rows (same hash sums, so `fact_events` for that date was replaced with identical content), `dim_repo_snapshot` and `dim_repo` 3,321,460 rows with the same hash sum and 10,523 multi-version repos, marts unchanged. The snapshot guard left history alone as designed.

### Dashboard on the full warehouse

20 page loads with the 7-day warehouse all rendered the 3 charts. The marts hold 7 days (2026-01-15 to 2026-01-21), 112 rows in `events_by_type_day`, 100 top repos and 24 hours. The dashboard container peaked at 148 MiB (`docker stats`) and was never OOM-killed under its 384m cap.

## Known limitations (accepted for Phase 1)

- Overwriting a partition on S3 is not atomic: Spark deletes the `dt=` prefix and then writes it, so a crash in between leaves the partition empty until the task is rerun.
- The scheduler container has about 5 to 10% memory headroom at its Spark peak (see Memory above); a bigger Docker VM and `SCHEDULER_MEM_LIMIT` are the way to go further.
- The Terraform plan role is best-effort and cannot use `use_lockfile` (see `terraform/README.md`).
- The dbt profile sets no `max_temp_directory_size` for DuckDB spill.
- `dropDuplicates` keeps an arbitrary row among rows with the same event id.
- `dim_actor` and `dim_event_type` scan all partitions on every run.
- dbt source freshness is defined in `dbt/models/schema.yml` but not run by the DAG or CI.
- The Airflow constraints file is fetched from `raw.githubusercontent.com` at build time (mutable, not hash-checked; the added jars are).
- `psycopg2-binary` bundles libpq and OpenSSL that Trivy cannot see.
- The Trivy and Syft steps in CI mount `docker.sock`; `.trivyignore` IDs are global; `apt-get upgrade` makes image builds non-reproducible (see `SECURITY.md`).
