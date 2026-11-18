select cast(extract(hour from created_at) as integer) as hour, count(*) as n
from {{ ref('fact_events') }}
group by 1
