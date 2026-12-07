# ADR-0029: v0.5.1 owner decisions — no root execution, synthetic-only simulated prompt logging, integration secret namespace

* Status: Accepted (v0.5.1) — decided by the platform owner
* Amends: [ADR-0021](0021-integration-credentials-secrets-manager.md) (secret name prefix),
  [ADR-0027](0027-no-remote-shell.md) (no execution as root)

## Context
The v0.4 and v0.5 reports left three questions open for the owner:

1. `scripts/simulate_host.py` had an `--allow-root-simulated` option. It let the simulated host run jobs as root in
   root-only sandboxes and containers.
2. The simulated provider echoes part of the prompt it receives into its output. This exercises log redaction and
   plain-text rendering, but it means that prompt text appears in job logs.
3. Trello credentials live in Secrets Manager under `<INTEGRATION_SECRET_PREFIX>/integrations/<account_id>/<connection_id>`.
   The backend default prefix is `pml`. The deployed prefix needed an owner decision.

## Owner decisions (verbatim)

> **Root override**
> Remove the root execution override from `scripts/simulate_host.py`.
> The Orchestrator must never execute agent jobs as root, including simulated jobs.
> Update the demonstration environment, containers and CI configuration to use a dedicated non-root user.
> Do not introduce alternative mechanisms for bypassing this restriction.

> **Simulated agent prompt logging**
> Approve simulated prompt logging exclusively for synthetic test data.
> Use controlled test fixtures to verify that markup is displayed as plain text and that secret redaction functions
> correctly.
> Do not unnecessarily log real development prompts.
> Ensure simulated provider functionality cannot be mistaken for real development execution.

> **Trello secret location**
> Approve the following Secrets Manager namespace:
> `pjsmidnightlabs/<env>/integrations/*`
> Maintain strict environment isolation and least-privilege IAM permissions.
> Document this decision in the appropriate architecture and security documentation.

## Decision

### (a) No root execution, no bypass
* The Orchestrator refuses to execute any agent job as root (effective uid 0). This includes simulated jobs, and no
  option, environment variable, configuration key or build flag can change that.
* `--allow-root-simulated` is removed from `scripts/simulate_host.py`. The script refuses to start as root.
* Demonstrations, containers and CI run as a dedicated unprivileged user:
  * **Root-only sandboxes and demo machines:** `scripts/setup_sim_user.sh` creates the system user **`pmlsim`**
    (no login shell, owns only its home directory). `scripts/run_tests_unprivileged.sh` runs the job-executing
    tests as that user. The Playwright helper starts the simulated host as that user through `setpriv` when the test
    process is root.
  * **Container image** (`orchestrator/Dockerfile`): runs as the unprivileged user `pml` (uid 10001). The image must
    not be run with `--user root` or a `USER root` override.
  * **CI:** GitHub-hosted runners are unprivileged. CI sets `PML_TESTS_REQUIRE_NON_ROOT=1`, which makes the root skip
    of job-executing tests a **failure**, so test coverage is never lost silently.
* Ordinary agent execution never needs root. Resource limits use systemd user scopes or rlimits
  ([runtime safety](../../orchestrator/runtime-safety.md)).

### (b) Simulated prompt logging only for synthetic data
* The simulated provider (`orchestrator/src/pml_orchestrator/providers/simulated_agent.py`) is a deterministic test
  double, not an AI. It echoes at most the **first non-empty line of the prompt, clipped to 200 characters**, as
  `request: …`. It also prints the prompt's length and SHA-256 digest.
* That echo may contain only **synthetic test data**: controlled fixtures (for example a task title containing
  `<script>` markup or a fake `pml_live_…` key). These fixtures prove that markup is rendered as plain text and that
  redaction on the host, on ingestion and on read masks secrets. Real development prompts must not be sent to the
  simulated provider just to see them in a log.
* Simulated output cannot be mistaken for real execution. The provider is named `simulated`, its version reads
  `simulated <version>`, and its init event carries `"simulated": true`. Its templates are named `simulated_*`, its
  reported cost is always `0.0`, and its optional commit is authored by `PML Simulated Agent
  <simulated-agent@example.invalid>` in a file named `SIMULATED_<digest>.md`. The dashboard labels such jobs as
  simulated.
* Real providers (Claude Code, Codex, Copilot CLI, custom) do not echo prompts. Their output is redacted and
  size-capped like every agent output.

### (c) Integration secrets namespace `pjsmidnightlabs/<env>/integrations/*`
* The deployed integration secret prefix is `pjsmidnightlabs/<env>` (`amplify/pml/settings.ts`,
  `integrationSecretPrefix`). Each connection's secret is therefore
  `pjsmidnightlabs/<env>/integrations/<account_id>/<connection_id>`. `<env>` is `prod` for `main`, the sanitized
  branch name for other Amplify branches, and `sandbox` for personal sandboxes.
* **Environment isolation:** IAM grants are scoped to the environment's own prefix
  (`arn:aws:secretsmanager:<region>:<account>:secret:pjsmidnightlabs/<env>/integrations/*`). A non-production branch
  cannot read or write production integration secrets. `amplify/pml/resources.test.ts` asserts this.
* **Least privilege:** only the dashboard Lambda may create, put, get, delete, describe and tag these secrets
  (connect, rotate, disconnect). The integration webhook and processor Lambdas may only `GetSecretValue`. No other
  function has access. The GitHub App secret stays at `pjsmidnightlabs/<env>/github-app`, outside the integrations
  namespace.
* The backend fallback prefix `pml` (`backend/shared/config.py`) applies only when `INTEGRATION_SECRET_PREFIX` is
  unset: local development and tests. Every deployed environment sets the variable.

## Consequences
+ A compromised dashboard account or a malicious job cannot gain root on a host through the Orchestrator. Sandboxes
  that only offer root need one extra step (`pmlsim`).
+ Test coverage of job execution is not lost silently in CI.
+ Prompt echo stays useful for redaction and XSS tests without becoming a channel for real prompts.
+ Integration secrets are separated per environment and easy to audit (`aws secretsmanager list-secrets --filters
  Key=name,Values=pjsmidnightlabs/prod/integrations/`, never `get-secret-value`).
− Root-only sandboxes need `scripts/setup_sim_user.sh` before running job-executing tests or demos.
− Secrets created under another prefix (for example by a local run with the `pml` default) are not visible to a
  deployed environment. Reconnect the integration instead of copying secrets.

## Verification status
The namespace and IAM scoping are asserted by the infrastructure unit tests (CDK templates), not against a live AWS
account. The non-root rules are covered by Orchestrator and script tests. Owner QA items QA-08, QA-12 and QA-19 in
the [v0.5.1 owner QA checklist](../../qa/v0.5.1-owner-qa.md) verify them on a real deployment.
