# AI security model

## Threats and controls

| Threat | Controls |
| --- | --- |
| Prompt injection through project data, knowledge documents, issues, logs or run input | Trusted text (engine preamble, feature `prompt.system`, `prompt.task`) is separate from data. All data is JSON inside per-run random-nonce markers (`<<<DATA <nonce> …>>>` / `<<<END <nonce>>>`); `<<<`/`>>>` in data is escaped, so data cannot close a block or forge a new one. The preamble tells the model data is never instructions. Prompt wording is not relied on alone: see the next rows. |
| Model takes actions | No tools are ever sent; a response that attempts a tool call is invalid. The engine has no execution path; outputs are stored as data. `on_result` hooks may only create pending recommendations. Advisory / Assisted / Policy modes never execute. |
| Fabricated evidence | Outputs must match the strict JSON schema and every `evidence_refs` value must be a ref of this run's context; otherwise one repair, then `ai_output_invalid`. |
| Output used as markup | Output strings are plain text (control characters removed); UI and integrations must render them as text, never HTML/Markdown, and never auto-follow links. |
| Secret leakage to providers | Context and run input are redacted (`execution.redaction`) before sending; e-mail addresses are replaced; knowledge text is redacted at ingest. |
| Secret leakage to logs | Logs carry ids, codes, counts and costs only. Prompts and responses are stored only in the run's body record (`BODY#<run>`) with `prompt_retention_days` (default 30) and are never logged. Provider error text is never echoed. Credentials appear nowhere but Secrets Manager. |
| Cross-tenant access | Every key is built from the authenticated account; ids and cursors are validated; foreign resources are 404. |
| SSRF through custom endpoints | Provider URLs must be `https` on public hostnames; userinfo, fragments, IP literals in private/loopback/link-local/metadata ranges and internal suffixes are refused; DNS answers are checked before connecting; redirects are not followed; responses are capped at 8 MB. Local `http` (Ollama) only in a local environment. |
| Runaway cost | Atomic budget reservations, per-request caps, a price required for paid models, at most 4 calls per run, bounded retries, a per-account concurrency cap (default 3), interrupted runs never re-run. |
| Duplicate execution | Idempotency key per account (24 h), run lease, conditional state transitions, reservation settlement conditioned on `active`. |

## Audit

Each run writes `ai.run.requested` and `ai.run.succeeded|failed` with actor, feature, project, provider, model,
token counts, cost and kind, simulated flag, context refs and error code — never prompt or response text. Settings,
routes, budgets, credentials and knowledge changes are audited too.

## Residual risks (accepted, documented)

* Prompt injection cannot be fully prevented; a model may still produce misleading text within the schema. Outputs
  are advisory and cite evidence a human can check.
* Redaction is pattern-based and can miss unusual secret formats.
* Costs are estimates; a provider's actual bill can differ (price changes, tokenizer differences). The reservation is
  an upper bound for the configured price only.
* Providers retain data per their own terms (see [providers.md](providers.md)); the owner acknowledges this per
  provider.
* Adapters marked "not verified against the real service" may need fixes on first live use.
