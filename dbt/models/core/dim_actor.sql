-- Type 1: latest login per actor across all curated days.
select actor_id, arg_max(actor_login, created_at) as actor_login
from {{ ref('stg_events') }}
group by actor_id
