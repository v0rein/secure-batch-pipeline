# Secure Batch Pipeline, Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Local one-command batch pipeline (GH Archive -> MinIO -> Spark -> dbt/DuckDB -> Streamlit, orchestrated by Airflow) plus a hardened GitHub Actions security CI, with Terraform written and statically checked but never applied.

**Architecture:** Python `ingest` module downloads hourly files to `s3://raw/dt=YYYY-MM-DD/`. A PySpark job enforces the data contract and writes `curated/` Parquet, quarantining rejects. dbt-duckdb reads curated Parquet over the S3 API (MinIO locally) into a DuckDB file: staging, dims, fact, marts, one SCD2 snapshot. Streamlit reads that file read-only. Airflow (LocalExecutor) runs the three steps per date. Two custom images (`pipeline`, `dashboard`) are scanned, SBOM'd, signed and verified in CI.

**Tech Stack:** Python, PySpark (local mode), Airflow, dbt-duckdb, DuckDB, MinIO, Postgres, Streamlit, Docker Compose, Terraform, GitHub Actions, Gitleaks, Semgrep, Trivy, Checkov, Syft, Cosign.

**Spec:** `docs/superpowers/specs/2026-11-17-secure-batch-pipeline-design.md` (incl. its "Phasing" section). Phase 2 items (bootstrap apply, CI `terraform plan` via OIDC, S3 smoke test) are out of this plan.

## Global Constraints

- Repo is its own git repo at `D:\Portofolio\secure-batch-pipeline\`; spec and this plan move into its `docs/`.
- Host is Windows 11 with Docker 29; all Python/Java runs in containers, host Python irrelevant.
- One command to run: `make demo` (1 day, first 6 hourly files, under 15 min on a 16 GB laptop, Spark local mode) and `make full` (7 days, all hours). README states measured timings.
- Same `s3://` code path for MinIO and S3; endpoint via env var only.
- No static AWS keys anywhere. No secrets in git history (Gitleaks pre-commit from the first commit).
- Contract: missing required field or changed type = row quarantined; extra fields tolerated and logged; job fails if reject rate > 1% of rows, otherwise logs count; dedupe by event id.
- SCD2 on `dim_repo` via dbt snapshot. dbt tests: not_null, unique, relationships, accepted_values, plus freshness and row-count sanity.
- Every CI security control is a failing gate. Actions pinned to commit SHAs. Per-job least-privilege `permissions:`.
- Containers: non-root user, minimal base, pinned versions/digests. Two custom images: `pipeline` (Airflow base + JRE + PySpark + dbt-duckdb) and `dashboard`. Both scanned (Trivy, fail on fixable HIGH/CRITICAL), SBOM (Syft, CycloneDX), signed (Cosign keyless, GHCR), verified in CI. MinIO and Postgres upstream images scanned, not signed.
- `.trivyignore` entries need justification and expiry date; CI fails on expired entry.
- Terraform: S3 raw + curated (versioning, SSE-KMS, public access block, lifecycle), KMS key, GitHub OIDC provider, least-privilege role scoped to those buckets, remote state backend. No compute. CI runs `fmt`/`validate` and Checkov only in Phase 1.
- Builder picks: date range, tool versions, directory layout beyond the map below, Semgrep ruleset, dashboard final pick.

## Review Focus

Likeliest to bite a user, none stated in the spec:

1. Re-running the same date (or Airflow retry) must not duplicate rows in raw, curated, or `fact_events`. Test owner: Task 2, 3, 5.
2. GH Archive hour missing (404) or a zero-byte/truncated gzip: past-date 404 fails the task loudly; corrupt gzip rejected before upload; an empty hour or empty day yields zero rows without crashing Spark or dbt. Test owner: Task 2, 3.
3. Reject rate exactly 1% passes, just above fails. Test owner: Task 3.
4. Out-of-order backfill corrupts SCD2 history; DAG must run dates serially in order. Test owner: Task 4.
5. CRLF line endings from Windows checkout break shell scripts and entrypoints inside Linux containers. Test owner: Task 1.

