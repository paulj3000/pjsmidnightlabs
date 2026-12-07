# Real-world Trello pilot (v0.5.1)

A separate procedure for verifying the Trello integration against **real Trello** for the first time. The automated
tests use an offline fake Trello; **a real Trello account has never been used**. The pilot is **read-only**: write
operations stay disabled throughout, and only a **disposable test board** is used. The owner performs this pilot
after reviewing these instructions. None of these steps has been performed yet.

## Ground rules

* **Disposable board only.** Create a new board for the pilot (step 1). **Never bind, import from or modify an existing
  production Trello board** during this pilot.
* **Read-only token.** Generate the token with `scope=read`. With a read-only token, Midnight Labs cannot write to
  Trello even by mistake. Do not request `read,write` or `account`.
* **Writes stay disabled.** Do not turn on *Allow Midnight Labs to change Trello* (`write_enabled`). Card actions from
  tasks must be refused (`external_write_disabled`).
* **Dedicated Trello account.** A Trello account used only for this pilot (or a separate Workspace) limits what the
  token can read.
* **Credentials.** The API key, token and application secret are entered once, in **Integrations → Connect Trello**.
  Never paste them into tasks, QA evidence, defects, chat or screenshots.
* **Secret location.** Credentials are stored in AWS Secrets Manager under the owner-approved namespace
  `pjsmidnightlabs/<env>/integrations/<account>/<connection>`
  ([ADR-0029](../architecture/adr/0029-v051-owner-decisions.md)). Verification only **lists names**. Never call
  `get-secret-value`.

Record each step in the QA Manager (plan QA-08 of the [v0.5.1 owner QA](../qa/v0.5.1-owner-qa.md)) with the date,
time (UTC), outcome and evidence.

## Preparation

1. Sign in to Trello with the dedicated account. Create a board **`PML Pilot (disposable)`** with lists *To Do*,
   *Doing*, *Review* and *Done*, and labels *High* (red), *Bug* (orange) and *Feature* (green).
2. Add five cards: three in *To Do* (one with label *High*, one with *Bug*, one with a description containing
   `<script>alert(1)</script>` as synthetic test text), one in *Doing* with a comment, and one that you then
   **archive**.
