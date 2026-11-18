-- Derived from the data, so a new GH event type gets a dim row instead of breaking the fact relationship.
select distinct event_type from {{ ref('stg_events') }}
