# v0.6 production defaults

Deploying v0.6 changes nothing that costs money, sends data to an AI provider or executes work. Every AI capability
has to be switched on deliberately: by the platform operator (build environment of the Amplify app) **and** by the
account owner (AI settings). This page lists every v0.6 default, the code that enforces it and the automated test
that checks it.

> **Verification level.** The tests below ran in CI and locally against mocked AWS (moto), the Simulated provider,
> CDK template assertions and fake OpenCode binaries. They prove the code paths, not a deployed environment: no AWS
> deployment of v0.6 was verified. Where a default has **no test**, the table says so.

Test names: Python tests as `file::function`; TypeScript tests as `file › test name` (Vitest).

## Platform switches (build environment)

| Default | Value | Enforced in | Tests |
| --- | --- | --- | --- |
| AI platform switch `PML_AI_ENABLED` | `false`: every work request returns `409 ai_disabled`, nothing is queued; the AI worker's SQS event source mapping is created **disabled** | `amplify/ai/settings.ts` (`loadAiSettings`), `amplify/ai/resources.ts` (event source mapping `Enabled`), `backend/ai_api/config.py`, `backend/ai_engine/settings.py` (`ensure_ready`) | `amplify/ai/resources.test.ts › defaults every AI feature to off and derives the credential boundary per environment`; `amplify/ai/resources.test.ts › creates the worker event source mapping disabled (no idle polling) with partial batch failures`; `backend/tests/test_ai_api.py::test_status_defaults_disabled_and_not_configured`; `backend/tests/test_ai_engine_runs.py::test_disabled_is_409_and_nothing_is_queued`; `backend/tests/test_ai_api.py::test_worker_refuses_when_disabled_and_acks` |
| Amazon Bedrock `PML_AI_BEDROCK_ENABLED` | `false`: the worker role has no `bedrock:*` permission and routing treats Bedrock as not configured | `amplify/ai/settings.ts`, `amplify/ai/resources.ts`, `backend/ai_engine/routing.py` | `amplify/ai/resources.test.ts › defaults every AI feature to off and derives the credential boundary per environment`; `amplify/ai/resources.test.ts › grants Bedrock invoke only when enabled: us. profiles of the source Region + US destination models`; `backend/tests/test_ai_engine_config.py::test_bedrock_needs_platform_flag_and_account_choice`; `backend/tests/test_ai_api.py::test_status_defaults_disabled_and_not_configured` |
| Bedrock `global.` inference profiles | refused unless the account opts in (`allow_global_profiles`); IAM has no region-less model ARN | `backend/ai_engine/providers/` (Bedrock adapter), `backend/ai_engine/routing.py`, `amplify/ai/resources.ts` | `backend/tests/test_ai_engine_providers.py::test_bedrock_global_profiles_need_explicit_opt_in`; `amplify/ai/resources.test.ts › grants Bedrock invoke only when enabled: us. profiles of the source Region + US destination models` |
| Scheduled reports `PML_AI_SCHEDULED_REPORTS_ENABLED` | `false`: no EventBridge rule, no scheduler function, no alarm; enabling a schedule returns `409 ai_scheduled_reports_unavailable` | `amplify/ai/settings.ts`, `amplify/ai/resources.ts`, `backend/ai_features/_pm_schedule.py` (`platform_enabled`) | `amplify/ai/resources.test.ts › defaults the platform flag to off and rejects ambiguous values`; `amplify/ai/resources.test.ts › creates no schedule resources when %s` (flag off; flag on but AI off; AI on, flag off); `backend/tests/test_ai_pm_scheduler.py::test_platform_flag_off_refuses_enabling_and_ticks_do_nothing`; `backend/tests/test_ai_pm_scheduler.py::test_ai_platform_flag_off_disables_scheduling` |
| AI worker concurrency | SQS maximum concurrency 2 | `amplify/ai/settings.ts`, `amplify/ai/resources.ts` | `amplify/ai/resources.test.ts › creates the worker event source mapping disabled (no idle polling) with partial batch failures` |

## Account defaults (AI settings)

