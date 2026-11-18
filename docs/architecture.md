# Architecture

## Data flow

```mermaid
flowchart LR
  GH[GH Archive<br/>hourly .json.gz] -->|"Airflow task: ingest<br/>(idempotent, head_object skip)"| RAW[(raw bucket<br/>dt=YYYY-MM-DD/HH.json.gz)]
  RAW -->|"Airflow task: spark_clean<br/>PySpark local mode, data contract"| CUR[(curated bucket<br/>parquet, dt= partition)]
  RAW -->|"spark_clean: rejected rows"| Q[(quarantine bucket<br/>parquet + reason)]
  CUR -->|"Airflow task: dbt_build<br/>dbt-duckdb, tests"| WH[(DuckDB warehouse.duckdb<br/>star schema)]
  WH --> M[marts<br/>events_by_type_day, top_repos, activity_by_hour]
  M -->|read-only mount| D[Streamlit dashboard<br/>127.0.0.1:8501]
  subgraph s3["S3 emulator: SeaweedFS, S3 API on :8333"]
    RAW
    CUR
    Q
  end
```

Star schema: `fact_events` with `dim_actor`, `dim_event_type`, and `dim_repo` (SCD2: a dbt snapshot with `unique_key='repo_id'` that checks `repo_name`).

The DAG `gharchive_daily` runs one logical date at a time (`max_active_runs=1`, `depends_on_past`). Reruns are safe: `ingest` skips keys that already exist, `spark_clean` overwrites its `dt=` partition, and `dbt_build` replaces that date in `fact_events`.

## Delivery and security (CI)

`.github/workflows/ci.yml` is written and its parts were run locally, but it has never run on GitHub (the repository is not published yet). The diagram shows what it is configured to do; gate details are in [SECURITY.md](../SECURITY.md). Terraform is written and statically checked only; the OIDC roles and the AWS side are Phase 2 and need an AWS account that does not exist yet. The local pipeline above does not depend on any of this.

```mermaid
flowchart LR
  PR[push to main / PR / weekly schedule] --> G[gitleaks<br/>full history]
  PR --> SG[semgrep<br/>SAST]
  PR --> TF[trivy fs<br/>requirements*.txt]
  PR --> TC[trivy config<br/>Dockerfiles, Terraform]
  PR --> CK[checkov<br/>Dockerfiles, workflows]
  PR --> TFC[terraform<br/>fmt, validate, checkov]
  PR --> AL[actionlint]
  PR --> T[unit tests<br/>in the docker images]
  PR --> TI0[trivyignore<br/>expiry]
  PR --> UP[trivy image<br/>SeaweedFS, Postgres]
  G & SG & TF & TC & CK & TFC & AL & T & TI0 & UP --> IM["images (pipeline, dashboard)<br/>build, trivy image, Syft SBOM"]
  IM -->|"push to main only"| SIGN["GHCR push, Cosign keyless sign,<br/>SBOM attest, verify"]
  G & SG & TF & TC & CK & TFC & AL & T & TI0 & UP & IM --> OK[ci-ok<br/>the one required check]
  TFP["Terraform + GitHub OIDC<br/>Phase 2, not applied"] -.-> AWS[(AWS S3, IAM)]
```
