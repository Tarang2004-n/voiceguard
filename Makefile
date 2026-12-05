# VoiceGuard — common tasks. `make run` needs only Docker; local targets need uv (+ npm for the UI).
SHELL := /bin/bash
COMPOSE := docker compose
UV := uv run --frozen
API := http://localhost:8000
CALLS ?= 5000
LOAD_USERS ?= 20
LOAD_TIME ?= 60s
LOAD_STATS_AT ?= 40  # seconds into the run at which docker stats is sampled (under load)

.PHONY: help run run-local demo test test-backend test-frontend lint train benchmark benchmark-100k load-test down logs clean

help:
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-16s %s\n", $$1, $$2}'

run: ## Build + start Postgres/Redis/API/workers/UI in Docker and run the end-to-end demo
	$(COMPOSE) up -d --build --wait
	$(COMPOSE) exec -T api python scripts/demo.py --base http://localhost:8000 --out /tmp/demo_summary.json
	@echo ""
	@echo "Dashboard: http://localhost:8080   (API key prefilled: demo-admin-key)"
	@echo "API docs : http://localhost:8000/docs"

run-local: ## No Docker: SQLite + inline queue; API serves the built UI on :8000
	uv sync --frozen
	cd frontend && npm ci --no-audit --no-fund && VITE_DEFAULT_API_KEY=demo-admin-key npx vite build
	./scripts/run_local.sh

demo: ## Run the demo against an already running API (default http://localhost:8000)
	$(UV) python scripts/demo.py --base $(API)

test: test-backend test-frontend ## Run all automated tests

test-backend:
	$(UV) pytest -q --tb=short -p no:warnings

test-frontend:
	cd frontend && npx vitest run

lint: ## Ruff (lint + format check) and TypeScript type-check
	$(UV) ruff check src tests scripts
	$(UV) ruff format --check src tests scripts
	cd frontend && npx tsc -b

train: ## Train and evaluate the TF-IDF + LR classifier (writes data/model/)
	$(UV) voiceguard train

benchmark: ## Detector benchmark on CALLS synthetic calls (3 detector configs)
	$(UV) voiceguard benchmark --calls $(CALLS)

benchmark-100k: ## 100,000-call engine benchmark (full detector stack, parallel workers)
	$(UV) voiceguard benchmark --calls 100000 --configs full --workers $$(python3 -c 'import os;print(max(1,(os.cpu_count() or 2)-2))') \
	  --out benchmarks/results/detector_100000calls_full.json

load-test: ## Locust HTTP load test against the running API; saves CSV, docker stats and runtime metrics
	mkdir -p benchmarks/results
	(sleep $(LOAD_STATS_AT); docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' \
	  > benchmarks/results/load_test_docker_stats.csv 2>/dev/null) &
	$(UV) locust -f scripts/locustfile.py --headless -u $(LOAD_USERS) -r 5 -t $(LOAD_TIME) --host $(API) \
	  --csv benchmarks/results/locust --only-summary
	-curl -s -H 'X-API-Key: demo-admin-key' $(API)/api/v1/metrics/runtime > benchmarks/results/load_test_runtime.json

logs:
	$(COMPOSE) logs -f --tail=100

down: ## Stop the Docker stack and any local API started by run-local
	-$(COMPOSE) down
	-@if [ -f .run/api.pid ]; then kill $$(cat .run/api.pid) 2>/dev/null; rm -f .run/api.pid; fi

clean: down ## Also remove Docker volumes, the local SQLite DB and the UI build
	-$(COMPOSE) down -v
	rm -f data/voiceguard.db data/voiceguard.db-shm data/voiceguard.db-wal
	rm -rf frontend/dist
