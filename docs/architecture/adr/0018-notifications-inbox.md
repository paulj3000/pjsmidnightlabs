# ADR-0018: Notifications inbox computed from correlation warnings

* Status: Accepted (v0.3)

## Context
The dashboard's *Needs attention* panel listed correlation warnings (heartbeat lost, agent blocked or failed,
failing checks, merge conflicts, reviews waiting, inactive branches, …). It took prime dashboard space, could not be
dismissed, and was only visible on the dashboard.

## Options considered
1. **Store notifications as items when warnings appear.** Supports read state, but needs a producer for every
   warning type and a way to retract notifications when conditions clear.
2. **Compute notifications on request from the existing correlation logic; store only dismissals (chosen).**

## Decision
* `GET /v1/notifications` computes the current warnings with the same correlation code that fed *Needs attention*
  and returns those not dismissed, with `count` and `dismissed_count`.
* A notification id is a stable hash of its subject (`ntf_` + 24 hex: warning code plus agent, repository, pull
  request or branch). Dismissing (`POST /v1/notifications/{id}/dismiss`) stores `DISMISS#<id>` under `ACCT#<account>`
  with a 90-day TTL, so a dismissed warning stays hidden while the same condition persists, and a different problem
  about the same object (a new code) shows up again.
* The inbox button next to the avatar shows the count and links to `/notifications`; *Recent activity* takes the
  dashboard slot. Dismissals publish a `notifications` live-update hint so other tabs refresh.

## Consequences
+ No new producers or stored state besides dismissals; the inbox is always consistent with current conditions.
+ Warnings are visible from every page.
− Each inbox load re-runs the correlation computation (bounded, like the old dashboard panel).
− Dismissals are per account, not per user; there is no unread/read state beyond dismissal.
