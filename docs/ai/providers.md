# AI providers

Model identifiers, context windows, capability flags and prices are **configuration**: the platform catalog
`backend/ai_engine/catalog.json` (each entry with `source_url` and `read_date`) plus the owner's routing settings
(`PUT /v1/ai/routes`). No feature or engine logic names a model. `GET /v1/ai/providers` returns the catalog, the
support level, the data-handling note and the masked credential status per provider.

## Support levels (honest flags)

| Provider | Support | API used | Auth | What was verified |
| --- | --- | --- | --- | --- |
| Amazon Bedrock | supported | Converse (`bedrock-runtime`, boto3) with `outputConfig.textFormat` JSON schema | Lambda role (no stored key) | Request/response shapes against the botocore service model shipped in the repo's botocore (Stubber tests); IAM per AWS docs. **Not** exercised against the live service from this repo. |
| OpenAI | supported | Responses API, `store: false`, strict `json_schema` | API key | Request/response contract per the official API reference, with recorded responses. **Not** called live from CI. |
| Anthropic | adapter, not verified against the real service | Messages API, `output_config.format` JSON schema, no sampling parameters | API key | Mocked HTTP tests only. |
| Google Gemini | adapter, not verified against the real service | `generateContent` with `responseJsonSchema` | API key (`x-goog-api-key` header) | Mocked HTTP tests only. Use a **paid-tier** key. |
| Azure OpenAI | adapter, not verified against the real service | v1 Responses API on `https://<resource>.openai.azure.com/openai/v1`, `store: false` | API key (`api-key` header) | Mocked HTTP tests only. The model is your **deployment name** (add it as a custom model with a price). |
| OpenAI-compatible (OpenRouter, Ollama, gateways) | adapter, not verified against a real endpoint | Chat Completions with `response_format` | API key optional | Mocked HTTP tests only. Behaviour depends on the gateway. |
| Simulated | simulated | none (deterministic fixtures) | none | Fully tested; always labelled `Simulated`. |

"Supported" means the adapter follows the verified provider documentation and is the recommended production path;
it does not mean this repository made a live call. The first real call of each provider should be an owner-run
`POST /v1/ai/providers/{provider}/test` (a free, read-only check) followed by one small run.

## Data handling (summary; read the provider's own terms)

* **Bedrock** — `us.` geographic inference profiles called in the deployment Region (default `us-west-1`, override
  `PML_AI_BEDROCK_REGION`); data is processed only in US Regions (us-east-1, us-east-2, us-west-1, us-west-2).
  `global.` profiles are refused by the engine and denied by IAM. Third-party models auto-subscribe on first use
  (AWS Marketplace permissions are **not** granted to the Lambda role; an administrator performs the first call or
  enables model access).
* **OpenAI** — the engine always sends `store: false`; API data is not used for training by default; abuse-monitoring
  logs may be retained up to 30 days. Zero Data Retention needs a separate OpenAI approval.
* **Anthropic** — inputs/outputs are deleted within 30 days by default and are not used for training by default.
* **Gemini** — only paid-tier keys: on unpaid tiers Google may use prompts and humans may review them. No residency
  control (use Vertex AI where that matters). Grounding tools are never enabled.
* **Azure OpenAI** — prompts and completions are not shared with OpenAI; prefer Data Zone (US) deployments.
* **OpenAI-compatible** — entirely up to the endpoint operator. Only `https` endpoints on public hosts are accepted in
  deployed environments (`http://localhost` such as Ollama only in local development, with `local: true`).

An owner must **acknowledge** a provider's data handling (`acknowledge_data_handling` in `PUT /v1/ai/settings`)
before it can be allowed. The acknowledgement (who, when) is stored with the settings and audited.

## Setup checklist (per account)

1. Platform operator: deploy with `PML_AI_ENABLED=true` (and `PML_AI_BEDROCK_ENABLED=true` for Bedrock).
2. Owner: `PUT /v1/ai/budgets` with `daily_limit_usd` and `monthly_limit_usd`.
3. Owner: `PUT /v1/ai/settings` with `acknowledge_data_handling: [provider]`, `allowed_providers`,
   `default_provider`, and `enabled: true`. Optional: `fallback_providers`, `provider_options`
   (Azure `endpoint`, OpenAI `organization`/`project`, OpenAI-compatible `base_url`/`auth_style`/`json_schema`).
4. Owner (key providers): `PUT /v1/ai/providers/{provider}/credentials` with `{"api_key": "..."}`.
5. Owner: `POST /v1/ai/providers/{provider}/test`, then `GET /v1/ai/runs/{runId}`.

## Simulated

`simulated` returns each feature's deterministic fixture (`FeatureSpec.simulated_output`), cites only refs that were
in the context, reports synthetic token counts and costs 0. Results carry `simulated: true` and `label: "Simulated"`
in the run, the usage record and the API. It is never used implicitly: an account must allow it and select it as the
default provider or a fallback.
