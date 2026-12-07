# Local development

Requirements: Python 3.12+ (Lambda runs 3.13), Node 22, npm 10. No AWS account is needed for local work.

```bash
make install        # pip install -r requirements-dev.txt && npm install
make dev            # local API on 127.0.0.1:8787 + Vite on http://localhost:5173 (mock auth)
```

* `scripts/local_api.py` runs the **real** Lambda handlers (ingestion, processor, dashboard, provisioning) against an
  in-memory DynamoDB/SQS (moto). Reports are processed synchronously after each `POST /v1/report`. It binds to
  127.0.0.1 only and accepts `Authorization: Bearer dev:<sub>:<email>` tokens — never expose it.
* `frontend/.env.mock` sets `VITE_AUTH_MODE=mock`; the mock auth provider (browser localStorage) accepts any password of 12+ characters
  and the confirmation code `123456`. Production builds refuse mock auth.
* Try it: sign up, confirm with `123456`, create an API key, then

```bash
curl -s -X POST http://127.0.0.1:8787/v1/report -H 'Content-Type: application/json' \
  -H "X-API-Key: $PML_API_KEY" -d '{"agent":"Builder Agent","message":"Hello","status":"ok","data":{"key":"value"}}'
```

## Quality gates

| Command | What it runs |
| --- | --- |
| `make lint` | Ruff lint + format check, ESLint (0 warnings), Prettier, `tsc` |
| `make test` | pytest (backend, SDK, migration) + Vitest |
| `make test-e2e` | Playwright (desktop + mobile) against local API + Vite in e2e mode |
| `make check` | lint + test (incl. CDK synth tests of `amplify/`) + production build with placeholder config |
| `make infra-check` | Typecheck `amplify/` and run the CDK synth tests |
| `make sandbox` | Optional personal Amplify cloud sandbox (real AWS, billable) |

CI (`.github/workflows/ci.yml`) runs the same on every push/PR. Playwright uses the preinstalled Chromium; locally run
`npx playwright install chromium` once if needed.

## Repository layout

See [architecture overview](../architecture/overview.md#code-map).
