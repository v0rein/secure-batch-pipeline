test:
	docker compose run --rm --no-deps pipeline pytest tests/ -q

.PHONY: test
