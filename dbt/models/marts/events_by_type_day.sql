select dt, event_type, count(*) as n
from {{ ref('fact_events') }}
group by dt, event_type