## File Map

```
secure-batch-pipeline/
  .gitattributes .gitignore .pre-commit-config.yaml .trivyignore Makefile docker-compose.yml
  README.md SECURITY.md docs/{specs,plans,architecture.md}
  .github/{dependabot.yml, workflows/ci.yml}
  docker/{pipeline,dashboard}/Dockerfile
  src/pipeline/{ingest.py, storage.py}
  spark/{contract.py, clean.py}
  dags/gharchive_daily.py
  dbt/{dbt_project.yml, profiles.yml, models/, snapshots/, tests/}
  dashboard/{queries.py, app.py}
  terraform/{backend.tf, main.tf, variables.tf, outputs.tf}
  scripts/check_trivyignore.py
  tests/{unit, fixtures}
```

---

### Task 1: Repo scaffold and guardrails

**Files:**
- Create: `D:\Portofolio\secure-batch-pipeline\` with `.gitattributes`, `.gitignore`, `.pre-commit-config.yaml`, `README.md` (stub), `Makefile` (stub `test` target), `tests/unit/test_repo_hygiene.py`
- Move: spec and this plan into `docs/specs/`, `docs/plans/`

**Interfaces:**
- Produces: `make test` convention = `docker compose run --rm --no-deps pipeline pytest tests/ -q` (wired in Task 4); repo root for all later tasks.

- [ ] **Step 1: Write failing test** `test_shell_scripts_are_lf` in `tests/unit/test_repo_hygiene.py`: walk repo for `*.sh`, `Dockerfile*`, `Makefile`, `*.yml`; assert none contain `b"\r\n"`.
- [ ] **Step 2:** Run `python -I -m pytest tests/unit/test_repo_hygiene.py` on host (stdlib-only test). Expect FAIL or error (no files yet counts as setup).
- [ ] **Step 3:** `git init`; `.gitattributes` with `* text=auto eol=lf`; `.gitignore` (`.env`, `*.duckdb`, `data/`, `target/`, `__pycache__`, `.terraform/`, `*.tfstate*`); `.pre-commit-config.yaml` with Gitleaks hook pinned to a release tag.
- [ ] **Step 4:** Run the test; expect PASS. Run `gitleaks detect` (via Docker image) on the repo; expect no leaks.
- [ ] **Step 5:** Commit `chore: scaffold repo with gitleaks and eol guard`.

### Task 2: Ingest module

**Files:**
- Create: `src/pipeline/storage.py`, `src/pipeline/ingest.py`, `tests/unit/test_ingest.py`

**Interfaces:**
- Produces: `storage.client() -> boto3 S3 client` (reads `S3_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` from env; endpoint unset means real S3).
- Produces: `ingest.hourly_urls(day: date, hours: range) -> list[str]` (`https://data.gharchive.org/YYYY-MM-DD-H.json.gz`, H unpadded as GH Archive serves it).
- Produces: `ingest.ingest_day(day: date, hours: range, bucket: str, s3, fetch=requests_get_stream) -> list[str]` returning uploaded keys `raw/dt=YYYY-MM-DD/HH.json.gz`. `fetch` injectable for tests.

- [ ] **Step 1: Write failing tests** with a fake `s3` (dict-backed `put_object`/`head_object`) and fake `fetch`:
  - `test_hourly_urls_format`: day 2026-11-01, `range(0,2)` gives the two exact URLs.
  - `test_ingest_is_idempotent`: call twice; second call makes zero fetches, same keys returned.
  - `test_404_raises`: fetch raises HTTP 404; `ingest_day` raises `IngestError` naming the URL.
  - `test_truncated_gzip_rejected_not_uploaded`: fetch yields half a valid gzip; raises `IngestError`, nothing in fake bucket.
  - `test_empty_gzip_ok`: valid gzip of zero bytes uploads.
