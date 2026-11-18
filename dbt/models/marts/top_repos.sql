-- Current name per repo (SCD2 current row); left join keeps events whose repo is missing from the dim.
-- Top 100; the dashboard asks for fewer.
select coalesce(r.repo_name, cast(f.repo_id as varchar)) as repo_name, count(*) as n
from {{ ref('fact_events') }} f
left join {{ ref('dim_repo') }} r on r.repo_id = f.repo_id and r.is_current
group by 1
order by n desc, repo_name
limit 100
