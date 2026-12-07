# ADR-0017: Live updates through WebSocket change hints

* Status: Accepted (v0.3)

## Context
Signed-in pages polled every 60 seconds. That is slow for activity, notifications and QA work, and every open tab
costs requests whether or not anything changed. Pushing data over a socket would duplicate authorization logic and
risk sending one tenant's data to another.

## Options considered
1. **Faster polling.** Simple, but multiplies cost and still lags.
2. **WebSocket carrying data.** Immediate, but needs a second authorization path for every payload.
3. **WebSocket carrying only change hints; pages re-fetch through the REST API (chosen).**

## Decision
* An API Gateway WebSocket API with one `realtime` function for `$connect`, `$disconnect` and `$default`.
* Connecting: the browser calls `POST /v1/realtime/ticket` (Cognito JWT) for a random single-use ticket valid for 60
  seconds, then opens `wss://…?ticket=…`. `$connect` consumes the ticket with a conditional delete and binds the
  connection to the ticket's account. Access tokens never appear in socket URLs. At most 50 connections per account.
* Messages are hints only: `{"type": "changed", "topics": [...], "at": ...}` with topics such as `activity`,
  `agents`, `projects`, `github`, `qa`, `notifications`, `dashboard`. Pages re-fetch through the normal authorized
  API.
* Publishing happens whenever activity is recorded and when a notification is dismissed, from the dashboard,
  processor, GitHub processor and QA processor. It is best-effort: failures are logged and never affect the write;
  gone connections are removed.
* While connected, pages poll every 5 minutes as a safety net; without a socket (not configured, blocked, local
  development) they keep polling every 60 seconds. The client reconnects with exponential backoff (1 s to 60 s).

## Consequences
+ Updates arrive within about a second; idle tabs cost far fewer requests.
+ No customer data on the socket; authorization stays in one place.
− One more API, function and alarm; connection records in `pml-platform` with TTL.
− A hint can be missed (network blips); the 5-minute poll bounds staleness.
