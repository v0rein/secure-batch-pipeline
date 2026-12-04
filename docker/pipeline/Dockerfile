# syntax=docker/dockerfile:1
# Airflow 3.3.2 / Python 3.12 slim, pinned by tag+digest in the two literal FROM lines below (Dependabot's docker updater
# only rewrites literal FROM refs, not ARG-held ones; a test keeps the two lines identical). The slim variant has no
# provider packages (ray, litellm, authlib, ... and their jars/CVEs); the DAG uses only airflow.providers.standard,
# and Postgres access comes from psycopg2-binary in requirements.txt.

# ---- jars: hadoop-aws + AWS SDK bundle, checksum-verified, so runtime needs no internet ----
# hadoop-aws 3.3.4 was built against sdk 1.12.262; 1.12.797 (same 1.12 line) removes its bundled netty/jackson CVEs.
FROM apache/airflow:slim-3.3.2-python3.12@sha256:a54e7bd6c4d7a17e55cd14b0ead257877b8f8111680d2692cbdba2ff32bd3ff3 AS jars
ARG HADOOP_AWS_VERSION=3.3.4
ARG AWS_SDK_VERSION=1.12.797
ARG HADOOP_AWS_SHA256=53f9ae03c681a30a50aa17524bd9790ab596b28481858e54efd989a826ed3a4a
ARG AWS_SDK_SHA256=251115656f2b66ad644b6fc69152db5275ed26d8747fecabe59ac59bc1a4b42b
WORKDIR /jars
# jars.txt: `<maven path> <sha256>` for the Spark-bundled libs replaced below with fixed releases (netty, snappy, lz4, jackson, gson).
COPY docker/pipeline/jars.txt /tmp/jars.txt
# --retry: Maven Central answers 429 often enough to red a run on its own (seen three times on 2026-12-04).
RUN curl -fsSL --retry 6 --retry-delay 5 --retry-all-errors -O "https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-aws/${HADOOP_AWS_VERSION}/hadoop-aws-${HADOOP_AWS_VERSION}.jar" \
 && curl -fsSL --retry 6 --retry-delay 5 --retry-all-errors -O "https://repo1.maven.org/maven2/com/amazonaws/aws-java-sdk-bundle/${AWS_SDK_VERSION}/aws-java-sdk-bundle-${AWS_SDK_VERSION}.jar" \
 && printf '%s  hadoop-aws-%s.jar\n%s  aws-java-sdk-bundle-%s.jar\n' \
      "${HADOOP_AWS_SHA256}" "${HADOOP_AWS_VERSION}" "${AWS_SDK_SHA256}" "${AWS_SDK_VERSION}" > /tmp/sums \
 && while read -r path sha; do curl -fsSL --retry 6 --retry-delay 5 --retry-all-errors -O "https://repo1.maven.org/maven2/${path}"; echo "${sha}  ${path##*/}" >> /tmp/sums; done < /tmp/jars.txt \
 && sha256sum -c /tmp/sums

