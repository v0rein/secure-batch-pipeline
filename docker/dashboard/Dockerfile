# syntax=docker/dockerfile:1
# Python 3.12 slim, pinned by tag+digest in a literal FROM (Dependabot's docker updater does not resolve ARG-held refs).
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS base
# Debian-security fixes the pinned digest predates (Trivy gate: fixable HIGH/CRITICAL).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && apt-get clean && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
RUN --mount=type=bind,source=requirements-dashboard.txt,target=/tmp/requirements-dashboard.txt \
    pip install --no-cache-dir -r /tmp/requirements-dashboard.txt
# STREAMLIT_SERVER_ADDRESS=0.0.0.0 is container-internal; compose publishes the port on 127.0.0.1 only.
ENV PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none \
    STREAMLIT_CLIENT_SHOWERRORDETAILS=none \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501
COPY dashboard/ dashboard/

# ---- test: `make test-dashboard` = `docker build --target test`. Pytest runs during the build; the `tests` job in CI builds this stage via `make test`. ----
FROM base AS test
ENV DASHBOARD_STRICT=1
RUN --mount=type=bind,source=requirements-dashboard.txt,target=/tmp/req/requirements-dashboard.txt \
    --mount=type=bind,source=requirements-dashboard-dev.txt,target=/tmp/req/requirements-dashboard-dev.txt \
    pip install --no-cache-dir -r /tmp/req/requirements-dashboard-dev.txt
COPY tests/unit/test_dashboard_queries.py tests/unit/
# Imports fail the build on a broken install (streamlit is otherwise never imported at build); any skip fails it too.
RUN python -c "import duckdb, pandas, streamlit" \
 && pytest tests/unit/test_dashboard_queries.py -q -rs -p no:cacheprovider --junitxml=/tmp/r.xml \
 && grep -q 'skipped="0"' /tmp/r.xml

# ---- runtime (final stage = default build target); the only healthcheck definition ----
FROM base AS runtime
USER 10001
EXPOSE 8501
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)"]
CMD ["streamlit", "run", "dashboard/app.py"]
