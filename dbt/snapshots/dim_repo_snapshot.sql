{% snapshot dim_repo_snapshot %}
{{ config(unique_key='repo_id', strategy='check', check_cols=['repo_name']) }}
{#-
  SCD2 rules:
  * One name per repo per run (latest in the partition, ties broken by event_id). Rebuilding the same dt with
    IDENTICAL input gives the same name, so no new history row. Rebuilding it with DIFFERENT input (for example
    a late-arriving hour that holds a newer rename) can change arg_max(repo_name, ...) and open a new version.
    The pipeline avoids this because `make demo`/`make full` start from `down -v` and the DAG runs each date once.
  * Rerunning a dt OLDER than the newest dt already loaded is a no-op here (zero rows selected). Otherwise it
    would see an old name against the newer current one and re-open it as "current". The high-water mark is
    max(dt) of fact_events (read with a query, not ref(), so there is no DAG cycle; absent on the first run).
    fact_events is still replaced for that dt. The DAG's serial ordering (depends_on_past) is the primary guard;
    this is the backstop. Repos absent from a dt are left untouched.
  * dbt_valid_from / dbt_valid_to are WALL-CLOCK time of the dbt run, not event time. A backfill run on day X
    stamps every version with day X, so they cannot be used for as-of joins on event time; they only order the
    versions in the sequence the DAG processed the days.
-#}
{%- set newest = '' -%}
{%- if execute and full_rebuild() == '' -%}
  {%- set fact = adapter.get_relation(database=this.database, schema=this.schema, identifier='fact_events') -%}
  {%- if fact is not none -%}
    {%- set newest = run_query('select max(dt) from ' ~ fact).columns[0][0] | string -%}
    {%- if newest == 'None' -%}{%- set newest = '' -%}{%- endif -%}
  {%- endif -%}
{%- endif %}
select repo_id, arg_max(repo_name, (created_at, event_id)) as repo_name
from {{ ref('stg_events') }}
where {{ dt_filter() }}
  {%- if newest != '' %}
  and cast('{{ dt_value() | trim }}' as date) >= cast('{{ newest }}' as date)
  {%- endif %}
group by repo_id
{% endsnapshot %}