# ---- base: JRE, python deps (Airflow constraints), isolated dbt venv ----
FROM apache/airflow:slim-3.3.2-python3.12@sha256:a54e7bd6c4d7a17e55cd14b0ead257877b8f8111680d2692cbdba2ff32bd3ff3 AS base
ARG AIRFLOW_VERSION=3.3.2
ARG PYTHON_VERSION=3.12
# Debian-security keeps only the current build; bump this when apt reports it gone.
ARG JRE_VERSION=17.0.21.1+2-1~deb12u1
USER root
# `apt-get upgrade` pulls the Debian-security fixes the pinned base digest predates (Trivy gate: fixable HIGH/CRITICAL).
# /usr/bin/docker (Go CLI in the Airflow image, stdlib CVEs) is unused: no task ever shells out to docker.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends "openjdk-17-jre-headless=${JRE_VERSION}" \
 && apt-get clean && rm -rf /var/lib/apt/lists/* /usr/bin/docker \
 && mkdir -p /data /opt/pipeline /opt/dbt-venv /opt/airflow/auth && chown airflow:0 /data /opt/pipeline /opt/dbt-venv /opt/airflow/auth
ENV JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
USER airflow
ENV PYSPARK_JARS=/home/airflow/.local/lib/python3.12/site-packages/pyspark/jars
RUN --mount=type=bind,source=requirements.txt,target=/tmp/req/requirements.txt     --mount=type=bind,source=requirements-dbt.txt,target=/tmp/req/requirements-dbt.txt     pip install --no-cache-dir -r /tmp/req/requirements.txt       --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt"  && python -m venv /opt/dbt-venv  && /opt/dbt-venv/bin/pip install --no-cache-dir -r /tmp/req/requirements-dbt.txt
# Unconstrained on purpose (Airflow's constraints pin the vulnerable releases): pip 26.3 vendors fixed msgpack/urllib3/certifi;
# urllib3/certifi/dnspython bumped to the fixed releases. uv and prek (Airflow's dev tooling, unused here) are removed.
RUN pip install --no-cache-dir "pip==26.3" "urllib3==2.8.0" "certifi==2026.10.23" "dnspython==2.9.2" \
 && pip uninstall -y uv prek && rm -rf /home/airflow/.local/share/uv
# Spark 3.5.9 bundles jars for subsystems this local-mode job never starts (Mesos, Kubernetes, Hive/Thrift server, ZooKeeper HA,
# Derby): removed, with their CVEs (hive-*.jar includes hive-storage-api: only ORC needs it and the job reads and writes Parquet). Netty/snappy/lz4/jackson/gson get fixed releases from the jars stage (jars.txt).
RUN cd "${PYSPARK_JARS}" \
 && rm -f mesos-*.jar spark-mesos_*.jar spark-kubernetes_*.jar kubernetes-*.jar okhttp-*.jar okio-*.jar \
          spark-hive-thriftserver_*.jar spark-hive_*.jar hive-*.jar libthrift-*.jar derby-*.jar jline-*.jar \
          zookeeper-*.jar zookeeper-jute-*.jar curator-*.jar \
          netty-*-4.1.96.Final*.jar snappy-java-1.1.10.5.jar lz4-java-1.8.0.jar gson-2.2.4.jar \
          jackson-core-2.15.2.jar jackson-databind-2.15.2.jar jackson-annotations-2.15.2.jar jackson-dataformat-yaml-2.15.2.jar \
          jackson-datatype-jsr310-2.15.2.jar jackson-module-scala_2.12-2.15.2.jar
COPY --from=jars --chown=airflow:0 /jars/*.jar ${PYSPARK_JARS}/
# Post-condition: `rm -f` on a glob that stops matching is silent, which would leave old and new copies of a library on
# the classpath. Fail the build if an old version survives or two versions of one artifact sit side by side
# (artifact id = file name with its version token cut out, so platform classifiers stay distinct).
RUN cd "${PYSPARK_JARS}" \
 && if ls | grep -E '^(netty-.*-4[.]1[.]96|snappy-java-1[.]1[.]10[.]5|lz4-java-1[.]8[.]0|gson-2[.]2[.]4|jackson-.*-2[.]15[.]2)'; then echo "old jar left behind" >&2; exit 1; fi \
 && dups=$(ls *.jar | sed -E 's/-[0-9][0-9A-Za-z._]*(-|[.]jar)/\1/' | sort | uniq -d) \
 && if [ -n "$dups" ]; then echo "duplicate artifacts: $dups" >&2; exit 1; fi
# DuckDB httpfs (S3 reads) is downloaded here, once, into ~/.duckdb/extensions; dbt then only LOADs it, so
# the running stack needs no internet. DuckDB verifies the extension signature on install/load.
RUN /opt/dbt-venv/bin/python -c "import duckdb; duckdb.install_extension('httpfs')"

WORKDIR /opt/pipeline
ENV PYTHONPATH=/opt/pipeline:/opt/pipeline/src \
    AIRFLOW__CORE__DAGS_FOLDER=/opt/pipeline/dags \
    AIRFLOW__CORE__LOAD_EXAMPLES=false \
    SPARK_LOCAL_DIRS=/tmp \
    JAVA_TOOL_OPTIONS=-Dorg.xerial.snappy.tempdir=/spark-tmp
COPY --chown=airflow:0 src/ src/
COPY --chown=airflow:0 spark/ spark/
COPY --chown=airflow:0 dags/ dags/
COPY --chown=airflow:0 dbt/ dbt/

# ---- test: base + pytest + tests ----
FROM base AS test
ARG AIRFLOW_VERSION=3.3.2
ARG PYTHON_VERSION=3.12
RUN --mount=type=bind,source=requirements.txt,target=/tmp/req/requirements.txt     --mount=type=bind,source=requirements-dev.txt,target=/tmp/req/requirements-dev.txt     pip install --no-cache-dir -r /tmp/req/requirements-dev.txt       --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt"
COPY --chown=airflow:0 pytest.ini Makefile docker-compose.yml ./
COPY --chown=airflow:0 docker/ docker/
COPY --chown=airflow:0 tests/ tests/
# Static guardrail tests read these (terraform, workflows, trivyignore script, SECURITY.md).
COPY --chown=airflow:0 terraform/ terraform/
COPY --chown=airflow:0 scripts/ scripts/
COPY --chown=airflow:0 .github/ .github/
COPY --chown=airflow:0 .trivyignore SECURITY.md ./
# Airflow's entrypoint would treat `pytest` as an airflow subcommand.
ENTRYPOINT []
CMD ["pytest", "tests/", "-q"]

# ---- runtime (final stage = default build target) ----
FROM base AS runtime
# pip is build tooling: three copies (system, user, dbt venv) vendor setuptools 70.3.0's pkg_resources (CVE-2025-47273,
# fixed in setuptools 78.1.1, which pip has not adopted) and old bundled libs. Nothing at runtime installs packages.
USER root
RUN rm -rf /usr/python/lib/python3.12/site-packages/pip /usr/python/lib/python3.12/site-packages/pip-*.dist-info \
 && rm -f /usr/python/bin/pip /usr/python/bin/pip3 /usr/python/bin/pip3.12
USER airflow
RUN python -m pip uninstall -y pip && /opt/dbt-venv/bin/python -m pip uninstall -y pip
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
  CMD python -c "import pipeline.storage" || exit 1