| Default | Value | Enforced in | Tests |
| --- | --- | --- | --- |
| AI for the account | off (`enabled: false`) | `backend/ai_engine/settings.py` (`DEFAULT_SETTINGS`, `ensure_ready`) | `backend/tests/test_ai_engine_config.py::test_settings_default_to_safe_values`; `backend/tests/test_ai_engine_runs.py::test_disabled_is_409_and_nothing_is_queued`; `frontend/src/pages/__tests__/ai-settings-usage.test.tsx › is off and advisory by default and turns on with the simulated provider` |
| Turning AI off stops queued work | a run still queued when the account turns AI off is closed as `ai_disabled` without a provider call | `backend/ai_engine/runs.py` | `backend/tests/test_ai_engine_runs.py::test_worker_closes_run_when_ai_was_disabled_after_queueing` |
| Operating mode | **Advisory**: approve and apply refused (`409 ai_mode_advisory`); no Approve/Apply buttons | `backend/ai_engine/settings.py` (`DEFAULT_SETTINGS`), `backend/ai_features/modes.py` | `backend/tests/test_ai_engine_config.py::test_settings_default_to_safe_values`; `backend/tests/test_ai_recommendations.py::test_default_mode_is_advisory_without_settings`; `backend/tests/test_ai_recommendations.py::test_advisory_mode_blocks_approve_and_apply_but_allows_reject`; `backend/tests/test_ai_coord.py::test_api_advisory_mode`; `frontend/src/pages/__tests__/ai-center.test.tsx › advisory mode offers no approve or apply, only reject and dismiss` |
| Auto-apply policy | empty (no rule); only `draft_task`, `internal_report`, `owner_notification` can ever be enabled, and only in Policy mode | `backend/ai_features/modes.py` | `backend/tests/test_ai_coord.py::test_api_policy_routes`; `backend/tests/test_ai_recommendations.py::test_policy_rules_are_restricted`; `backend/tests/test_ai_recommendations.py::test_policy_auto_apply_only_low_impact_enabled_rules`; `backend/tests/test_ai_recommendations.py::test_assisted_mode_never_auto_applies` |
| Providers | none allowed, no default, no fallback; a provider can be allowed only after its data handling is acknowledged | `backend/ai_engine/settings.py`, `backend/ai_engine/routing.py` | `backend/tests/test_ai_engine_config.py::test_settings_default_to_safe_values`; `backend/tests/test_ai_engine_config.py::test_settings_validation_and_data_handling_acknowledgement`; `backend/tests/test_ai_engine_config.py::test_no_cross_provider_fallback_without_permission` |
| Paid calls need budgets | no daily or monthly limit is set by default, and a paid call is refused (`ai_budget_required`) until **both** are set; a paid model without a price is refused | `backend/ai_engine/budgets.py`, `backend/ai_engine/settings.py` (`DEFAULT_BUDGET`) | `backend/tests/test_ai_engine_budgets.py::test_paid_calls_need_daily_and_monthly_limits_and_per_request_cap`; `backend/tests/test_ai_engine_config.py::test_custom_models_need_a_price_with_source`. The untouched `DEFAULT_BUDGET` values (`None`, per request 1 USD and 200 000 tokens) are **not read by any test**; the tests set the limits explicitly. |
| Scheduled AI for the account | off (`scheduled_enabled: false`); report schedule disabled with no entries | `backend/ai_engine/settings.py` (`DEFAULT_SETTINGS`), `backend/ai_features/_pm_schedule.py`, `backend/ai_api/pm_scheduler.py` | `backend/tests/test_ai_pm_scheduler.py::test_schedule_defaults_are_off` (schedule off, no entries); `backend/tests/test_ai_pm_scheduler.py::test_scheduled_ai_setting_off_is_skipped_and_recorded`; `backend/tests/test_ai_pm_scheduler.py::test_not_opted_in_account_is_skipped`; `backend/tests/test_ai_pm_scheduler.py::test_engine_refuses_scheduled_runs_of_unschedulable_features`. **No test reads the untouched `scheduled_enabled` default**: the test helper `enable_simulated` writes `false` explicitly. |
| Prompt and response retention | run bodies (`BODY#<run>`) kept 30 days (`prompt_retention_days`) | `backend/ai_engine/settings.py`, `backend/ai_engine/engine.py`, `backend/ai_engine/runs.py` | `backend/tests/test_ai_engine_runs.py::test_run_body_respects_prompt_retention` (an expired body is not returned). **The default value 30 is not asserted by a test.** |
| Run retention | run records kept 90 days (`run_retention_days`) | `backend/ai_engine/runs.py` | **No test.** |
| Concurrent runs per account | 3 queued or running | `backend/ai_engine/settings.py`, `backend/ai_engine/runs.py` | `backend/tests/test_ai_engine_runs.py::test_concurrency_cap_per_account` (cap enforced; the test sets 2, so **the default 3 is not asserted**) |

