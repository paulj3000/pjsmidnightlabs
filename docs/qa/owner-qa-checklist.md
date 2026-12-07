# Owner QA checklist (run after an authorized deployment)

Environment: ________  Date: ________  Amplify URL: ____________________

## Accounts
- [ ] Sign up with a new e-mail → confirmation code e-mail arrives → confirm → signed in
- [ ] Sign in with an unconfirmed account redirects to the confirmation page; *Resend code* works
- [ ] Wrong password shows a generic error; forgot/reset password works end to end
- [ ] Refresh the browser on `/agents` → still signed in, page loads (SPA rewrite OK)
- [ ] Leave a tab open > 1 hour → data keeps refreshing (silent token refresh)
- [ ] Sign out → protected pages redirect to sign-in
- [ ] Settings: change display name, date format, freshness threshold; change password

## API keys
- [ ] Create a key → full key shown once with copy button; closing the dialog hides it forever
- [ ] Key list shows only prefix, name, status, created, last used
- [ ] Rotate with grace period → old key works until expiry, new key works
- [ ] Revoke → next report with that key returns 401

## Reporting
- [ ] Integration page curl example (with your key) returns 202 + `message_id`
- [ ] Agent appears on Dashboard/Agents within ~10 s; Dashboard auto-refreshes (60 s) without reload
- [ ] Missing key → 401; invalid JSON → 400; missing `message` → 422; 40 KB body → 413
- [ ] `data` with nested objects/arrays renders in the JSON viewer; `<script>alert(1)</script>` shows as text
- [ ] Python SDK example works with `PML_API_URL`/`PML_API_KEY`

## Exploring
- [ ] Agents: search, status/project filters, sort; filters survive refresh and back button
- [ ] Agent details: latest message/data, history with date range, pagination
- [ ] Messages: text search, agent filter, load more; message detail view
- [ ] Mobile phone: navigation menu, tables/cards readable

## Isolation (two accounts)
- [ ] Account B sees none of account A's agents/messages/keys
- [ ] Opening account A's agent/message URL while signed in as B → "not found"

## Operations
- [ ] SNS alarm e-mail subscription confirmed
- [ ] CloudWatch logs contain no API keys or tokens (search for `pml_live_` and `eyJ`)
- [ ] Legacy S3 bucket objects unchanged (object count/last-modified as before)
- [ ] AWS Budget alert configured
