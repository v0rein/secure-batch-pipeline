# Secure Batch Data Pipeline: Design

Date: 2026-11-17. Status: Phase 1 implemented; AWS (Phase 2) pending. Where this spec says MinIO, the S3 emulator is SeaweedFS: see docs/adr/0001-s3-emulator-image.md. Project 1 of a Data Engineering portfolio.

## Deviations from this spec

The body below is the original design and is not rewritten. Differences in what was built (the README and ADRs are authoritative):

- MinIO was replaced by SeaweedFS as the S3 emulator (no pullable official MinIO image). The compose service is still named `minio`. ADR 0001.
- Terraform has two roles instead of one: a write role (main branch and one workflow file only) and a read-only plan role for pull requests.
- Extra guardrail tests were added: for `ci.yml` (with mutation tests), the Terraform IAM code, `.trivyignore`, compose hardening and memory limits.
- Memory caps were added to every container after a full 24-hour day crashed the Docker engine on a 7.6 GiB VM; Spark no longer caches the parsed frame and DuckDB has a memory limit.
- The pipeline image is based on the slim Airflow image, and Spark's unused subsystem jars and vulnerable bundled libraries were removed or replaced (`docker/pipeline/Dockerfile`).
- `.trivyignore` exceptions (67 entries, 90-day maximum, expiry enforced by a CI job) exist because Spark 3.5.9 pins Hadoop 3.3.4; see SECURITY.md.
- "Same code deploys to AWS S3 with only env/config changes" (Goal 3) is not true as built; see the README Phase 2 checklist.
- The CI workflow is written but has not run on GitHub; nothing here claims a green run.

## Intent and why

Portfolio project for two target roles: **Data Engineer** and **DevSecOps**. One repo that shows both: a real batch pipeline whose delivery chain is hardened the way DevSecOps postings ask.

Job-market basis (Nov 2026 postings): SQL/Python ~80%; Spark is the hard gate (78% of postings naming it require it); dbt, Airflow, Snowflake, Databricks next; AWS ~35-42%; Terraform ~15%; data quality ~53%. DevSecOps postings repeatedly ask for SAST/SCA, secrets scanning, IaC scanning (Checkov/Trivy), container scanning, SBOM, image signing (Cosign), Terraform, GitHub Actions, AWS IAM, Python/Bash automation.

Success = a reviewer clones the repo, runs one command, sees a working pipeline and dashboard on millions of rows, and sees a green security CI with signed artifacts. README explains each tool choice and trade-off.

## Goals

- End-to-end batch pipeline: public source -> raw object storage -> Spark clean -> dbt star schema -> dashboard, orchestrated by Airflow.
- Runs fully local, free, one command (`docker compose up`).
- Same code deploys to AWS S3 via Terraform with only env/config changes (see README Phase 2 checklist: not yet true as built).
- Real volume: millions of rows per daily run.
- Dimensional model: fact + dimensions, one SCD Type 2 dimension, dbt tests, data contract on the Spark output (schema check).
- DevSecOps CI (see below), all enforced as gates, not advisory.

## Non-goals

- No streaming (project 2), no lakehouse table formats (project 3), no CDC (project 5).
- No Snowflake/Databricks/EKS/MWAA. README states dbt adapters swap and where.
- No always-on cloud compute. AWS side is storage + IAM only, so cost stays near zero.
- No custom UI work beyond a simple dashboard.
- No policy engine (OPA/Kyverno) in v1.

## Anti-goals

- Project that only runs on the author's laptop or needs paid credentials.
- Security tools that run but never fail the build.
- Toy-size data (a CSV of 500 rows).
- Ten half-finished features instead of one finished pipeline.

## Constraints

- Windows 11 host, Docker 29 and Python 3.13 present. Pipeline containers use their own Python versions, host Python irrelevant.
- AWS auth only via GitHub OIDC to an IAM role. No static access keys anywhere.
- Public GitHub repo, so no secrets in history from day one.

## Approaches considered

| | Stack | Trade-off |
|---|---|---|
| A. Local only | Airflow + DuckDB + dbt + Compose | Free, simple. No Spark, cloud, or IaC proof. Weak for both roles. |
| **B. Local-runnable + AWS-deployable (chosen)** | Airflow + PySpark + MinIO/S3 + dbt-duckdb + Terraform + security CI | Reviewer runs it free. Covers Spark, dbt, Airflow, Terraform, DevSecOps list. No Snowflake. |
| C. Full cloud | S3 + Snowflake/Databricks + managed Airflow | Closest to production. Costs money, trial credits expire, reviewer cannot run it. |

User chose B and AWS (over Azure: AWS fits the Airflow/Spark/dbt market segment, S3 API is emulated by MinIO).

## Design (decided parts)