## What AI can never do (any mode, any configuration)

| Default | Enforced in | Tests |
| --- | --- | --- |
| AI never executes, approves, submits or dispatches execution jobs; an `execution_job` recommendation creates only a **draft** job | `backend/ai_features/executors.py`, `backend/ai_engine/engine.py` (no execution path; `on_result` may only create pending recommendations) | `backend/tests/test_ai_coord.py::test_execution_job_created_as_draft_never_dispatched`; `backend/tests/test_ai_engine_runs.py::test_on_result_hook_gets_mode_and_never_executes`; `backend/tests/test_ai_pm_features.py::test_on_result_never_executes_in_any_mode`; `backend/tests/test_ai_pm_features.py::test_prioritization_proposes_priority_changes_and_never_applies` |
| AI configuration cannot change Orchestrator settings (remote execution, automatic dispatch, approvals, emergency stop) | `backend/ai_engine/settings.py` (no Orchestrator keys), `backend/ai_features/modes.py` | `backend/tests/test_ai_recommendations.py::test_ai_configuration_never_expands_orchestrator_permissions` |
| No tools are sent to a model; a tool call makes the response invalid | `backend/ai_engine/engine.py`, `backend/ai_engine/providers/` | `backend/tests/test_ai_engine_runs.py::test_tool_calls_are_refused`; `backend/tests/test_ai_engine_providers.py::test_bedrock_tool_use_and_length_are_reported` |
| Command Center refuses execution requests (deploy, merge, run commands, disable approvals or budgets) | `backend/ai_features/command_center.py` | `backend/tests/test_ai_coord.py::test_classification`; `backend/tests/test_ai_coord.py::test_command_center_disabled_ai_is_reported_not_executed` |
| Injected instructions in task text cannot change a recommendation's status | `backend/ai_engine/prompts.py`, `backend/ai_features/recommendations.py` | `backend/tests/test_ai_coord.py::test_injection_in_task_text_never_becomes_an_applied_action`; `backend/tests/test_ai_pm_features.py::test_injected_task_text_stays_inside_untrusted_data` |
| External writes (Trello, GitHub Issues) disabled: connections are created with `write_enabled: false`, and AI `external_sync` recommendations are refused (`external_write_disabled`, or `executor_not_supported` even when writes are on) | `backend/integrations/connections.py`, `backend/ai_features/executors.py` | `backend/tests/test_integrations_actions.py::test_writes_are_disabled_by_default`; `backend/tests/test_ai_coord.py::test_external_sync_refused_when_writes_disabled` |

## Simulated provider

| Default | Enforced in | Tests |
| --- | --- | --- |
| Never used implicitly: it must be allowed and selected as the default provider or a listed fallback | `backend/ai_engine/settings.py`, `backend/ai_engine/routing.py` | `backend/tests/test_ai_engine_config.py::test_settings_default_to_safe_values`; `backend/tests/test_ai_engine_config.py::test_no_cross_provider_fallback_without_permission` |
| Always labelled `Simulated` (`simulated: true`, `label: "Simulated"`) in the run, usage record, recommendation, notification and UI; costs 0 | `backend/ai_engine/providers/` (simulated adapter), `backend/ai_engine/runs.py`, `backend/ai_engine/budgets.py`, `backend/ai_features/recommendations.py`, frontend AI pages | `backend/tests/test_ai_engine_providers.py::test_simulated_is_always_labelled`; `backend/tests/test_ai_engine_runs.py::test_inline_run_is_simulated_labelled_and_audited`; `backend/tests/test_ai_recommendations.py::test_simulated_flag_from_run`; `backend/tests/test_ai_recommendations.py::test_explicit_simulated_flag_wins_over_run_record`; `backend/tests/test_ai_pm_scheduler.py::test_scheduled_report_notifies_when_executed`; `frontend/src/pages/__tests__/ai-center.test.tsx › sends a request with the selected project and shows the run, Simulated label and proposed actions`; `frontend/src/pages/__tests__/ai-settings-usage.test.tsx › shows requests, tokens, Estimated and Simulated labels, budgets and unavailable metrics` |
| No real provider call in CI: evaluations run against the Simulated provider; the real-provider runner refuses to start when `CI` is set | `backend/ai_engine/evals/` | `backend/tests/test_ai_engine_evals.py::test_reference_dataset_passes_against_simulated_provider`; `backend/tests/test_ai_engine_evals.py::test_real_runner_is_opt_in_and_capped`; `backend/tests/test_ai_pm_evals.py::test_pm_dataset_passes_against_simulated_provider`; `backend/tests/test_ai_coord.py::test_coordination_eval_dataset_passes_against_simulated_provider` |

