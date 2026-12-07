# REST API

Machine-readable spec: [openapi.yaml](openapi.yaml). Base URL: the `ApiUrl` stack output
(`https://<id>.execute-api.<region>.amazonaws.com`).

## Authentication

| Route group | Credential |
| --- | --- |
| `POST /v1/report` | `X-API-Key: pml_live_<id>_<secret>` (ingestion only) |
| `/v1/account`, everything under `/v1/dashboard`, `/v1/agents`, `/v1/messages`, `/v1/api-keys` | `Authorization: Bearer <Cognito access token>` |

API keys never work on dashboard routes, and Cognito tokens never work on `/v1/report`.

## Reporting

```http
POST /v1/report
Content-Type: application/json
X-API-Key: pml_live_...
Idempotency-Key: optional-unique-string        (optional, ≤ 128 chars, replay window 24 h)

{"agent": "Builder Agent", "message": "Started PJS-142", "status": "in_progress", "data": {"project": "PJS", "ticket": "PJS-142"}}
```

| Field | Required | Rules |
| --- | --- | --- |
| `agent` | yes | String, 1–128 chars after trimming |
| `message` | yes | String, 1–8,192 chars |
| `status` | no | String, 1–64 chars, no control characters. Becomes the agent's latest status and drives the status filter |
| `data` | no | JSON object of arbitrary key/value pairs, depth ≤ 10. `data.project` drives the project filter; `data.status` is honoured only when no top-level `status` is sent (older clients) |

`202 {"success": true, "message_id": "01J…", "status": "accepted"}` — the message is queued; it appears in the
dashboard a few seconds later.

| Status | `error.code` | Cause |
| --- | --- | --- |
| 400 | `invalid_json` | Body is not a JSON object / invalid JSON / NaN |
| 401 | `unauthorized` | Missing, malformed, unknown, revoked or expired key (same message for all) |
| 403 | `account_disabled` | Account suspended |
| 413 | `payload_too_large` | Body > 32 KiB |
| 415 | `unsupported_media_type` | Content-Type is not JSON |
| 422 | `validation_error` | Missing/empty/too long agent or message, invalid status, data not an object, data too deep, unknown fields (`error.details` lists fields) |
| 429 | `rate_limited` / `quota_exceeded` | Per-minute rate or daily quota; `Retry-After` header |
| 503 | `service_unavailable` | Temporary dependency failure; safe to retry |

## Dashboard API (JSON; errors as `{"success": false, "error": {"code", "message"}}`)

| Method & path | Description |
| --- | --- |
| `GET /v1/account` | Current account (id, email, display_name, preferences, limits, usage today) |
| `PATCH /v1/account` | Update `display_name`, `preferences.{freshness_minutes,timezone,date_format}` |
| `GET /v1/dashboard` | Totals (agents, active agents, messages today / 24 h, last report), recent messages, freshness |
| `GET /v1/agents` | `q`, `status`, `project`, `freshness` (`fresh`/`stale`), `sort` (`last_reported`/`name`/`messages`), `limit`, `cursor` |
| `GET /v1/agents/{agent_id}` | Agent details (latest message, latest data, counts, first/last report) |
| `GET /v1/agents/{agent_id}/messages` | Messages for one agent; `from`, `to` (ISO-8601), `q`, `status`, `project`, `order`, `limit`, `cursor` |
| `GET /v1/messages` | Account-wide messages; same filters plus `agent_id` |
| `GET /v1/messages/{message_id}` | One message with full data |
| `GET /v1/api-keys` | Keys (prefix, name, status, created, last used, expiry) — never secrets |
| `POST /v1/api-keys` | `{"name", "expires_in_days"?}` → `201` with `key` shown once |
| `POST /v1/api-keys/{key_id}/rotate` | `{"grace_period_minutes"?: 0-10080}` → new key shown once |
| `DELETE /v1/api-keys/{key_id}` | Revoke (immediate) |

Pagination: responses include `next_cursor` (null at the end). Pass it back unchanged as `cursor`. Cursors are opaque
and only valid for the caller's own account. Filtered message queries examine a bounded number of pages per request,
so a page may contain fewer items than `limit` while `next_cursor` is still set (`search_scope` tells the UI).
