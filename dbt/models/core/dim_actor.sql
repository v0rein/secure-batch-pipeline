-- Type 1: latest login per actor across all curated days (ties on created_at broken by event_id).
select actor_id, arg_max(actor_login, (created_at, event_id)) as actor_login
from {{ ref('stg_events') }}
group by actor_id
