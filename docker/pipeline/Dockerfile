# syntax=docker/dockerfile:1
# Airflow 3.3.2 / Python 3.12, pinned by digest.
ARG AIRFLOW_IMAGE=apache/airflow:3.3.2-python3.12@sha256:9df9c8be4096b9cc626bd7cb1f2b8c712eef66c59c615f8c7e6200871ca10bd1

# ---- jars: hadoop-aws + matching AWS SDK, checksum-verified, so runtime needs no internet ----
FROM ${AIRFLOW_IMAGE} AS jars
ARG HADOOP_AWS_VERSION=3.3.4
ARG AWS_SDK_VERSION=1.12.262
ARG HADOOP_AWS_SHA256=53f9ae03c681a30a50aa17524bd9790ab596b28481858e54efd989a826ed3a4a
ARG AWS_SDK_SHA256=873fe7cf495126619997bec21c44de5d992544aea7e632fdc77adb1a0915bae5
WORKDIR /jars
RUN curl -fsSL -O "https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-aws/${HADOOP_AWS_VERSION}/hadoop-aws-${HADOOP_AWS_VERSION}.jar" \
 && curl -fsSL -O "https://repo1.maven.org/maven2/com/amazonaws/aws-java-sdk-bundle/${AWS_SDK_VERSION}/aws-java-sdk-bundle-${AWS_SDK_VERSION}.jar" \
 && printf '%s  hadoop-aws-%s.jar\n%s  aws-java-sdk-bundle-%s.jar\n' \
      "${HADOOP_AWS_SHA256}" "${HADOOP_AWS_VERSION}" "${AWS_SDK_SHA256}" "${AWS_SDK_VERSION}" | sha256sum -c -

# ---- base: JRE, python deps (Airflow constraints), isolated dbt venv ----
FROM ${AIRFLOW_IMAGE} AS base
ARG AIRFLOW_VERSION=3.3.2
ARG PYTHON_VERSION=3.12
# Debian-security keeps only the current build; bump this when apt reports it gone.
ARG JRE_VERSION=17.0.21+9-1~deb12u1
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends "openjdk-17-jre-headless=${JRE_VERSION}" \
 && apt-get clean && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /data /opt/pipeline /opt/dbt-venv /opt/airflow/auth && chown airflow:0 /data /opt/pipeline /opt/dbt-venv /opt/airflow/auth
ENV JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
USER airflow
ENV PYSPARK_JARS=/home/airflow/.local/lib/python3.12/site-packages/pyspark/jars
RUN --mount=type=bind,source=requirements.txt,target=/tmp/req/requirements.txt     --mount=type=bind,source=requirements-dbt.txt,target=/tmp/req/requirements-dbt.txt     pip install --no-cache-dir -r /tmp/req/requirements.txt       --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt"  && python -m venv /opt/dbt-venv  && /opt/dbt-venv/bin/pip install --no-cache-dir -r /tmp/req/requirements-dbt.txt
COPY --from=jars --chown=airflow:0 /jars/*.jar ${PYSPARK_JARS}/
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
# Airflow's entrypoint would treat `pytest` as an airflow subcommand.
ENTRYPOINT []
CMD ["pytest", "tests/", "-q"]

# ---- runtime (final stage = default build target) ----
FROM base AS runtime
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
  CMD python -c "import pipeline.storage" || exit 1
