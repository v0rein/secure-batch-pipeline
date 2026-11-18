{# `dt` comes from `--vars '{dt: 2026-01-15}'`, parsed as a YAML date, so always cast. No var = all partitions. #}
{% macro dt_filter(col='dt') -%}
{%- if var('dt', none) is none -%}true{%- else -%}{{ col }} = cast('{{ var("dt") }}' as date){%- endif -%}
{%- endmacro %}
