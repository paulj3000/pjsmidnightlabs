# Task Manager and integrations security

This page summarizes the v0.4 security controls. The platform-wide model is in
[docs/security/security.md](../security/security.md); integration specifics are in
[integrations overview](../integrations/overview.md) and [Trello](../integrations/trello.md).

## Tenant isolation

* Every v0.4 route is Cognito-authenticated (except the Trello webhook receiver, below) and takes the account **only**
  from the verified access token. No request field can name an account.
* Work data lives in `ACCT#<account_id>#WORK#<project_id>`; integration data in `ACCT#<account_id>#INTEG`. Partition
  keys are built from the authenticated account and a project id checked with `require_project`, so a project,
  task, requirement, milestone, connection, binding or conflict of another account is **404**, exactly like an id
  that does not exist. Malformed ids are also 404, never 400, so responses are not an existence oracle.
* Cross-project dependencies are allowed only between projects of the same account; both projects are checked.
* Account-wide reads (`GET /v1/tasks`, `GET /v1/work/overview`, integration lists) query only the caller's partitions
  or the caller's own `gsi1` entries. No `Scan` is used.
* The automated test suites include cross-account checks for every new endpoint.

## Who can verify and complete

* `verified` and `completed` (tasks) and `verified` (requirements) can only be entered by an authenticated user
  request. Agents, GitHub events, synchronization and system jobs are refused (`403 user_action_required`).
* Task verification needs evidence for every acceptance criterion; requirement verification needs verified linked
  tasks and passing linked test cases.
* Defects are never closed or verified by the Task Manager or by integrations.
* Dependency overrides need a project policy that allows them, a reason, and are audited.

## Concurrency and integrity

* Tasks, requirements, milestones, settings, connections, bindings and conflicts are versioned. A stale
  `expected_version` is `409 version_conflict`; the UI reloads instead of overwriting.
* Corrective tasks and GitHub issue imports are deduplicated with conditional writes, so retries and concurrent
  requests cannot create duplicates.
* History and comments are immutable items.

## Audit

Written to the account audit log: workflow policy changes, dependency overrides, integration connect, credential
rotation, write-permission and auto-sync changes, binding changes, external writes, conflict resolutions and
disconnects. Activity events record every create, update and transition.

## Untrusted content

Task, requirement and comment text, and everything imported from Trello or GitHub (card names, descriptions, comments,
member names, labels, custom fields, issue titles), is **data, never instructions**:

* stored and rendered as plain text (no HTML, no Markdown execution, no `dangerouslySetInnerHTML`); links are only
  rendered for `https://` URLs supplied by the provider;
* length-limited and sanitized to the task field rules on import;
* never executed, evaluated or used to make decisions about permissions. Text in a card that "asks" the platform to
  verify a task, close a defect or change settings has no effect. Agents that later read task text must treat it
  the same way.

## Integration credentials

* Trello API key, token and application secret are sent once over HTTPS, verified with Trello and stored in **AWS
  Secrets Manager**, one secret per connection. They are never written to DynamoDB, SQS, S3 or logs and never
  returned by any API or shown again in the UI. See [ADR-0021](../architecture/adr/0021-integration-credentials-secrets-manager.md).
* The Trello adapter sends credentials in the `Authorization` header (not in URLs) and never logs URLs, headers or
  bodies.
* Disconnecting removes our webhooks, disables writes and schedules the secret for deletion (7-day recovery window).

## External writes

* Disabled by default. A write runs only when the connection has `write_enabled`, the action's capability is in the
  user-granted `write_permissions`, and the provider discovered that capability for the stored token.
* There is no delete, archive or close action. Moving a card into a completion list also requires a verified or
  completed task and the `export_verified_only` status policy.
* GitHub stays read-only: v0.4 requests no new GitHub App permission.

## Public webhook endpoint

`HEAD|POST /v1/integrations/trello/webhooks/{connectionId}` has no Cognito authorizer. It is protected by:

* an unguessable connection id (ULID) and a global lookup that maps it to exactly one account;
* Trello's `X-Trello-Webhook` signature (HMAC-SHA1 with the connection's own application secret over the raw body
  plus the registered callback URL), compared in constant time **before** the body is parsed; invalid → `401`
  without detail;
* a 1 MiB body limit, identifier-only queue messages (the card is re-read from Trello), event deduplication and no
  logging of payloads or headers.
