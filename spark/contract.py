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