- [ ] **Step 2:** Run `make test`; expect FAIL (module missing; if image not yet built, run via a temporary `docker run python:3.x pytest`).
- [ ] **Step 3:** Implement per signatures. Stream to temp file, verify with `gzip.open(...).read()` loop, then upload. Check existence with `head_object` before fetching.
- [ ] **Step 4:** Run tests; expect PASS.
- [ ] **Step 5:** Commit `feat: idempotent GH Archive ingest`.

### Task 3: Spark contract and clean job

**Files:**
- Create: `spark/contract.py`, `spark/clean.py`, `tests/unit/test_spark_clean.py`, `tests/fixtures/events_good.jsonl`, `tests/fixtures/events_bad_schema.jsonl`

**Interfaces:**
- Produces: `contract.SCHEMA: StructType` with required fields `id` (string), `type` (string), `actor.id` (long), `actor.login` (string), `repo.id` (long), `repo.name` (string), `created_at` (timestamp); optional `public` (boolean).
- Produces: `clean.clean(spark, in_path: str, out_path: str, quarantine_path: str, dt: str, max_reject_rate: float = 0.01) -> CleanResult(good: int, rejected: int, extra_field_rows: int)`; raises `ContractViolation` when `rejected / total > max_reject_rate`.
- Produces: CLI `python -m spark.clean --dt YYYY-MM-DD --in s3a://... --out ... --quarantine ...` (used by DAG).
- Output: Parquet at `out_path/dt=<dt>/`, partition value from the `dt` argument, not from `created_at`. Dynamic partition overwrite so reruns replace, not append.

- [ ] **Step 1: Write failing tests** (local Spark session fixture, tmp dirs):
  - `test_good_fixture_all_kept`: 10 valid rows, `good == 10`, `rejected == 0`.
  - `test_missing_required_field_quarantined`: row without `repo.name`.
  - `test_type_change_quarantined`: `actor.id` as string `"abc"`.
  - `test_malformed_json_quarantined`.
  - `test_extra_fields_tolerated_and_counted`: row with unknown top-level key kept, `extra_field_rows == 1`.
  - `test_duplicate_event_id_deduped`.
  - `test_reject_rate_boundary`: 100 rows with 1 bad passes; 100 rows with 2 bad raises `ContractViolation`.
  - `test_rerun_same_dt_no_duplicates`: run twice, row count unchanged.
  - `test_empty_input_zero_rows_no_crash`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement. Read lines as text; parse with `from_json` using `SCHEMA` (mismatched types yield null fields, so required-null means reject); detect extra keys by also parsing as `MapType(String, String)` and comparing `map_keys` to schema top-level names; dedupe with `dropDuplicates(["id"])`; log counts via `logging` so they reach the Airflow task log.
- [ ] **Step 4:** Run; expect PASS.
- [ ] **Step 5:** Commit `feat: spark clean job with data contract and quarantine`.

### Task 4: Pipeline image, Compose stack, Airflow DAG

**Files:**
- Create: `docker/pipeline/Dockerfile` (multi-stage; final target `runtime`, extra target `test` adds pytest), `docker-compose.yml`, `dags/gharchive_daily.py`, `tests/unit/test_dag.py`, `.env.example`
- Modify: `Makefile` (`test`, `demo`, `full`, `down`)

**Interfaces:**
- Consumes: `ingest.ingest_day`, `spark.clean` CLI (Tasks 2, 3).
- Produces: DAG id `gharchive_daily` with tasks `ingest >> spark_clean >> dbt_build`, `schedule="@daily"`, `catchup=True`, `max_active_runs=1`, `depends_on_past=True` on all tasks. Env `MODE=demo|full` selects `range(0,6)` vs `range(0,24)` hours. Compose services: `minio`, `minio-init` (creates `raw`, `curated`, `quarantine` buckets), `postgres`, `airflow-scheduler`, `airflow-webserver`, `pipeline` (for `make test`), `dashboard` (Task 6). `dbt_build` task calls `dbt build --vars '{dt: ...}'` against `dbt/` (Task 5).

