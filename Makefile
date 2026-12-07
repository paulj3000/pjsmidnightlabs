# Pjs Midnight Labs V2 — developer commands.
PYTHON ?= python3
SAM ?= sam
STACK ?= pjsmidnightlabs-prod
ENV ?= prod
REGION ?= us-west-1

.PHONY: help install dev dev-api dev-web lint format test test-backend test-frontend test-e2e build check sam-validate sam-build audit clean

help:
	@echo "make install    Install Python and Node dependencies"
	@echo "make dev        Run local API (in-memory AWS) + Vite dev server with mock auth"
	@echo "make lint       Ruff, ESLint, Prettier check, TypeScript"
	@echo "make format     Auto-format Python and frontend code"
	@echo "make test       Backend/SDK/migration pytest + Vitest"
	@echo "make test-e2e   Playwright end-to-end tests (local API, no AWS)"
	@echo "make build      Production frontend build (requires VITE_* variables)"
	@echo "make check      lint + test + template validation + frontend build (mock config)"
	@echo "make sam-build  Validate and build the SAM application"

install:
	$(PYTHON) -m pip install -r requirements-dev.txt
	npm ci

dev:
	@echo "Local API: http://127.0.0.1:8787   Web: http://localhost:5173   (mock sign-up code: 123456)"
	@trap 'kill 0' INT TERM; $(PYTHON) scripts/local_api.py --port 8787 & npm run dev:mock --workspace frontend; wait

dev-api:
	$(PYTHON) scripts/local_api.py --port 8787

dev-web:
	npm run dev:mock --workspace frontend

lint:
	ruff check .
	ruff format --check .
	npm run lint --workspace frontend -- --max-warnings 0
	npm run format:check --workspace frontend
	npm run typecheck --workspace frontend

format:
	ruff check . --fix
	ruff format .
	npm run format --workspace frontend

test: test-backend test-frontend

test-backend:
	$(PYTHON) -m pytest

test-frontend:
	npm run test --workspace frontend

test-e2e:
	npm run test:e2e --workspace frontend

build:
	npm run build --workspace frontend

check: lint test sam-validate
	cd frontend && VITE_API_URL=https://example.execute-api.us-west-1.amazonaws.com \
	  VITE_REPORT_API_URL=https://example.execute-api.us-west-1.amazonaws.com/v1/report \
	  VITE_AWS_REGION=us-west-1 VITE_COGNITO_USER_POOL_ID=us-west-1_EXAMPLE \
	  VITE_COGNITO_USER_POOL_CLIENT_ID=exampleclientid npm run build

sam-validate:
	cfn-lint template.yaml

sam-build: sam-validate
	$(SAM) validate --lint --region $(REGION)
	$(SAM) build

# Deployment is intentionally manual and requires explicit owner authorization.
# See docs/deployment/aws.md before running `sam deploy`.

audit:
	npm audit --audit-level=high
	$(PYTHON) -m pip_audit -r requirements-dev.txt || true

clean:
	rm -rf .aws-sam frontend/dist frontend/test-results frontend/playwright-report .pytest_cache .ruff_cache
