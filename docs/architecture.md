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

The CI workflows are not in the repo yet (Task 9), and neither is Terraform. The diagram below shows the planned design, not something that runs today. The local pipeline above does not depend on it. Terraform and the OIDC role are Phase 2 and need an AWS account that does not exist yet.

```mermaid
flowchart LR
  PR[push / PR] --> G[Gitleaks<br/>secrets]
  PR --> SG[Semgrep<br/>SAST]
  PR --> TF[Trivy fs<br/>deps]
  PR --> CK[Checkov<br/>IaC, Dockerfiles]
  PR --> B[build images]
  B --> TI[Trivy image]
  B --> SB[Syft SBOM]
  TI --> CS[Cosign keyless sign]
  SB --> CS
  CS --> GHCR[(GHCR)]
  TFP["Terraform + GitHub OIDC<br/>Phase 2, not applied"] -.-> AWS[(AWS S3, IAM)]
```