## Credentials

| Default | Enforced in | Tests |
| --- | --- | --- |
| Provider keys only in Secrets Manager under `pjsmidnightlabs/<env>/ai/<account_id>/<provider>`; never in DynamoDB, logs, responses or the browser | `backend/ai_engine/credentials.py` | `backend/tests/test_ai_engine_config.py::test_credentials_live_only_in_secrets_manager_and_are_never_returned`; `backend/tests/test_ai_engine_config.py::test_credentials_are_isolated_per_account`; `backend/tests/test_ai_api.py::test_status_reflects_flags_but_never_secrets_or_urls`; `backend/tests/test_ai_api.py::test_settings_secret_prefix_default_is_environment_scoped`; `frontend/src/pages/__tests__/ai-settings-usage.test.tsx › stores provider credentials write-only and shows only a masked status` |
| The AI API never reads a secret value; only the AI worker has `GetSecretValue`, on the AI prefix, under a permissions boundary | `backend/ai_api/routes.py`, `amplify/ai/resources.ts` | `backend/tests/test_ai_engine_config.py::test_api_never_reads_secret_values`; `amplify/ai/resources.test.ts › grants least privilege per function (tables, queue, secrets) and no wildcard actions`; `amplify/ai/resources.test.ts › applies the permissions boundary to both AI roles and keeps it within the AI resources`; `amplify/ai/resources.test.ts › passes the AI configuration (never a secret value) to the functions` |

## Native OpenCode runtime

| Default | Enforced in | Tests |
| --- | --- | --- |
| `[providers.opencode] enabled = false`; not reported to the website while disabled | `orchestrator/src/pml_orchestrator/config.py`, `orchestrator/src/pml_orchestrator/providers/opencode.py` | `orchestrator/tests/test_orch_opencode.py::test_configuration_defaults_and_validation`; `orchestrator/tests/test_orch_opencode.py::test_disabled_opencode_is_not_reported_to_the_website` |
| OpenCode 1.x refused (`allow_v1 = false`); web fetch and web search off; only the `build` agent allowed | `orchestrator/src/pml_orchestrator/config.py` | `orchestrator/tests/test_orch_opencode.py::test_configuration_defaults_and_validation` |
| Deny-by-default generated configuration with hard-deny policies (2.x) | `orchestrator/src/pml_orchestrator/providers/opencode.py` | `orchestrator/tests/test_orch_opencode.py::test_v2_config_is_deny_by_default_with_hard_denies` |

## Defaults without a test (open items)

* Untouched account defaults that are only enforced in `DEFAULT_SETTINGS` / `DEFAULT_BUDGET`
  (`backend/ai_engine/settings.py`) without a test that reads them: `scheduled_enabled: false`,
  `prompt_retention_days: 30`, `run_retention_days: 90`, `max_concurrent_runs: 3`, and the budget defaults
  (`daily_limit_usd`/`monthly_limit_usd: None`, `per_request_max_usd: 1`, `per_request_max_tokens: 200000`). The
  behaviour behind each of them is tested with explicit values (see the tables above).
* Run retention (`run_retention_days`, 90 days): no test at all.

## Turning AI off again (emergency AI shutdown)

1. **One account, immediately:** AI settings → General → AI off (`PUT /v1/ai/settings` with `enabled: false`). New
   requests get `409 ai_disabled`; queued runs are closed without a provider call.
2. **Whole platform:** set `PML_AI_ENABLED=false` in the Amplify environment and redeploy. The AI API refuses work,
   the worker's event source mapping is disabled, and runs left in the queue are closed as `ai_expired` once they are
   older than 30 minutes — never executed late.
3. **Revoke provider access:** `DELETE /v1/ai/providers/{provider}/credentials` (the secret is deleted without a
   recovery window), and set `PML_AI_BEDROCK_ENABLED=false` to remove the Bedrock permission.

See [operations.md](operations.md) for the runbook and [pilot.md](pilot.md#rollback-and-disable) for the pilot's
rollback steps.
