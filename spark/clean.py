import argparse
import logging
import os
import sys
from dataclasses import dataclass

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import MapType, StringType

from spark.contract import REQUIRED, SCHEMA, ContractViolation

log = logging.getLogger(__name__)

# ponytail: with hadoop-aws 3.3.4 matching pyspark 3.5.x bundled Hadoop; bump together.
HADOOP_AWS = "org.apache.hadoop:hadoop-aws:3.3.4"


@dataclass
class CleanResult:
    good: int
    rejected: int
    extra_field_rows: int


def clean(spark, in_path, out_path, quarantine_path, dt, max_reject_rate=0.01):
    spark.conf.set("spark.sql.sources.partitionOverwriteMode", "dynamic")
    raw = spark.read.text(in_path).withColumnRenamed("value", "raw")
    p = raw.select(
        "raw",
        F.from_json("raw", SCHEMA).alias("e"),
        F.from_json("raw", MapType(StringType(), StringType())).alias("m"),
    )
    missing = F.concat_ws(",", *[F.when(F.col(f"e.{c}").isNull(), F.lit(c)) for c in REQUIRED])
    p = p.withColumn("reason", F.when(F.col("e").isNull(), F.lit("unparseable"))
                     .when(missing != "", F.concat(F.lit("null_required:"), missing))).cache()

    bad = p.filter("reason IS NOT NULL").select("raw", "reason")
    ok = p.filter("reason IS NULL")
    top = F.array(*[F.lit(f.name) for f in SCHEMA.fields])
    extra = ok.filter(F.size(F.array_except(F.map_keys("m"), top)) > 0).count()
    rejected = bad.count()
    total = p.count()

    def write(df, path):
        (df.withColumn("dt", F.lit(dt)).write.mode("overwrite")
           .partitionBy("dt").parquet(path))

    write(bad, quarantine_path)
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
    write(good, out_path)
    log.info("dt=%s good=%d rejected=%d extra_field_rows=%d", dt, n, rejected, extra)
    p.unpersist()
    return CleanResult(n, rejected, extra)


def build_session():
    b = SparkSession.builder.appName("clean")
    ep = os.environ.get("S3_ENDPOINT_URL")
    if ep:
        b = (b.config("spark.jars.packages", HADOOP_AWS)
             .config("spark.hadoop.fs.s3a.endpoint", ep)
             .config("spark.hadoop.fs.s3a.path.style.access", "true")
             .config("spark.hadoop.fs.s3a.connection.ssl.enabled", str(ep.startswith("https")).lower())
             .config("spark.hadoop.fs.s3a.aws.credentials.provider",
                     "org.apache.hadoop.fs.s3a.EnvironmentVariableCredentialsProvider"))
    return b.getOrCreate()


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--dt", required=True)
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
