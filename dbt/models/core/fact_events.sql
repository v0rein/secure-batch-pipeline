-- Rerunning a dt replaces its rows. Not the built-in delete+insert: that only deletes dts present in the new
-- batch, so a rerun that is now empty (spark_clean can overwrite a partition with zero rows) would keep stale
-- rows. Hence pre_hook delete + append. Full refresh with `dt` set loads only that dt.
{{ config(
    materialized='incremental',
    incremental_strategy='append',
    pre_hook="{% if is_incremental() %}delete from {{ this }} where {{ dt_filter() }}{% endif %}"
) }}
select event_id, dt, created_at, actor_id, repo_id, event_type
from {{ ref('stg_events') }}
where {{ dt_filter() }}
