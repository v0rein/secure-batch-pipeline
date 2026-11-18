-- SCD2: one row per (repo_id, repo_name) version, from the snapshot.
select
    md5(cast(repo_id as varchar) || '|' || cast(dbt_valid_from as varchar)) as repo_sk,
    repo_id,
    repo_name,
    dbt_valid_from       as valid_from,
    dbt_valid_to         as valid_to,
    dbt_valid_to is null as is_current
from {{ ref('dim_repo_snapshot') }}
