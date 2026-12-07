# Pjs Midnight Labs V2 — developer commands.
PYTHON ?= python3

.PHONY: help install dev dev-api dev-web lint format test test-backend test-frontend test-infra test-e2e build check infra-check sandbox audit clean

help:
	@echo "make install    Install Python and Node dependencies"
	@echo "make dev        Run local API (in-memory AWS) + Vite dev server with mock auth"
	@echo "make lint       Ruff, ESLint, Prettier check, TypeScript"
	@echo "make format     Auto-format Python and frontend code"
	@echo "make test       Backend/SDK/migration pytest, Vitest, infrastructure (CDK) tests"
	@echo "make test-e2e   Playwright end-to-end tests (local API, no AWS)"
	@echo "make build      Production frontend build (needs frontend/amplify_outputs.json or VITE_* variables)"
	@echo "make check      lint + test + infrastructure checks + frontend build (placeholder config)"
	@echo "make sandbox    Personal Amplify cloud sandbox (needs AWS credentials; creates resources)"

install:
	$(PYTHON) -m pip install -r requirements-dev.txt
	npm install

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
	npm run typecheck:infra

format:
	ruff check . --fix
	ruff format .
	npm run format --workspace frontend

test: test-backend test-frontend test-infra

test-backend:
	$(PYTHON) -m pytest

test-frontend:
	npm run test --workspace frontend

test-infra:
	npm run test:infra

test-e2e:
	npm run test:e2e --workspace frontend

build:
	npm run build --workspace frontend

check: lint test
	cd frontend && VITE_API_URL=https://example.execute-api.us-west-1.amazonaws.com \
	  VITE_REPORT_API_URL=https://example.execute-api.us-west-1.amazonaws.com/v1/report \
	  VITE_AWS_REGION=us-west-1 VITE_COGNITO_USER_POOL_ID=us-west-1_EXAMPLE \
	  VITE_COGNITO_USER_POOL_CLIENT_ID=exampleclientid npm run build

infra-check:
	npm run typecheck:infra
	npm run test:infra

# Deployment happens in AWS Amplify: every push to a connected branch runs amplify.yml, which
# deploys amplify/ (backend) and then builds the website. See docs/deployment/amplify.md.
sandbox:
	npm run sandbox

audit:
	npm audit --omit=dev --audit-level=high
	npm audit --audit-level=critical
	$(PYTHON) -m pip_audit -r requirements-dev.txt || true

clean:
	rm -rf .amplify frontend/dist frontend/test-results frontend/playwright-report .pytest_cache .ruff_cache
