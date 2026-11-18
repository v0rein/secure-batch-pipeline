SHELL := /bin/bash
export MSYS_NO_PATHCONV := 1
# Compose reads .env, so the echo does too once it exists (.env.example before the first run).
DEMO_DATE ?= $(shell f=.env; [ -f .env ] || f=.env.example; sed -n 's/^DEMO_DATE=//p' $$f)

# .env = .env.example (minus the three fixed dev credentials) + per-clone random secrets, including the S3 key pair
# and the Postgres password (alphanumeric only: the password sits in a connection URL). Built in a temp file and moved
# into place so a failure can never leave a partial .env (which make would then treat as up to date).
.env:
	@set -o pipefail; umask 077; t=$$(mktemp .env.XXXXXX) || exit 1; \
	rand() { head -c32 /dev/urandom | base64 | tr -d '\n'; }; \
	{ grep -vE '^(S3_ACCESS_KEY|S3_SECRET_KEY|POSTGRES_PASSWORD)=' .env.example; \
	  echo "S3_ACCESS_KEY=s3$$(rand | tr -d '=+/' | tr 'A-Z' 'a-z' | head -c20)"; \
	  echo "S3_SECRET_KEY=$$(rand | tr -d '=+/')"; \
	  echo "POSTGRES_PASSWORD=$$(rand | tr -d '=+/')"; \
	  echo "AIRFLOW_FERNET_KEY=$$(rand | tr '+/' '-_')"; \
	  echo "AIRFLOW_API_SECRET=$$(rand)"; \
	  echo "AIRFLOW_JWT_SECRET=$$(rand)"; \
	  echo "AIRFLOW_ADMIN_PASSWORD=$$(rand | tr -d '=+/')"; \
	} > $$t && mv $$t .env || { rm -f $$t; exit 1; }

# -rs prints skip reasons: the dashboard tests skip in the pipeline image and really run in test-dashboard.
test: .env test-dashboard
	docker compose run --rm --no-deps --build pipeline pytest tests/ -q -rs

# Builds the dashboard image's test stage (pytest runs during the build and fails it on any skip/failure). CI (`tests` job, via `make test`) builds this stage too.
test-dashboard:
	docker build --target test -f docker/dashboard/Dockerfile .

# demo and full both start from `down -v`: a DAG run that already succeeded with the other mode's
# hour range is never re-run, so switching modes would silently leave partial (demo then full)
# or oversized data for DEMO_DATE. Dropping the volumes is the simplest correct reset.
demo: .env down
	MODE=demo docker compose up -d --build --wait
	$(UNPAUSE)
	@echo "Run for $(DEMO_DATE) starts now (6 hourly files, MODE=demo)."
	@echo "Watch: http://127.0.0.1:8080  |  docker compose logs -f airflow-scheduler"

full: .env down
	MODE=full docker compose up -d --build --wait
	$(UNPAUSE)
	@echo "7 daily runs (24 hourly files each) execute serially from $(DEMO_DATE); timings and row counts: docs/measurements.md."
	@echo "Watch: http://127.0.0.1:8080"

down:
	docker compose down -v

# Scheduler is healthy before dag-processor has parsed the DAG, so unpause needs bounded retries.
define UNPAUSE
@for i in $$(seq 1 30); do \
	  docker compose exec -T airflow-scheduler airflow dags unpause gharchive_daily && exit 0; \
	  sleep 2; \
	done; echo "gharchive_daily was not parsed in time" >&2; exit 1
endef

# Same pinned actionlint image as CI (keep the digest in step with .github/workflows/ci.yml).
lint-ci:
	docker run --rm -v "$$PWD:/repo:ro" -w /repo rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667

# Fails on expired, malformed or over-long .trivyignore entries (CI runs the same script).
trivyignore:
	python3 scripts/check_trivyignore.py .trivyignore

.PHONY: test test-dashboard lint-ci trivyignore demo full down
