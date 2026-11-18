# secure-batch-pipeline

A batch data pipeline that runs on one laptop with one command: GH Archive hourly event files go through Airflow, Spark and dbt (DuckDB) into a star schema with an SCD2 dimension, and a Streamlit dashboard reads the marts. Everything runs in hardened containers (read-only root FS, capabilities dropped with two documented exceptions (SeaweedFS and Postgres need a few to start), memory-capped, ports bound to 127.0.0.1). Phase 1 is fully local; the AWS side (Terraform, OIDC) is written later and not applied. See [Pending AWS](#pending-aws-phase-2).

Security CI gates and the vulnerability policy: see `SECURITY.md` (written in a later task).

## Prerequisites

- Docker with Compose v2. Give the Docker VM at least 8 GB RAM (the demo peaked at about 4.8 GiB across all containers; see [measured numbers](#measured-demo-numbers)).
- Disk: `docker images` lists about 5.3 GB (pipeline), 0.9 GB (dashboard), 1.1 GB (SeaweedFS) and 0.4 GB (Postgres); shared layers are stored once, so allow up to about 8 GB (estimate). The demo data is 0.22 GB of downloads and 0.04 GB of Parquet.
- `make` to use the Makefile. Windows has no `make` by default: `choco install make` or `scoop install make`. Without it, run the commands under [Without make](#without-make).
- Internet for the first run (GH Archive downloads, image pulls).

## Quick start

```
make demo
```

`make demo` creates `.env` (copy of `.env.example` plus random per-clone secrets), resets all volumes, builds the images, starts the stack, and unpauses the DAG. The DAG run for the demo date then takes about two minutes.

| What | URL |
|---|---|
| Airflow | http://127.0.0.1:8080 (user `admin`, password is `AIRFLOW_ADMIN_PASSWORD` in `.env`) |
| Dashboard | http://127.0.0.1:8501 |
| S3 emulator API | http://127.0.0.1:8333 (keys in `.env`) |

Watch progress: `docker compose logs -f airflow-scheduler`. When the DAG run for 2026-01-15 (run id `scheduled__2026-01-15T00:00:00+00:00`) is green, the dashboard shows three charts: events by type per day (one day, 16 event types, PushEvent 588,910 of 874,353 = 67%), top 20 repos, and events per hour UTC for hours 0 to 5 (roughly flat at 142k to 149k).

Stop and delete everything: `make down`.

### Without make

Easiest: install make (above). Otherwise, in PowerShell from the repo root; this does what the Makefile's `.env` rule and `demo` target do.

```powershell
function New-Secret { $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); [Convert]::ToBase64String($b) }
if (-not (Test-Path .env)) {
  $fernet = (New-Secret).Replace('+','-').Replace('/','_')   # urlsafe base64, 32 bytes
  $admin  = (New-Secret).Replace('=','').Replace('+','').Replace('/','')
  (Get-Content .env.example) + "AIRFLOW_FERNET_KEY=$fernet", "AIRFLOW_API_SECRET=$(New-Secret)",
    "AIRFLOW_JWT_SECRET=$(New-Secret)", "AIRFLOW_ADMIN_PASSWORD=$admin" | Set-Content -Encoding ascii .env
}
docker compose down -v
docker compose up -d --build --wait      # MODE=demo comes from .env
# The scheduler is healthy before the DAG is parsed, so unpause can fail at first: retry until it prints the DAG.
1..30 | ForEach-Object { docker compose exec -T airflow-scheduler airflow dags unpause gharchive_daily; if ($LASTEXITCODE -eq 0) { break }; Start-Sleep 2 }
if ($LASTEXITCODE -ne 0) { Write-Error 'gharchive_daily was not parsed in time' }
```

On Linux or macOS, `make .env` runs the same `.env` rule.

## Measured demo numbers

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

Volume varies a lot by date (the sampled November files are 2.4 to 7.0 MB each against 34 to 39 MB for the same hours in January, so roughly 5 to 16 times smaller), so the demo date is fixed in `.env.example` rather than computed. January 2026 days are within 4% of each other; 2026-01-15 was already verified end to end, so it stays.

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

In an earlier test I loaded hours 0 to 5 and then the full day into the same date, and `dim_repo` had 323 more rows than distinct repos (840,386 against 840,063), which fits a rename after hour 5 opening a second version. That stack was torn down, so I did not look at the rows. On a fresh stack with only the 24-hour load, `dim_repo` has 840,063 rows, 840,063 distinct repos and 840,063 current rows, so a normal single run adds no extra versions.

What went wrong before the fix (the dashboard was capped at 256 MiB in the first version of the caps; it hit that cap during ad-hoc `count(distinct)` scans I ran inside it, and a dashboard-only measurement showed 77 MiB idle and 208 MiB peak over 20 page loads, so the cap is now 384m): the first full-day `spark_clean` (4 GB heap, no container caps, and it cached the whole parsed frame) crashed the Docker engine twice. After the change, a first attempt on this VM was killed by the 4 GiB container cap (`oom_kill` in the cgroup events) and the engine stayed up; I had accidentally started two Spark jobs in that container at once, so I believe that was the cause, but I did not prove it. The clean single run above is the second attempt. Changes: per-container `mem_limit` equal to `memswap_limit`, no `cache()` of the parsed frame (the input is parsed three times instead), `spark.driver.maxResultSize=256m`, bounded direct memory and `-XX:+ExitOnOutOfMemoryError`.

### Spark UDF share

`spark.contract.type_mismatches` is a Python UDF. Measured on the same six files in the running stack (before the cache was removed): 61.5 s with the UDF, 61.6 s with the UDF replaced by a null literal. At this volume the UDF is not the cost. The rest is likely gzip decompression (each `.gz` is a single task), two `from_json` passes and the parquet write; that split was not profiled. A native-expression replacement is not justified by these numbers.

## Idempotence evidence

Re-running the same date (`airflow tasks clear gharchive_daily -s 2026-01-15 -e 2026-01-15`) on SeaweedFS, twice, in two separate stack lifetimes:

- `ingest` finished in 1 to 2 s: `head_object` found all six keys and skipped the download.
- `spark_clean` overwrote the existing `dt=2026-01-15` prefix through S3A: same three objects in `curated` and in `quarantine`, new modification times, same counts (good 874,353, rejected 15).
- `dbt_build` passed 41 of 41 again.
- Limit: rerunning the same `dt` with different, larger input (for example a late-arriving hour) can change which name wins for a repo and open a new SCD2 version. The pipeline avoids this because `make demo` and `make full` start from `down -v` and each date runs once.
- A fingerprint taken before and after (row counts, distinct ids, and a hash sum over `fact_events` and `dim_repo_snapshot`, plus the mart sums) was identical: no duplicate events, no new `dim_repo` history rows.

## Architecture

See [docs/architecture.md](docs/architecture.md).

## Tech choices

| Choice | Why | Trade-off |
|---|---|---|
| Airflow (LocalExecutor) over Dagster | The design spec picked it as the more commonly requested tool (a judgement, not measured here); the DAG is three tasks. | Heavier than Dagster (Postgres plus api-server, scheduler, dag-processor). Skipped: Celery or Kubernetes executors; add them when tasks must run on several machines. |
| SeaweedFS as S3 emulator, not MinIO | MinIO no longer has a pullable official image. See [ADR 0001](docs/adr/0001-s3-emulator-image.md). | Not MinIO: S3 edge behaviour may differ from AWS, so the real-S3 smoke test is still pending (Phase 2). Only the calls this pipeline makes (put, head, list, S3A overwrite) were exercised. The compose service keeps the name `minio`. |
| dbt with dbt-duckdb | Star schema, tests, and snapshots with no server to run. | Single-writer file; the dashboard mounts it read-only. Swapping adapters (Snowflake, Postgres) means changing the `external_location` Parquet source in `dbt/models/schema.yml`. Skipped: a real warehouse; add one when more than one writer or user is needed. |
| Spark in local mode | No cluster to run. | One JVM; tested in local mode only, and moving to a cluster would need S3A and config changes. Memory settings (`SPARK_DRIVER_MEMORY`, `SPARK_CORES`, `SCHEDULER_MEM_LIMIT`) matter on small machines. Add a cluster when one day no longer fits one machine. |
| Streamlit on DuckDB | Few lines to chart three marts. | Not a BI tool; no auth (loopback only). Skipped: a BI server with users and permissions; add one when more than one person needs the dashboard. |

## Data contract

Enforced in `spark/contract.py`, applied by `spark/clean.py`:

- Required fields: `id`, `type`, `actor.id`, `actor.login`, `repo.id`, `repo.name`, `created_at`. A missing or null required field, or a field with the wrong JSON type, sends the row to quarantine with a reason (`unparseable`, `type_mismatch:...`, `null_required:...`).
- Extra fields are tolerated and counted (`extra_field_rows` in the log).
- The job fails if more than 1% of rows are rejected; otherwise it logs the count.
- Duplicate event ids are dropped.
- Output: parquet partitioned by `dt`.

## SCD2 ordering and idempotence

`dim_repo` is a dbt snapshot keyed on `repo_id` that checks `repo_name` (check strategy), so a rename opens a new version. The DAG runs dates one at a time (`max_active_runs=1`, `depends_on_past`), so versions are created in date order. As a backstop, rerunning a date older than the newest loaded one replaces `fact_events` for that date and leaves the snapshot untouched. `dbt_valid_from` and `dbt_valid_to` are wall-clock times of the dbt run, not event times, so they order versions but cannot drive as-of joins on event time. Rename history across days has not been measured yet (it needs the full run).

## Full run

NOT YET MEASURED as a 7-day run. Command: `make full` (7 days from `DEMO_DATE`, 24 hourly files each, run serially). The DAG runs one date at a time (`max_active_runs=1`, `depends_on_past`) and each Spark job is a fresh JVM that ends with its task, so memory pressure is per day, not cumulative (I measured one full day twice, not seven in a row). Expected profile (estimate from the measured day above, not measured as a run): about 6.4 GB of downloads (7 times 0.9 GB), about 6 minutes per day so about 45 minutes in total, about 24 million events if the other days resemble 2026-01-15, and the same peak memory as one day since days run serially. January 2026 days are within 4% of each other in size (HEAD requests above), so the estimate is plausible for 2026-01-15 to 2026-01-21 only.

## Pending AWS (Phase 2)

Needs an AWS account that does not exist yet:

- One-time bootstrap `terraform apply` (state bucket, GitHub OIDC provider, IAM role).
- CI `terraform plan` through OIDC. (Terraform and the CI workflows are not in the repo yet.)
- Manual smoke test of the pipeline against real S3 (only the endpoint and credentials change).
