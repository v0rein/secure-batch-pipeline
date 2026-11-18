{#
  Run scope. Every model/snapshot/test filters through dt_filter(); nothing else reads `dt` directly.

  `dt` is REQUIRED: --vars '{dt: 2026-01-15}'. The DAG passes it unquoted, so dbt parses it as a YAML date
  object; it is normalised to an ISO string, then must match YYYY-MM-DD AND be a real calendar date. The
  validated string is the only thing ever interpolated into SQL.

  All-partition runs (initial backfill, rebuilding after a contract change) need the explicit opt-in
  `full_rebuild: true` and no `dt`. Without it a forgotten --vars would delete and reload the whole fact table.
#}
{% macro full_rebuild() -%}
{{- 'true' if var('full_rebuild', false) in (true, 'true', 'True') else '' -}}
{%- endmacro %}

{# Validated ISO date string of this run, or '' for a full rebuild. Raises on anything else. #}
{% macro dt_value() -%}
{%- if not execute -%}
{#- parse phase: vars are not enforced, only at run time -#}
{%- else -%}
  {%- set full = full_rebuild() == 'true' -%}
  {%- if var('dt', none) is none -%}
    {%- if not full -%}
      {{ exceptions.raise_compiler_error("dt is required: pass --vars '{dt: YYYY-MM-DD}' (or full_rebuild: true to process every partition)") }}
    {%- endif -%}
  {%- else -%}
    {%- if full -%}
      {{ exceptions.raise_compiler_error("pass either dt or full_rebuild: true, not both") }}
    {%- endif -%}
    {%- set s = var('dt') | string -%}
    {%- set ok = modules.re.fullmatch('[0-9]{4}-[0-9]{2}-[0-9]{2}', s) is not none -%}
    {%- if ok -%}
      {%- set y = s[0:4] | int -%}{%- set m = s[5:7] | int -%}{%- set d = s[8:10] | int -%}
      {%- set leap = (y % 4 == 0 and y % 100 != 0) or y % 400 == 0 -%}
      {%- set last = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1] if 1 <= m <= 12 else 0 -%}
      {%- set ok = y >= 1 and 1 <= d <= last -%}
    {%- endif -%}
    {%- if not ok -%}
      {{ exceptions.raise_compiler_error("invalid dt " ~ (s | tojson) ~ ": want a real date as YYYY-MM-DD") }}
    {%- endif -%}
    {{- s -}}
  {%- endif -%}
{%- endif -%}
{%- endmacro %}

{% macro dt_filter(col='dt') -%}
{%- set v = dt_value() | trim -%}
{%- if v == '' -%}true{%- else -%}{{ col }} = cast('{{ v }}' as date){%- endif -%}
{%- endmacro %}

{# on-run-start: fail before any model runs, not halfway through the DAG. Also rejects an empty S3 key id:
   profiles.yml cannot inspect DBT_ENV_SECRET_ values (substituted after rendering), so read it back from the
   created DuckDB secret. The secret itself is redacted by DuckDB, so an empty secret key cannot be seen here;
   compose rejects it earlier (`${S3_SECRET_KEY:?}` fails on empty), and a set-but-empty key id/secret never
   authenticates (HTTP 403/400 on first S3 read). #}
{% macro check_run_vars() -%}
{%- do dt_value() -%}
{%- if execute -%}
  {%- set bad = run_query("select count(*) from duckdb_secrets() where type = 's3' and secret_string like '%;key_id=;%'").columns[0][0] -%}
  {%- if bad > 0 -%}
    {{ exceptions.raise_compiler_error("DBT_ENV_SECRET_S3_ACCESS_KEY must be non-empty") }}
  {%- endif -%}
{%- endif -%}
select 1
{%- endmacro %}
