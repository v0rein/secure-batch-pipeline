{% snapshot dim_repo_snapshot %}
{{ config(unique_key='repo_id', strategy='check', check_cols=['repo_name']) }}
-- One name per repo per run (latest in the partition): rebuilding the same dt yields the same name, so no
-- new history row. Repos absent from this dt are untouched. Run order is enforced by the DAG (depends_on_past).
select repo_id, arg_max(repo_name, created_at) as repo_name
from {{ ref('stg_events') }}
where {{ dt_filter() }}
group by repo_id
{% endsnapshot %}