**Source:** GH Archive hourly event files (public, JSON, gzip). Daily run ingests 24 hourly files. *Volume per day to be measured in build; target is millions of rows per day.* (Builder's call: confirm and pick the date range to reach target size.)

**Flow:**

```
GH Archive -> [Airflow: ingest] -> raw/ (gz JSON, S3 or MinIO, partitioned by date)
           -> [Airflow: Spark job] -> curated/ (Parquet, schema-checked, partitioned by date)
           -> [Airflow: dbt] -> DuckDB warehouse (staging -> dims/facts -> marts)
           -> dashboard
```

**Orchestration:** Airflow (LocalExecutor, Compose). Daily schedule, idempotent per-date tasks, backfill via `catchup`. Chosen over Dagster: Airflow appears in ~5x more postings.

**Storage:** MinIO locally, S3 on AWS. Same `s3://` code path, endpoint via env var.

**Transform 1, Spark (PySpark):** parse JSON, drop malformed, enforce schema (the data contract), dedupe by event id, write partitioned Parquet. Rejected rows go to a quarantine path with a count surfaced in the Airflow log.

**Transform 2, dbt (dbt-duckdb):** reads curated Parquet. Staging -> `dim_repo`, `dim_actor`, `dim_event_type`, `fact_events`, one marts layer. One dimension (`dim_repo` or `dim_actor`) as SCD Type 2 via dbt snapshot. Tests: not_null, unique, relationships, accepted_values, plus freshness and row-count sanity.

**Dashboard:** Streamlit reading the DuckDB file. A handful of charts (events by type over time, top repos, activity by hour). Builder's call; swap freely if something simpler works.

**AWS (Terraform):** S3 buckets (raw, curated) with versioning, SSE-KMS, public access block, lifecycle rules; KMS key; GitHub OIDC provider and a least-privilege IAM role scoped to those buckets; remote state backend. CI runs `terraform fmt/validate/plan` only. `apply` is manual and documented. No compute resources.

**DevSecOps CI (GitHub Actions), every item a failing gate:**

| Control | Tool |
|---|---|
| Secrets scanning | Gitleaks (CI + pre-commit) |
| SAST | Semgrep |
| SCA / dependency scan | Trivy fs (Python deps), Dependabot for updates |
| Container image scan | Trivy image, fail on fixable HIGH/CRITICAL |
| IaC scan | Checkov on Terraform (and Dockerfiles/Compose where supported) |
| SBOM | Syft, CycloneDX, attached to the image |
| Image signing | Cosign keyless (Sigstore) on images pushed to GHCR, verified in a CI step |
| Pipeline hardening | Actions pinned to commit SHAs, `permissions:` least-privilege per job, OIDC to AWS |
| Container hardening | Non-root user, minimal base image, pinned versions/digests |
| Data tests | dbt build + Spark contract test on a small fixture |

Vulnerability findings policy: a short `SECURITY.md` explaining the gates, how exceptions are recorded (time-boxed, with justification), and a note on triage using CVSS/EPSS/CISA KEV. Reachability/EPSS automation is out of scope for v1.

**Repo deliverables:** Compose file, Terraform dir, `dbt/` project, `spark/` jobs, `dags/`, `.github/workflows/`, architecture diagram, README (quick start, why each tool, trade-offs, what is skipped and when to add it), `SECURITY.md`, `Makefile` or one-command entry.

## Verification

- Pipeline: one Airflow DAG run completes end to end locally; dbt tests pass; dashboard renders with data.
- Contract: a bad-schema fixture makes the Spark job fail or quarantine as designed.
- Security: CI green on main; an intentionally planted fixture secret / vulnerable dependency / misconfigured Terraform (on a throwaway branch, documented in README) turns the corresponding gate red.
- Image: `cosign verify` succeeds against the published image.

## Calls made after builder check (author's calls, correct freely)

- **Repo:** the project is its own git repo, not a subfolder of a larger one. Workflows, Dependabot, GHCR names and the Cosign identity are rooted there. This spec moves into that repo's `docs/`.
- **Images:** two custom images. `pipeline` (Airflow base + JRE + PySpark + dbt-duckdb) and `dashboard` (Streamlit). The S3 emulator (SeaweedFS, publisher-signed, digest-pinned; MinIO images are no longer published, see `docs/adr/0001-s3-emulator-image.md`) and Postgres use upstream images, scanned but not signed by us. Each custom image is scanned, SBOM'd, signed, verified.
- **Base-image CVEs:** gate fails on fixable HIGH/CRITICAL. Unfixable-upstream findings go in `.trivyignore` with a justification and an expiry date; CI fails when an entry expires. Dependabot bumps base tags weekly.
- **Run size/time:** two modes. `make demo`: 1 day, first 6 hourly files, target under 15 min on a 16 GB laptop, Spark local mode. `make full`: 7 days, all hours, for volume and a real SCD2 history. README states both timings measured, not guessed.
- **SCD2:** `dim_repo` (repo rename / owner changes visible across days). If 7-day data shows too few changes, builder picks another attribute and notes it.
- **Contract:** required fields missing or type changed = row quarantined. Extra fields tolerated and logged. Job fails if reject rate exceeds 1% of rows; otherwise logs the count. Fixture test asserts both paths.
- **AWS verification:** CI runs `terraform fmt/validate/plan` via OIDC. Local runs use MinIO only. S3 mode is smoke-tested manually, procedure in README. Needs a one-time manual bootstrap apply (state bucket, OIDC provider, role), documented. Depends on an AWS account existing (open question to author).

## Phasing (decided 2026-11-17: no AWS account yet)

- **Phase 1, no AWS:** everything local (Compose, Airflow, Spark, MinIO, dbt, Streamlit) plus all security CI except the OIDC-based `terraform plan`. Terraform is written in Phase 1; `terraform fmt/validate` and Checkov run in CI without credentials. Cosign keyless and GHCR need only GitHub.
- **Phase 2, needs AWS account:** one-time bootstrap apply (state bucket, OIDC provider, role), CI `terraform plan` via OIDC, manual S3-mode smoke test. Account setup: MFA on root, budget alert.
- Phase 1 is a complete, shippable portfolio state. Phase 2 items are marked "pending AWS" in the README until done.

## Left to the builder

Exact date range and data volume, Spark and Airflow versions, which dimension gets SCD2, dashboard tool final pick, directory layout, README structure, Terraform module layout, Makefile vs script entry point, Semgrep ruleset selection.