- [ ] **Step 1: Write failing tests** `test_dag.py`: `DagBag` has no import errors; `gharchive_daily` has exactly the three task ids; downstream order is ingest, spark_clean, dbt_build; `max_active_runs == 1`; all tasks `depends_on_past`.
- [ ] **Step 2:** Run; expect FAIL (no DAG).
- [ ] **Step 3:** Write Dockerfile (pinned Airflow base by digest, JRE headless, PySpark/dbt-duckdb pinned in a requirements file, `USER airflow`, no root at runtime, `HEALTHCHECK`). Write Compose (secrets via `.env`, never committed; minio creds from env; ports bound to `127.0.0.1`). Write DAG per interfaces. `Makefile`: `demo` = `docker compose up -d` plus triggering one DAG run for a fixed past date with `MODE=demo`.
- [ ] **Step 4:** `make test`; expect all unit tests including Tasks 1-3 PASS inside the image. `docker compose up -d`; expect all services healthy.
- [ ] **Step 5:** Commit `feat: compose stack, pipeline image, airflow dag`.

### Task 5: dbt project

**Files:**
- Create: `dbt/dbt_project.yml`, `dbt/profiles.yml` (duckdb, httpfs, S3 endpoint/creds from env), `dbt/models/staging/stg_events.sql`, `dbt/models/core/{dim_actor,dim_event_type,fact_events}.sql`, `dbt/models/marts/{events_by_type_day,top_repos,activity_by_hour}.sql`, `dbt/models/schema.yml`, `dbt/snapshots/dim_repo_snapshot.sql`, `dbt/models/core/dim_repo.sql`, `tests/unit/test_dbt.py`, `tests/fixtures/curated/dt=2026-01-01/*.parquet`, `tests/fixtures/curated/dt=2026-01-02/*.parquet` (small, generated by a committed script `tests/fixtures/make_curated.py`)

**Interfaces:**
- Consumes: Parquet at `curated/dt=*/` with `contract.SCHEMA` columns plus the partition column `dt`.
- Produces: DuckDB file at `$WAREHOUSE_PATH` (default `/data/warehouse.duckdb`) with tables `fact_events(event_id, dt, created_at, actor_id, repo_id, event_type)`, `dim_repo`, `dim_actor`, `dim_event_type`, marts above. `dashboard/queries.py` (Task 6) reads marts only.
- `fact_events` is incremental on `dt` with delete+insert, so re-running a date replaces its rows.

- [ ] **Step 1: Write failing tests** in `test_dbt.py` (runs `dbt build` against fixture Parquet on a local path via a `CURATED_PATH` var; asserts via DuckDB):
  - `test_build_passes_on_fixture`.
  - `test_rerun_same_dt_no_duplicates`: fact row count identical after second build.
  - `test_scd2_repo_rename`: repo id 1 is named `a/x` on 01-01 and `a/y` on 01-02; after building day 1 then day 2 snapshot, `dim_repo` has two rows for id 1, one with `dbt_valid_to` null.
  - `test_empty_partition_does_not_fail`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement models. `schema.yml` carries not_null/unique on keys, `relationships` fact to dims, `accepted_values` on `event_type` (known GH event type list, builder verifies against data), source freshness on `dt`, and a singular test `tests/row_count_sanity.sql` failing if `fact_events` rows for `dt` is 0 while curated has rows. Snapshot strategy `check` on `repo_name`.
- [ ] **Step 4:** Run; expect PASS.
- [ ] **Step 5:** Commit `feat: dbt star schema with scd2 dim_repo`.

### Task 6: Dashboard and image

