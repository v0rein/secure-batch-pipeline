import os
from datetime import date, datetime, timedelta, timezone

from airflow.providers.standard.operators.bash import BashOperator
from airflow.providers.standard.operators.python import PythonOperator
from airflow.sdk import DAG

HOURS = {"demo": range(0, 6), "full": range(0, 24)}
DAYS = {"demo": 1, "full": 7}

def hours_for(mode: str) -> range:
    return HOURS[mode]

MODE = os.environ.get("MODE", "demo")
if MODE not in HOURS:
    raise ValueError(f"MODE must be one of {sorted(HOURS)}, got {MODE!r}")

# Only the demo window is ever scheduled: DEMO_DATE .. DEMO_DATE + (days-1).
# A fixed past date keeps `catchup=True` from fanning out into hundreds of runs.
DEMO_DATE = date.fromisoformat(os.environ.get("DEMO_DATE", "2026-01-15"))
START = datetime(DEMO_DATE.year, DEMO_DATE.month, DEMO_DATE.day, tzinfo=timezone.utc)
END = START + timedelta(days=DAYS[MODE] - 1)

RAW, CURATED, QUARANTINE = (os.environ.get(k, d) for k, d in
                            (("RAW_BUCKET", "raw"), ("CURATED_BUCKET", "curated"),
                             ("QUARANTINE_BUCKET", "quarantine")))

def _ingest(ds: str):
    from pipeline import ingest, storage
    keys = ingest.ingest_day(date.fromisoformat(ds), hours_for(MODE), RAW, storage.client())
    print(f"ingested {len(keys)} hourly files for {ds}")

with DAG(
    dag_id="gharchive_daily",
    schedule="@daily",
    start_date=START,
    end_date=END,
    catchup=True,
    max_active_runs=1,
    is_paused_upon_creation=True,
    # A hung task would block every later day through depends_on_past, so bound both levels.
    dagrun_timeout=timedelta(hours=2),
    default_args={"depends_on_past": True, "retries": 1, "retry_delay": timedelta(minutes=1),
                  "execution_timeout": timedelta(minutes=45)},
    tags=["gharchive"],
) as dag:
    ingest_t = PythonOperator(task_id="ingest", python_callable=_ingest)
    spark_clean = BashOperator(
        task_id="spark_clean",
        cwd="/opt/pipeline",
        bash_command=(f"python -m spark.clean --dt {{{{ ds }}}} --in s3a://{RAW}/dt={{{{ ds }}}}/ "
                      f"--out s3a://{CURATED} --quarantine s3a://{QUARANTINE}"),
    )
    # NOTE for Task 5: dbt parses --vars as YAML, so `dt` arrives as a date (2026-01-15), not a
    # string. Cast in the models/profile (e.g. `cast('{{ var("dt") }}' as date)`), do not compare
    # it to a varchar. DBT_TARGET_PATH/DBT_LOG_PATH point at tmpfs (read-only root FS).
    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=("/opt/dbt-venv/bin/dbt build --project-dir /opt/pipeline/dbt "
                      "--profiles-dir /opt/pipeline/dbt --vars '{dt: {{ ds }}}'"),
    )
    ingest_t >> spark_clean >> dbt_build
