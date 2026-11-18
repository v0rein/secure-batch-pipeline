-- Returns (fails on) any dt where curated has rows but fact_events has none.
-- With `dt` set only that partition is checked (other curated days are not built in that run).
with curated as (
    select dt, count(*) as n from {{ ref('stg_events') }} where {{ dt_filter() }} group by dt
),
fact as (
    select dt, count(*) as n from {{ ref('fact_events') }} where {{ dt_filter() }} group by dt
)
select c.dt, c.n as curated_rows, coalesce(f.n, 0) as fact_rows
from curated c left join fact f on f.dt = c.dt
where c.n > 0 and coalesce(f.n, 0) = 0
