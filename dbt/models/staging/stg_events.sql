-- Curated columns are flat (spark/clean.py); dt comes from the hive directory name.
select
    id                            as event_id,
    type                          as event_type,
    actor_id,
    actor_login,
    repo_id,
    repo_name,
    cast(created_at as timestamp) as created_at,
    cast(dt as date)              as dt
from {{ source('curated', 'events') }}
