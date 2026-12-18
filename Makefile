# Makefile
# Wraps the exact, correct connection details for every recurring command,
# so passwords and hostnames are never hand-typed or copy-pasted again.
#
# Two hostnames matter and are never interchangeable:
#   - "postgres"  resolves only inside the Docker Compose network
#                 (used by targets that run via `docker compose exec`)
#   - "localhost" resolves only from the host shell, via the published port
#                 (used by targets that run pytest/alembic directly on host)
#
# NOTE: Makefile recipe lines must be indented with a literal TAB character,
# not spaces. If `make` reports "missing separator", re-indent with Tab.

POSTGRES_PASSWORD := $(shell grep '^POSTGRES_PASSWORD=' .env | cut -d= -f2)
POSTGRES_HOST_PORT ?= $(or $(shell grep '^POSTGRES_HOST_PORT=' .env | cut -d= -f2),5432)

TEST_DB_URL := postgresql+psycopg://recon_app:$(POSTGRES_PASSWORD)@localhost:$(POSTGRES_HOST_PORT)/recon_test

# Passed through the environment, not the command line, so the password is never echoed.
test-integration golden golden-slow review bench coverage: export TEST_DATABASE_URL = $(TEST_DB_URL)
migrate-test: export DATABASE_URL = postgresql+psycopg://recon_app:$(POSTGRES_PASSWORD)@postgres:5432/recon_test

.PHONY: up down build migrate migrate-test psql psql-test \
        fmt lint typecheck test test-integration check api-key \
        golden golden-slow review golden-manifest seed bench coverage \
        deploy-data \
        web-install web-dev web-check api-types docs demo demo-keys demo-fresh

up:
	docker compose up -d

down:
	docker compose down

build:
	docker compose up -d --build

## The whole system with six weeks of demonstration data. The first start takes a few minutes;
## the API keys are printed when the data is ready.
demo:
	docker compose --profile demo up -d --build
	docker compose logs -f --no-log-prefix demo

## New secrets for the three demo API keys, for when the first printout is gone.
demo-keys:
	docker compose exec api python -m recon.cli.seed --new-keys

## Deletes every database row and uploaded file, then loads demonstration data ending now.
demo-fresh:
	@printf 'This deletes the recon database, the test database and all uploads. Type yes: '; \
		read answer; [ "$$answer" = yes ]
	docker compose --profile demo down -v
	$(MAKE) demo
	$(MAKE) migrate-test

## Applies migrations to the main app database (compose also does this on every start). Runs inside the api
## container, so "postgres" resolves correctly — no host/localhost
## confusion possible.
migrate:
	docker compose exec api alembic upgrade head

## Creates (idempotently) and migrates the test-only database. Still runs
## inside the api container via exec, with only the dbname overridden —
## this avoids the host DNS problem entirely, for both creation and
## migration.
migrate-test:
	docker compose exec postgres psql -U recon_app -d recon \
		-c "CREATE DATABASE recon_test OWNER recon_app;" || true
	docker compose exec -e DATABASE_URL api alembic upgrade head

api-key:
	docker compose exec api python -m recon.cli.create_api_key --name $(NAME) --role $(ROLE)

psql:
	docker compose exec postgres psql -U recon_app -d recon

psql-test:
	docker compose exec postgres psql -U recon_app -d recon_test

fmt:
	black .

lint:
	ruff check .

typecheck:
	mypy

test:
	pytest -q

## Runs from HOST (pytest has to), so this is the one place "localhost"
## is correct rather than "postgres".
test-integration:
	pytest -q -m integration -v

check: fmt lint typecheck test

## The golden gate (A8.3): regenerates the planted dataset, runs it through the real
## pipeline and fails if any scenario's outcome differs from data/golden/manifest.json.
golden:
	pytest -q -m "golden and not slow"

## The slow golden tests: the gate at 20 times the data, and the full review. CI runs them.
golden-slow:
	pytest -q -m "golden and slow"

## The Finance Ops Review: accuracy, speed, auditability and resilience, scored.
review:
	python -m recon.cli.review --scale $(or $(SCALE),20)

## Rewrite the committed manifest after an intended change to the generator.
golden-manifest:
	python -m recon.cli.golden --write-manifest

## Demo data through the real pipeline (inside the api container). SCALE multiplies volume.
seed:
	docker compose exec api python -m recon.cli.seed --scale $(or $(SCALE),1) --weeks $(or $(WEEKS),1)

## Pipeline benchmark against the A6.1 targets; results land in docs/benchmarks/pipeline/.
bench:
	python -m recon.cli.benchmark --scale $(or $(SCALE),20) \
		--output docs/benchmarks/pipeline/scale-$(or $(SCALE),20).json

coverage:
	pytest -q --cov=recon --cov-report=term-missing --cov-fail-under=80

## The web dashboard (frontend/). `web-dev` proxies /api to the engine on localhost:8000.
web-install:
	cd frontend && npm ci

web-dev:
	cd frontend && npm run dev

web-check:
	cd frontend && npm run check && npm run build

## Fresh demonstration data for the hosted database in TARGET_DATABASE_URL. Asks before replacing.
deploy-data:
	docker build -f docker/api.Dockerfile -t recon-api .
	scripts/deploy/load_demo.sh

## Regenerate the dashboard's API types after a backend change.
api-types:
	python scripts/export_openapi.py
	cd frontend && npm run gen:api

## Code-level documentation for every public module (pdoc), written to docs/code/ (not committed).
docs:
	python -m pdoc -o docs/code --no-search --no-show-source recon
