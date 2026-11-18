import argparse
import re
import logging
import os
import sys
from dataclasses import dataclass

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import MapType, StringType

from spark.contract import KNOWN_EXTRA, REQUIRED, SCHEMA, ContractViolation, type_mismatches

log = logging.getLogger(__name__)


@dataclass
class CleanResult:
    good: int
    rejected: int
    extra_field_rows: int


def clean(spark, in_path, out_path, quarantine_path, dt, max_reject_rate=0.01):
    raw = spark.read.text(in_path).withColumnRenamed("value", "raw")
    # ponytail: Python UDF for exact JSON types; swap for native SQL if volume needs it.
    mism = F.udf(type_mismatches, StringType())
    p = raw.select(
        "raw",
        F.from_json("raw", SCHEMA).alias("e"),
        F.from_json("raw", MapType(StringType(), StringType())).alias("m"),
        mism("raw").alias("tm"),
    )
    missing = F.concat_ws(",", *[F.when(F.col(f"e.{c}").isNull(), F.lit(c)) for c in REQUIRED])
    p = p.withColumn("reason", F.when(F.col("e").isNull(), F.lit("unparseable"))
                     .when(F.col("tm").isNotNull(), F.concat(F.lit("type_mismatch:"), F.col("tm")))
                     .when(missing != "", F.concat(F.lit("null_required:"), missing))).cache()
    try:
        bad = p.filter("reason IS NOT NULL").select("raw", "reason")
        ok = p.filter("reason IS NULL")
        known = F.array(*[F.lit(n) for n in SCHEMA.fieldNames() + KNOWN_EXTRA])
        extra = ok.filter(F.size(F.array_except(F.map_keys("m"), known)) > 0).count()
        rejected = bad.count()
        total = p.count()

        # Write straight to <path>/dt=<dt> with overwrite: replaces the dir even when empty.
        # (Dynamic partition overwrite would leave a stale partition when no rows arrive.)
        bad.write.mode("overwrite").parquet(f"{quarantine_path}/dt={dt}")
        if rejected:
            log.warning("rejected %d of %d rows for dt=%s", rejected, total, dt)
        if total and rejected / total > max_reject_rate:
            raise ContractViolation(f"{rejected}/{total} rows rejected > {max_reject_rate}")

        good = ok.select(
            "e.id", "e.type",
            F.col("e.actor.id").alias("actor_id"), F.col("e.actor.login").alias("actor_login"),
            F.col("e.repo.id").alias("repo_id"), F.col("e.repo.name").alias("repo_name"),
            F.col("e.public").alias("public"), "e.created_at",
        ).dropDuplicates(["id"])
        n = good.count()
        good.write.mode("overwrite").parquet(f"{out_path}/dt={dt}")
        log.info("dt=%s good=%d rejected=%d extra_field_rows=%d", dt, n, rejected, extra)
        return CleanResult(n, rejected, extra)
    finally:
        p.unpersist()


def build_session():
    # ponytail: local mode runs everything in the driver JVM; the 1g default OOMs on real
    # hourly files (gzip is unsplittable), and local[*] runs one memory-hungry parquet writer per core.
    # Tune via SPARK_DRIVER_MEMORY / SPARK_CORES; move to a cluster for more.
    b = (SparkSession.builder.appName("clean")
         .master(f"local[{os.environ.get('SPARK_CORES', '2')}]")
         .config("spark.driver.memory", os.environ.get("SPARK_DRIVER_MEMORY", "4g")))
    ep = os.environ.get("S3_ENDPOINT_URL")
    if ep:
        # ponytail: hadoop-aws 3.3.4 + aws-java-sdk-bundle 1.12.262 jars are baked into the image
        # (docker/pipeline/Dockerfile) so runtime needs no internet; bump with pyspark's Hadoop.
        b = (b.config("spark.hadoop.fs.s3a.endpoint", ep)
             .config("spark.hadoop.fs.s3a.path.style.access", "true")
             .config("spark.hadoop.fs.s3a.connection.ssl.enabled", str(ep.startswith("https")).lower())
             .config("spark.hadoop.fs.s3a.aws.credentials.provider",
                     "com.amazonaws.auth.EnvironmentVariableCredentialsProvider"))
    return b.getOrCreate()


def _dt(v):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise argparse.ArgumentTypeError(f"bad --dt {v!r}, want YYYY-MM-DD")
    from datetime import date
    try:
        date.fromisoformat(v)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))
    return v


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--dt", required=True, type=_dt)
    a.add_argument("--in", dest="in_path", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--quarantine", required=True)
    a.add_argument("--max-reject-rate", type=float, default=0.01)
    args = a.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    try:
        r = clean(build_session(), args.in_path, args.out, args.quarantine, args.dt,
                  args.max_reject_rate)
    except ContractViolation as e:
        log.error("contract violation: %s", e)
        return 1
    log.info("done %s", r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