3. Create a Power-Up and API key and copy the **API key** and the **Secret** ([Trello setup, step 1](trello.md#1-create-a-trello-power-up-and-api-key)).
4. Generate a **read-only** token:
   `https://trello.com/1/authorize?expiration=1day&name=Pjs%20Midnight%20Labs%20pilot&scope=read&response_type=token&key=<API key>`.
   A one-day token limits exposure if it leaks.
5. In Midnight Labs, create (or reuse) a test project named `Trello Pilot`.

## Verification steps

| # | Check | Steps | Expected result | Evidence |
| ---: | --- | --- | --- | --- |
| 1 | **Authentication** | Integrations → Connect Trello. Enter a name, the API key, the read-only token and the secret. | The connection is active. It shows the Trello username and capabilities `read` and `webhooks` (no write capabilities). **Writes: off.** The credentials are never shown again, on the page or in network responses (check the browser developer tools). | Connection page screenshot |
| 2 | **Secret location (read-only)** | AWS console → Secrets Manager, or `aws secretsmanager list-secrets --filters Key=name,Values=pjsmidnightlabs/<env>/integrations/ --query 'SecretList[].Name'`. | One secret named `pjsmidnightlabs/<env>/integrations/<account>/<connection>`, and no integration secret outside that prefix. | Secret name (no value) |
| 3 | **Board discovery** | Connection page → Boards. | The disposable board is listed with your other boards that the token can read. **Bind only the disposable board.** | Screenshot |
| 4 | **List discovery** | Bind the board to `Trello Pilot`, open Board mapping. | The four lists appear for mapping. | Screenshot |
| 5 | **Card import** | Wait for the initial import (sync history). | Four tasks are created, one per open card; the archived card is **not** imported. The `<script>` description is shown as plain text. The *Doing* card's comment is imported once, with an external marker. | Sync history (counts); task list |
| 6 | **Status mapping** | Map *To Do* → backlog, *Doing* → in development, *Review* → code review. Leave *Done* unmapped (verified, completed and archived cannot be mapped). Choose Sync now. | Task statuses follow the mapping only where the status policy allows it. No task becomes verified or completed. | Task list |
| 7 | **Label mapping** | Map *High* → priority high and *Bug* / *Feature* → task types. Sync now. | Priorities and types update on the matching tasks. | Task detail |
| 8 | **Incremental synchronization** | In Trello, rename a card and move another to *Review*. Choose Sync now (or wait for the scheduled reconciliation if `auto_sync` is on). | Only the changed tasks update; the sync history shows *updated* counts and no errors. | Sync history |
| 9 | **Webhook processing** | Rename another card in Trello and wait about a minute **without** pressing Sync now. | The task title updates through the webhook. In the Power-Up's webhook list (or CloudWatch metrics), deliveries succeed. A POST to the webhook URL without a valid `X-Trello-Webhook` signature returns `401`. | Screenshot; curl status |
| 10 | **Conflict handling** | Set the description field to *shared* in the mapping. Change a card's description in Trello and the task's description in Midnight Labs, then sync. | A conflict is recorded (no last-write-wins). Resolve it once keeping the Midnight Labs value. The resolution is audited, and **nothing is written back to Trello** (writes are off). | Conflict screenshot before and after; audit entry |
| 11 | **Write refusal** | From a task, try any Trello card action (create, move, comment). | `403 external_write_disabled`; the board in Trello is unchanged. | Response or UI message |
| 12 | **Credential revocation** | In Trello: profile → Settings → Applications → revoke the pilot token. Choose Sync now. | The connection becomes **revoked**, an error notification appears, synchronization stops, and actions answer `409 connection_revoked`. | Connection status |
| 13 | **Reconnection** | Generate a new read-only token for the **same** Trello account. Connection → Credentials → Rotate. | The new credentials are verified first. The connection is active again and capabilities are rediscovered. A token of a different Trello member is refused (`409 account_mismatch`). | Connection status; audit entry |
| 14 | **Disconnect** | Connection → Disconnect. | Webhooks are removed, writes and auto-sync are off, the secret is scheduled for deletion (7-day recovery window), and imported tasks are kept with external references marked disconnected. Nothing in Trello is deleted. | Connection page; secret shows a deletion date |

## Pass/fail

**Pass** when every row matches its expected result, nothing was written to Trello, and the credentials were never
visible after connecting. **Fail** if any of these happens: a write reaches Trello, a credential appears in a response,
log or screenshot, an archived card is imported, a task becomes verified or completed through synchronization, or the
secret is stored outside `pjsmidnightlabs/<env>/integrations/`.

## Cleanup and rollback

1. If not already done: **Disconnect** the connection (step 14) and revoke the token in Trello (Settings →
   Applications).
2. Archive the `Trello Pilot` project's imported tasks if you no longer need them.
3. Archive or delete the disposable board in Trello yourself; Midnight Labs never deletes or archives cards or boards.
4. Optionally delete the Power-Up in the Trello admin portal.
5. If anything unexpected happened, first disconnect the connection, which immediately turns writes and auto-sync
   off, then revoke the token in Trello. This stops all access, whatever state Midnight Labs is in.

## After the pilot

Writes stay disabled. A later, separate owner decision may test write capabilities on the disposable board only: rotate
to a `read,write` token, enable writes, and grant one capability at a time (see
[Write capabilities](trello.md#write-capabilities-disabled-by-default)). Production boards come last, after both
pilots have passed.

## Related

[Trello integration](trello.md) · [Synchronization policies](synchronization-policies.md) ·
[Integrations overview](overview.md) · [Security](../security/security.md)
