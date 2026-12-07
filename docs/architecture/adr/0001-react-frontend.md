# ADR-0001: React 19 + TypeScript + Vite single-page frontend

* Status: Accepted (V2)
* Context: V1 was a dependency-free static page that read S3 reports through a public API. V2 needs authenticated,
  multi-page workflows (sign-up, confirmation, key management, drill-down, filtering, auto refresh).

## Decision
Replace `site/` with a React 19 + TypeScript SPA built by Vite, routed by React Router, hosted on AWS Amplify Hosting
(static files + SPA rewrite). The old site is kept under `legacy/site/` for reference only.

* Authentication goes through an `AuthService` interface (Cognito via Amplify Auth v6 in production; a mock provider for
  local development and E2E tests, which the production build refuses and tree-shakes out).
* Data access goes through a typed `PmlApi` interface so pages are testable with fakes.
* Filters live in the URL (`useSearchParams`), so they survive refreshes, navigation and sharing.
* All submitted content renders as React text nodes; `dangerouslySetInnerHTML`/`innerHTML` are banned by ESLint.

## Consequences
+ Strong typing, fast builds, component tests with Vitest/RTL, browser tests with Playwright.
+ No servers to run: Amplify serves static assets from a CDN.
− Requires a Node build in Amplify and `VITE_*` configuration at build time (validated by `scripts/check-env.mjs`).
