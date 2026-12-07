# Amplify Hosting

1. Amplify console → *Create new app* → GitHub → `paulj3000/pjsmidnightlabs`, branch of choice. Amplify detects
   `amplify.yml` (monorepo root; app built from the `frontend` workspace, artifacts in `frontend/dist`).
2. **Environment variables** — set automatically by the deploy workflow ([github-actions.md](github-actions.md)); to set
   them by hand, use the SAM outputs (all are public configuration, never secrets):
   `VITE_API_URL`, `VITE_REPORT_API_URL`, `VITE_AWS_REGION`, `VITE_COGNITO_USER_POOL_ID`,
   `VITE_COGNITO_USER_POOL_CLIENT_ID`. Do **not** set `VITE_AUTH_MODE` (the build fails if it is `mock`).
   `scripts/check-env.mjs` fails the build if any are missing, not https, mismatched with the region, or look like secrets.
3. Steps 3–4 are also applied automatically by the deploy workflow.
   **Rewrites and redirects** → *Manage redirects* → *Open text editor* → paste `deploy/amplify-rewrites.json`
   (SPA fallback: all non-file paths → `/index.html` with 200).
4. **Custom headers** → paste `deploy/amplify-custom-headers.yml` (HSTS, CSP restricting `connect-src` to
   `*.amazonaws.com`, `frame-ancestors 'none'`, nosniff, referrer policy, long caching for `/assets/*`).
   If you use a custom API domain, add it to `connect-src`.
5. Add the Amplify URL (and custom domain) to the stack's `AllowedOrigins` parameter and redeploy SAM.

Build steps: `nvm use 22` → `npm ci` → env check → `tsc` typecheck → `vite build`.
