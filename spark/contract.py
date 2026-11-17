from pyspark.sql.types import (BooleanType, LongType, StringType, StructField,
                               StructType, TimestampType)


class ContractViolation(Exception):
    pass


SCHEMA = StructType([
    StructField("id", StringType()),
    StructField("type", StringType()),
    StructField("actor", StructType([
        StructField("id", LongType()),
        StructField("login", StringType()),
    ])),
    StructField("repo", StructType([
        StructField("id", LongType()),
        StructField("name", StringType()),
    ])),
    StructField("public", BooleanType()),  # optional
    StructField("created_at", TimestampType()),
])

# dotted paths into SCHEMA that must be non-null
REQUIRED = ["id", "type", "actor.id", "actor.login", "repo.id", "repo.name", "created_at"]

# Top-level keys GH Archive always sends; known, so they do not count as "extra".
KNOWN_EXTRA = ["payload", "org"]

# Type rule: a contract field that is present and non-null must carry the exact JSON
# type (string / integer / boolean). from_json alone coerces "123" -> long and
# "maybe" -> null, so types are checked on the parsed JSON itself. Absent/null is
# left to the REQUIRED null check (optional `public` may be absent).
TYPES = {
    "id": "str", "type": "str", "actor.id": "int", "actor.login": "str",
    "repo.id": "int", "repo.name": "str", "created_at": "str", "public": "bool",
}


def type_mismatches(raw):
    import json
    try:
        doc = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    bad = []
    for path, t in TYPES.items():
        v = doc
        for k in path.split("."):
            v = v.get(k) if isinstance(v, dict) else None
        if v is None:
            continue
        ok = (isinstance(v, str) if t == "str" else
              isinstance(v, bool) if t == "bool" else
              isinstance(v, int) and not isinstance(v, bool))
        if not ok:
            bad.append(path)
    return ",".join(bad) or None
