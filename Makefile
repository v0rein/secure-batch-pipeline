SHELL := /bin/bash
export MSYS_NO_PATHCONV := 1
DEMO_DATE ?= $(shell sed -n 's/^DEMO_DATE=//p' .env.example)

.env:
	cp .env.example .env
	echo "AIRFLOW_FERNET_KEY=$$(head -c32 /dev/urandom | base64 | tr '+/' '-_')" >> .env

test: .env
	docker compose run --rm --no-deps --build pipeline pytest tests/ -q

demo: .env
	MODE=demo docker compose up -d --build --wait
	docker compose exec -T airflow-scheduler airflow dags unpause gharchive_daily
	@echo "Catchup run for $(DEMO_DATE) starts now (6 hourly files, MODE=demo)."
	@echo "Watch: http://127.0.0.1:8080  |  docker compose logs -f airflow-scheduler"
	@echo "MinIO console: http://127.0.0.1:9001"

full: .env
	MODE=full docker compose up -d --build --wait
	docker compose exec -T airflow-scheduler airflow dags unpause gharchive_daily
	@echo "7 daily runs (24 hourly files each) execute serially from $(DEMO_DATE)."
	@echo "Watch: http://127.0.0.1:8080"

down:
	docker compose down -v

.PHONY: test demo full down
