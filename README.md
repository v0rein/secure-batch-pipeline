# secure-batch-pipeline

A batch data pipeline that runs on one laptop: GH Archive hourly event files go through Airflow, Spark and dbt (DuckDB) into a star schema with an SCD2 dimension, and a Streamlit dashboard reads the marts. It runs in hardened containers (read-only root FS, all capabilities dropped, memory-capped, ports on 127.0.0.1). One exception: SeaweedFS (the S3 emulator) adds back `CHOWN`, `SETUID` and `SETGID` because its entrypoint starts as root; Postgres runs as uid 70 with no added capabilities.

**Proven and not yet proven.** Proven locally: the pipeline end to end (demo and a 7-day full run), the unit suite, and every security gate run locally in the same pinned containers CI uses. Proven on GitHub: every CI gate, the GHCR push, keyless Cosign signing and the SBOM attestation ([first green run](https://github.com/v0rein/secure-batch-pipeline/actions/runs/47263038866)); the signature also verifies from outside CI (see [Verify an image](SECURITY.md#verify-an-image)). **Not yet proven:** The AWS side (Terraform, OIDC) is written and statically checked but never applied. See [SECURITY.md](SECURITY.md) and [Phase 2](#phase-2-pending-aws).

## Prerequisites

- Docker with Compose v2 on linux/amd64 (Windows with WSL2, Intel/AMD Linux). Apple silicon (arm64) is untested and known to fail at `spark_clean` because `JAVA_HOME` in the pipeline image is amd64-specific.
- A Docker VM with at least 8 GB RAM (all containers together peaked at 4,929 to 5,939 MiB, about 4.8 to 5.8 GiB, during the 24-hour runs).
- Disk: `docker images` lists about 5.3 GB (pipeline), 0.9 GB (dashboard), 1.1 GB (SeaweedFS), 0.4 GB (Postgres); shared layers count once, so allow about 8 GB (estimate). Demo data: 0.22 GB download. `make full`: 6.24 GB download and about 8 GB in volumes (measured), so allow 20 GB.
- Internet for the first run (GH Archive downloads, image pulls and builds). A cold image build was never timed.

## Quick start

On Windows (no `make` by default), in PowerShell from the repo root. It does what the Makefile's `.env` rule and `demo` target do:

```powershell
function New-Secret { $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); [Convert]::ToBase64String($b) }
if (-not (Test-Path .env)) {
  $fernet = (New-Secret).Replace('+','-').Replace('/','_')   # urlsafe base64, 32 bytes
  $admin  = (New-Secret).Replace('=','').Replace('+','').Replace('/','')
  $plain  = { (New-Secret).Replace('=','').Replace('+','').Replace('/','') }
  (Get-Content .env.example | Where-Object { $_ -notmatch '^(S3_ACCESS_KEY|S3_SECRET_KEY|POSTGRES_PASSWORD)=' }) +
    "S3_ACCESS_KEY=s3$((& $plain).ToLower().Substring(0,20))", "S3_SECRET_KEY=$(& $plain)", "POSTGRES_PASSWORD=$(& $plain)",
    "AIRFLOW_FERNET_KEY=$fernet", "AIRFLOW_API_SECRET=$(New-Secret)",
    "AIRFLOW_JWT_SECRET=$(New-Secret)", "AIRFLOW_ADMIN_PASSWORD=$admin" | Set-Content -Encoding ascii .env
}
docker compose down -v
docker compose up -d --build --wait      # MODE=demo comes from .env
# The scheduler is healthy before the DAG is parsed, so unpause can fail at first: retry until it prints the DAG.
1..30 | ForEach-Object { docker compose exec -T airflow-scheduler airflow dags unpause gharchive_daily; if ($LASTEXITCODE -eq 0) { break }; Start-Sleep 2 }
if ($LASTEXITCODE -ne 0) { Write-Error 'gharchive_daily was not parsed in time' }
```

With `make` (Linux, macOS, or Windows via `choco install make`): `make demo`. It runs the same steps. Both the make target and the PowerShell block above start with `docker compose down -v`, which deletes all stack volumes (warehouse, object store, Postgres).

Duration, one number with its provenance: on a fresh clone with the images already built, on a 7.6 GiB Docker VM, the stack came up in about 1 minute and the DAG run for the demo date took 3 min 19 s (about 4 minutes in total). Earlier runs are in [docs/measurements.md](docs/measurements.md).

| What | URL |
|---|---|
| Airflow | http://127.0.0.1:8080 (user `admin`, password is `AIRFLOW_ADMIN_PASSWORD` in `.env`) |
| Dashboard | http://127.0.0.1:8501 |
| S3 emulator API | http://127.0.0.1:8333 (keys in `.env`) |

Watch progress with `docker compose logs -f airflow-scheduler`. When the DAG run `scheduled__2026-01-15T00:00:00+00:00` is green, the dashboard shows three charts: events by type per day (16 types; PushEvent 588,910 of 874,353 = 67%), top 20 repos, and events per hour UTC for hours 0 to 5. Stop and delete everything with `make down` or `docker compose down -v`.

`MODE=full` (24 hours x 7 days, 24.6 million rows, about 54 minutes measured) is `make full`. Notes:

- <a id="stale-env"></a>**Stale `.env`.** The `.env` rule only creates the file when it is missing. A `.env` from before the memory caps (`SPARK_DRIVER_MEMORY=4g`) would likely get `spark_clean` OOM-killed (not run); it also still has the fixed public dev S3 and Postgres credentials. Delete it and start again.
- **Switching `MODE` in `.env`** without a `down -v` reset leaves a day partial or oversized, because a DAG run that already succeeded is not re-run. `make demo` and `make full` reset first for that reason.
- **dbt source freshness** is defined in `dbt/models/schema.yml` but not run by the DAG or CI. Run it by hand: `docker compose exec airflow-scheduler /opt/dbt-venv/bin/dbt source freshness --project-dir /opt/pipeline/dbt --profiles-dir /opt/pipeline/dbt --vars "{dt: 2026-01-15}"` (this command was not run as part of this work).

## Tests

`make test`, or without make (needs `.env`): `docker build --target test -f docker/dashboard/Dockerfile .` (dashboard stage; pytest runs during the build) and `docker compose run --rm --no-deps --build pipeline pytest tests/ -q -rs` (unit suite, including guardrail tests for `ci.yml`, the Terraform IAM code, `.trivyignore` and compose hardening). Offline Terraform checks: `bash scripts/tfcheck.sh`.

## Key results

Single runs on one machine (Windows 11, 16 GB RAM, Docker VM 7.6 GiB); details and caveats in [docs/measurements.md](docs/measurements.md).

- Demo (hours 0 to 5 of 2026-01-15): 874,368 rows read, 874,353 good, 15 rejected (0.0017%), `fact_events` 874,353, dbt 41 of 41 tests pass.
- One full day: 3,419,047 good rows, about 6 minutes end to end.
- Seven days (`MODE=full`): 24,626,581 good rows (570 rejected, 0.0023%), 54 min 21 s including one failed and fixed `dbt_build`.
- SCD2: 10,523 of 3,310,721 repos (0.32%) have more than one `dim_repo` version after 7 days (a rename opens a new version).

## Architecture

Data flow and CI diagrams (Mermaid): [docs/architecture.md](docs/architecture.md). Flow: GH Archive `.json.gz` -> `ingest` -> raw -> `spark_clean` -> curated Parquet (+ quarantine) -> `dbt_build` -> DuckDB star schema -> Streamlit, as the Airflow DAG `gharchive_daily` over an S3 emulator (SeaweedFS).

## Tech choices

| Choice | Why | Trade-off |
|---|---|---|
| Airflow (LocalExecutor) over Dagster | The design spec picked it as the more commonly requested tool (a judgement, not measured here); the DAG is three tasks. | Heavier than Dagster (Postgres plus api-server, scheduler, dag-processor). Skipped: Celery or Kubernetes executors; add them when tasks must run on several machines. |
| SeaweedFS as S3 emulator, not MinIO | MinIO no longer has a pullable official image. See [ADR 0001](docs/adr/0001-s3-emulator-image.md). | Not MinIO: S3 edge behaviour may differ from AWS, so the real-S3 smoke test is still pending (Phase 2). Only the calls this pipeline makes (put, head, list, S3A overwrite) were exercised. The compose service keeps the name `minio`. |
| dbt with dbt-duckdb | Star schema, tests, and snapshots with no server to run. | Single-writer file; the dashboard mounts it read-only. Swapping adapters (Snowflake, Postgres) means changing the `external_location` Parquet source in `dbt/models/schema.yml`. Skipped: a real warehouse; add one when more than one writer or user is needed. |
| Spark in local mode | No cluster to run. | One JVM; tested in local mode only, and moving to a cluster would need S3A and config changes. Memory settings (`SPARK_DRIVER_MEMORY`, `SPARK_CORES`, `SCHEDULER_MEM_LIMIT`) matter on small machines. Add a cluster when one day no longer fits one machine. |
| Streamlit on DuckDB | Few lines to chart three marts. | Not a BI tool; no auth (loopback only). Skipped: a BI server with users and permissions; add one when more than one person needs the dashboard. |
| gitleaks | Scans every commit, so a secret removed in a later commit still fails. | Pattern based: it misses secrets it has no rule for. |
| Semgrep (registry rulesets) | SAST for Python, Dockerfiles, workflows and Terraform in one tool. | Rulesets are fetched from the registry at run time, so results can change without a commit. |
| Trivy (fs, config, image) | One tool for dependencies, misconfiguration and images, with an ignore file. | Database fetched at run time; a green run is not permanent (hence the weekly schedule). No docker-compose scanner. |
| Checkov | Terraform, Dockerfile and GitHub Actions checks. | Overlaps Trivy config; some Terraform checks needed inline skips with reasons (12 skipped). |
| Syft and Cosign (keyless) | CycloneDX SBOM, signature and SBOM attestation tied to the workflow identity; no long-lived key. | Unproven until the first push; the signature only says which workflow built the image, not that it is safe. |
| Terraform | S3, KMS and OIDC roles as code, checked offline. | Never applied; the plan role is best-effort. |

## Data contract

Enforced in `spark/contract.py`, applied by `spark/clean.py`: required fields are `id`, `type`, `actor.id`, `actor.login`, `repo.id`, `repo.name`, `created_at`; a missing, null or wrongly typed field sends the row to quarantine with a reason; extra fields are tolerated and counted; the job fails if more than 1% of rows are rejected; duplicate event ids are dropped; output is parquet partitioned by `dt`.

`dim_repo` is a dbt snapshot keyed on `repo_id` that checks `repo_name`, so a rename opens a new version. The DAG runs dates one at a time (`max_active_runs=1`, `depends_on_past`); rerunning a date older than the newest loaded one replaces `fact_events` for that date and leaves the snapshot alone. `dbt_valid_from` and `dbt_valid_to` are wall-clock times of the dbt run, not event times, so they cannot drive as-of joins on event time.

## Security and supply chain

Details, gate table and limits: [SECURITY.md](SECURITY.md). What `ci.yml` enforces (green on `main` since [this run](https://github.com/v0rein/secure-batch-pipeline/actions/runs/47263038866)):

- Every job is a failing gate; `ci-ok` aggregates them and is the one status check to require on `main`. Nothing is published unless all other jobs pass.
- Secrets in full git history (gitleaks), SAST (Semgrep), fixable HIGH/CRITICAL dependency and image vulnerabilities (Trivy), IaC and workflow misconfiguration (Trivy, Checkov); exceptions only in `.trivyignore`: reasoned, at most 90 days, expiry checked by CI.
- Actions pinned by commit SHA, tool containers pinned by digest, empty default token permissions, publishing and signing only on push to `main`.
- Images get a CycloneDX SBOM and, on `main`, a keyless Cosign signature and SBOM attestation, verified in the same job and verifiable by anyone with the command below.
- Containers run with a read-only root filesystem, all capabilities dropped and loopback-only published ports (`tests/unit/test_compose_hardening.py`, every service); memory limits with swap disabled are checked for the long-running services by `tests/unit/test_compose_memory.py`.

### Security gates: proof

Each gate was shown failing on a deliberately broken commit (2026-12-04). Every proof is a draft pull request from a `gate-proof/*` branch, left open as evidence and never merged; `ci-ok` is red on all five, so none of them could merge into the protected `main`.

| Gate | Planted fault | Red job and what it reported |
|---|---|---|
| Secret detection | A fake API key in a new `.ini` file ([#8](https://github.com/v0rein/secure-batch-pipeline/pull/8)) | [`gitleaks`](https://github.com/v0rein/secure-batch-pipeline/actions/runs/47265024191/job/144813432894): `leaks found: 1` |
| Vulnerable dependency | `pyyaml==5.3` in `requirements-dev.txt` ([#9](https://github.com/v0rein/secure-batch-pipeline/pull/9)) | [`trivy-fs`](https://github.com/v0rein/secure-batch-pipeline/actions/runs/47265028647/job/144813448561): CRITICAL CVE-2020-14343 and CVE-2020-1747 |
| Misconfigured Terraform | `block_public_acls = false` on the S3 buckets ([#10](https://github.com/v0rein/secure-batch-pipeline/pull/10)) | [`terraform`](https://github.com/v0rein/secure-batch-pipeline/actions/runs/47265035215/job/144813471515): Checkov CKV_AWS_53, 6 failed checks; `trivy-config` also red |
| SAST finding | `subprocess.call(argv, shell=True)` ([#11](https://github.com/v0rein/secure-batch-pipeline/pull/11)) | [`semgrep`](https://github.com/v0rein/secure-batch-pipeline/actions/runs/47265039882/job/144813487584): `subprocess-shell-true`, 1 blocking |
| Expired exception | A `.trivyignore` entry with `expires=2026-01-01` ([#12](https://github.com/v0rein/secure-batch-pipeline/pull/12)) | [`trivyignore`](https://github.com/v0rein/secure-batch-pipeline/actions/runs/47265046319/job/144813509356): `expired 2026-01-01` |

Side effects worth knowing, because a reviewer will see them on the same PRs: `gitleaks` is red on #9 to #12 too. At the time it scanned every ref the checkout fetched (`fetch-depth: 0` pulls all branches), so the planted key on `gate-proof/secret` failed every run, `main` included. It now scans only the history of the commit under test (`--log-opts=HEAD`); other branches are covered by their own runs and by GitHub secret scanning. Unit tests are red on #9 (pip cannot resolve `pyyaml==5.3` against the Airflow constraints), #12 (a unit test checks the real `.trivyignore` is valid) and #11 (Maven Central answered HTTP 429, a transient fault, not the planted one).

## Phase 2: pending AWS

Needs an AWS account that does not exist yet. Terraform is written and statically checked, never applied.

- One-time bootstrap `terraform apply`: state bucket by hand, then buckets, KMS key, GitHub OIDC provider and two roles (`pipeline_role_arn`, `plan_role_arn`). Steps in [terraform/README.md](terraform/README.md).
- CI `terraform plan` through OIDC with the read-only plan role (best-effort policy; it cannot use the S3 lock file, so the plan needs `-lock=false` or a narrow grant). There is no plan job in `ci.yml` yet.
- Switching the pipeline to real S3 is **not** just an endpoint and credentials change. The S3 code path is tested against the local emulator only; real S3 is untested. Work not yet done:
  - dbt `curated_path` is hard-coded to `s3://curated` in `dbt/dbt_project.yml` and the DAG passes only `dt`; real bucket names need a variable.
  - Compose does not forward `RAW_BUCKET`, `CURATED_BUCKET` or `QUARANTINE_BUCKET`, which the DAG reads.
  - Compose requires a non-empty `S3_ENDPOINT_URL`; the unset-endpoint path (real S3) is untested in Spark's S3A and in dbt.
  - `AWS_SESSION_TOKEN` is not forwarded, which OIDC credentials need.
  - Then a manual smoke test against real S3.

## What is skipped, and when to add it

| Skipped | Add it when | Where it would change |
|---|---|---|
| Snowflake or Databricks as the warehouse | More than one writer or user, or data beyond one machine. | Swap the dbt adapter (`dbt-snowflake`, `dbt-databricks`) in `requirements-dbt.txt` and `dbt/profiles.yml`, and replace the DuckDB `external_location` Parquet source in `dbt/models/schema.yml` with a stage or external table. The models, tests and snapshot are SQL but were only run on DuckDB. |
| Streaming | A latency need of minutes instead of an hourly or daily batch. | A different ingestion path (Kafka or Kinesis plus Spark Structured Streaming); the contract and marts would stay. |
| Lakehouse table formats (Iceberg, Delta) | Updates, deletes or time travel on the curated layer. | `spark/clean.py` writes plain partitioned Parquet today; the dbt source would read the table format. |
| Change data capture | A mutable source system instead of immutable event files. | A new ingest; the SCD2 dimension is built from snapshots of event data, not from a change log. |
| Policy engine (OPA, Kyverno) | Deploying to a cluster, where admission policy is needed. | Not in v1; compose hardening is checked by `tests/unit/test_compose_hardening.py` instead. |
| Spark on a cluster | One day no longer fits one machine. | S3A and master config in `spark/clean.py` and the container setup; tested only in local mode. |
| DAST, runtime monitoring, EPSS or reachability automation | A deployed service exists. | See [SECURITY.md](SECURITY.md) (known limitations, triage). |

## Known limitations

The security-related limits are in [SECURITY.md](SECURITY.md#known-limitations); the data and runtime ones (non-atomic S3 partition overwrite, thin scheduler memory headroom, `dropDuplicates` keeping an arbitrary row, and others) are listed in [docs/measurements.md](docs/measurements.md#known-limitations-accepted-for-phase-1).

## Third-party components and data

The input is public GH Archive event data (https://www.gharchive.org/); it is downloaded at run time and not stored in this repository. Components keep their own licences. The SeaweedFS, Postgres and Apache Airflow images are used unmodified (the Airflow image is the base of the pipeline image, with Java, Spark and Python packages added). Python packages, Spark, dbt, DuckDB, Streamlit and the CI tools are used under their respective licences.

## License

MIT. See [LICENSE](LICENSE). Third-party components keep their own licences (see above).
