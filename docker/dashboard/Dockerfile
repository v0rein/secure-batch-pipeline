# syntax=docker/dockerfile:1
# Python 3.12 slim, pinned by digest.
ARG PYTHON_IMAGE=python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

FROM ${PYTHON_IMAGE} AS base
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
RUN --mount=type=bind,source=requirements-dashboard.txt,target=/tmp/requirements-dashboard.txt \
    pip install --no-cache-dir -r /tmp/requirements-dashboard.txt
ENV PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501
COPY dashboard/ dashboard/

# ---- test: `docker build --target test` runs the dashboard unit tests ----
FROM base AS test
RUN pip install --no-cache-dir pytest==9.2.0
COPY tests/unit/test_dashboard_queries.py tests/unit/
RUN pytest tests/unit/test_dashboard_queries.py -q -p no:cacheprovider

# ---- runtime (final stage = default build target) ----
FROM base AS runtime
USER 10001
EXPOSE 8501
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)"]
CMD ["streamlit", "run", "dashboard/app.py"]