**Files:**
- Create: `dashboard/queries.py`, `dashboard/app.py`, `docker/dashboard/Dockerfile`, `tests/unit/test_dashboard_queries.py`
- Modify: `docker-compose.yml` (dashboard service, warehouse mounted read-only)

**Interfaces:**
- Produces: `queries.events_by_type(con) -> DataFrame[dt, event_type, n]`, `queries.top_repos(con, limit: int = 20) -> DataFrame[repo_name, n]`, `queries.activity_by_hour(con) -> DataFrame[hour, n]`, `queries.connect(path) -> duckdb connection` opened `read_only=True`.

- [ ] **Step 1: Write failing tests** against a tiny in-memory DuckDB with the three mart tables: each function returns expected columns and ordering; `test_connect_is_read_only` asserts a write raises.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement queries and `app.py` (three charts, empty-warehouse message instead of a traceback). Dashboard Dockerfile: pinned slim base, non-root, healthcheck.
- [ ] **Step 4:** Run tests; expect PASS. `docker compose up dashboard`; page loads on `127.0.0.1`.
- [ ] **Step 5:** Commit `feat: streamlit dashboard`.

### Task 7: End-to-end demo and full run, measured

**Files:**
- Modify: `README.md` (quick start, measured timings, row counts), `Makefile`
- Create: `docs/architecture.md` (Mermaid diagram)

- [ ] **Step 1:** From a clean state (`docker compose down -v`), run `make demo`. Expected: DAG run succeeds, dbt tests pass, dashboard shows charts. Record wall time; must be under 15 min, else reduce hours or tune Spark memory and note it.
- [ ] **Step 2:** Run `make full`. Record wall time, total rows, and whether `dim_repo` shows rename history over 7 days. If too few changes, pick another SCD2 attribute and note it in README.
- [ ] **Step 3:** Pick the demo date range to hit the spec's "millions of rows per run" target; document measured per-day volume.
- [ ] **Step 4:** Write the timings into README as measured numbers, not estimates.
- [ ] **Step 5:** Commit `docs: measured timings and architecture`.

### Task 8: Terraform (written, never applied)

**Files:**
- Create: `terraform/backend.tf`, `main.tf`, `variables.tf`, `outputs.tf`, `terraform/README.md` (bootstrap procedure, marked pending AWS)

**Interfaces:**
- Produces: variables `github_repo` (string, `owner/secure-batch-pipeline`), `region`, `name_prefix`. Outputs `raw_bucket`, `curated_bucket`, `role_arn`. Role trust: OIDC provider `token.actions.githubusercontent.com`, `sub` condition pinned to the repo, `aud` = `sts.amazonaws.com`. Role policy: object and list actions on the two buckets and `kms:Decrypt/GenerateDataKey` on the key only.

- [ ] **Step 1:** Define the check: `terraform fmt -check`, `terraform validate` (with `-backend=false` init), and `checkov -d terraform` must all pass with zero unsuppressed failures. Run them first; expect FAIL (no files).
- [ ] **Step 2:** Write resources: two buckets with versioning, SSE-KMS, public access block, lifecycle rule; KMS key with rotation; OIDC provider; role and policy; S3 backend with locking and encryption.
- [ ] **Step 3:** Run the three checks via Docker (`hashicorp/terraform`, `bridgecrew/checkov` pinned). Expect PASS. Any Checkov suppression needs an inline justification comment.
- [ ] **Step 4:** Commit `feat: terraform for s3, kms, github oidc role`.

### Task 9: CI workflow, Dependabot, trivyignore expiry check

**Files:**
- Create: `.github/workflows/ci.yml`, `.github/dependabot.yml`, `scripts/check_trivyignore.py`, `tests/unit/test_trivyignore.py`, `.trivyignore`

**Interfaces:**
- Produces: `check_trivyignore.check(path: str, today: date) -> list[str]` returns offending lines. Entry format: `CVE-XXXX-YYYY  # reason; expires=YYYY-MM-DD`. A line without reason or expiry, or with `expires < today`, is an offender. CLI exits 1 if any.

