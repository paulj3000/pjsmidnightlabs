# Content Security Policy: from report-only to enforcement

The website's Content Security Policy is defined in `customHttp.yml` (repository root), which Amplify Hosting applies
on every build. Since v0.5.1 it is sent as **`Content-Security-Policy-Report-Only`**.

> **Report-only blocks nothing.** In report-only mode the browser evaluates the policy and logs each violation in the
> developer console as `[Report Only] Refused to …`, but it still loads and runs everything. It gives **no protection**
> against injected scripts, and `frame-ancestors` is ignored entirely (framing is blocked today by
> `X-Frame-Options: DENY`, not by the CSP). No report endpoint is configured, so violations are visible only in the
> browser that produced them. `scripts/verify_deployment.sh web` passes with either header, so a passing check does
> not mean anything is enforced.

## Current policy

```
default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline';
img-src 'self' data: https://gravatar.com https://www.gravatar.com https://secure.gravatar.com;
font-src 'self';
connect-src 'self' https://*.execute-api.us-west-1.amazonaws.com wss://*.execute-api.us-west-1.amazonaws.com
  https://cognito-idp.us-west-1.amazonaws.com https://cognito-identity.us-west-1.amazonaws.com
  https://*.s3.amazonaws.com https://*.s3.us-west-1.amazonaws.com;
object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'
```

v0.5.2 needs no change: the AI API is an `execute-api` endpoint in `us-west-1`, already covered by
`https://*.execute-api.us-west-1.amazonaws.com`. A future custom API domain, another region or a new third-party
origin must be added to `connect-src` (and validated again) before it is used.

## Validation by the owner (before enforcing)

Do this on the production site after a deployment, in a desktop Chromium-based browser or Firefox, with a fresh
profile or a private window (extensions can cause unrelated violations).

1. Open DevTools → **Console**, enable *Preserve log*, and filter for `Report Only` (Chromium) or
   `Content-Security-Policy` (Firefox). Open the **Network** tab as well.
2. Confirm the header: DevTools → Network → the document request → *Response headers* shows
   `content-security-policy-report-only` with the policy above (or run
   `curl -sI https://pjsmidnightlabs.com/ | grep -i content-security`).
3. Exercise every origin the app uses, signed in:
   * sign in and sign out (Cognito), and let the session refresh (leave a tab open for more than an hour);
   * the Dashboard and Agents pages (core API);
   * a page with live updates while another tab changes data (realtime WebSocket);
   * the user menu avatar (Gravatar);
   * QA: upload an evidence file and download it (S3 presigned URLs);
   * the Readiness page as a member of `platform-operators` (infrastructure section) and as an ordinary user;
   * any page that calls the AI API (v0.5.2 has none yet; include them once they exist);
   * the docs center, including a long page with code blocks.
4. Record the result in [QA-V052-09](../qa/v0.5.2-owner-qa.md): the list of `[Report Only] Refused to …` messages
   (directive and blocked URL), or "none".
5. Repeat on a phone (remote debugging, or at least a full manual pass with no broken feature) and in a second browser
   family.

Any violation is either a missing origin (add it to the right directive and re-validate) or an unwanted request
(fix the code). Do not add `'unsafe-eval'`, `'unsafe-inline'` for scripts, `*` or `https:` wildcards to make
violations disappear.

## Switching to enforcement

When step 4 shows no violations in two browser families:

1. In `customHttp.yml`, change only the header **name** from `Content-Security-Policy-Report-Only` to
   `Content-Security-Policy`. Keep the value identical.
2. Update the comment above it, and commit to a non-production branch first. Validate that branch's
   `https://<branch>.d1963zeeaondu0.amplifyapp.com` URL with the same steps (enforced violations appear as
   `Refused to …` without `[Report Only]`, and the feature visibly fails).
3. Merge to `main`. After the Amplify build, check the header with `curl -sI` and run
   `scripts/verify_deployment.sh web` (expects *CSP enforced*).
4. Repeat the signed-in pass once on production.

**Rollback:** rename the header back to `Content-Security-Policy-Report-Only` and push; the next build restores
report-only mode. Hosting headers are not part of any CloudFormation stack, so this never touches backend resources.

## Optional: collecting reports centrally

Collecting violation reports from real users needs a reporting endpoint (`report-to` / `report-uri`). That endpoint
would be a new public, unauthenticated route that accepts untrusted input; it must not be added to the core API
(capacity, [ADR-0031](../architecture/adr/0031-domain-specific-apis.md)). It is not needed for the decision above and
is not planned for v0.5.2.