- [ ] **Step 1: Write failing tests**: expired entry flagged; missing expiry flagged; valid future entry passes; blank lines and comments ignored.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement script. Write `ci.yml` with top-level `permissions: {}` and per-job least privilege. Jobs, each a gate: `gitleaks`, `semgrep` (builder picks ruleset; `--error`), `trivy-fs`, `checkov` (Terraform, Dockerfiles, Compose), `terraform` (fmt, validate), `tests` (`make test` plus dbt fixture build), `trivyignore`, `images` (matrix `pipeline`, `dashboard`: build, Trivy image `--exit-code 1 --ignore-unfixed --severity HIGH,CRITICAL`, Syft CycloneDX, on `main` only push to GHCR with `packages: write` + `id-token: write` + `attestations`, `cosign sign` keyless, `cosign attest`/attach SBOM, `cosign verify` with `--certificate-identity` and `--certificate-oidc-issuer` as a final step). Also scan upstream MinIO and Postgres images with Trivy. Pin every action to a full commit SHA with a version comment. `dependabot.yml`: pip, docker, github-actions, terraform, weekly.
- [ ] **Step 4:** Run tests; expect PASS. Lint workflow locally with `actionlint` (Docker).
- [ ] **Step 5:** Commit `ci: security gates, signing, dependabot`.

### Task 10: Publish and prove gates fail (needs user confirmation)

Outward-facing: creating a public GitHub repo and pushing. Confirm with the user before Step 1.

- [ ] **Step 1:** User confirms repo owner/name. `gh repo create <owner>/secure-batch-pipeline --public --source . --push`.
- [ ] **Step 2:** Confirm CI green on `main`; run `cosign verify` locally against both published images with the certificate identity from Task 9; expect success.
- [ ] **Step 3:** On throwaway branch `gate-proof/secret`: add a fixture AWS-key-shaped string; expect `gitleaks` job red. Delete branch. Same for `gate-proof/dep` (known-vulnerable pinned package, expect `trivy-fs` red), `gate-proof/tf` (public-read bucket, expect `checkov` red), `gate-proof/sast` (e.g. `subprocess.run(shell=True)` on input, expect `semgrep` red), `gate-proof/expired-ignore` (expired `.trivyignore` entry, expect `trivyignore` red). Keep links to the failed runs.
- [ ] **Step 4:** Record the five run links in README "Security gates: proof" table.
- [ ] **Step 5:** Commit `docs: gate proof runs`.

### Task 11: SECURITY.md and README finish

**Files:**
- Create: `SECURITY.md`
- Modify: `README.md`

- [ ] **Step 1:** `SECURITY.md`: each gate and what fails it; exception process (time-boxed, justification, expiry enforced by CI); triage note on CVSS/EPSS/CISA KEV; reachability/EPSS automation listed as out of scope.
- [ ] **Step 2:** README: quick start, architecture diagram, why each tool and the trade-off, what is skipped and when to add it (Snowflake/Databricks via dbt adapter swap, streaming, lakehouse, policy engine), a "Pending AWS (Phase 2)" section listing bootstrap apply, CI `terraform plan` via OIDC, S3 smoke test.
- [ ] **Step 3:** Verify every README command by running it from a fresh clone in an empty directory. Expect success.
- [ ] **Step 4:** Commit `docs: security policy and readme`.

---

## Self-review notes

- Spec coverage: pipeline, contract, SCD2, dbt tests, dashboard, Terraform, all CI controls, SBOM/signing/verify, demo/full modes, SECURITY.md, gate-proof verification all mapped. Phase 2 items intentionally absent.
- Interfaces checked: `ingest_day`, `clean`, DAG task ids, mart names consistent across Tasks 2-6.
- Open for builder: the GH Archive event-type list for `accepted_values`, Semgrep ruleset, exact tool versions.
