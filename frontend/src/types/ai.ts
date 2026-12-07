/**
 * AI API (GET /v1/ai/status). v0.5.2 fields are unchanged; v0.6 (Shared AI Engine) adds the optional account-aware
 * fields below. Amounts are estimates. A simulated provider is always labelled "Simulated" in run results.
 */
export interface AiStatus {
  service: 'ai';
  api_version: string;
  release: string;
  ai_enabled: boolean;
  processing_available: boolean;
  providers: string[];
  provider_status: 'configured' | 'not_configured';
  supported_providers: string[];
  bedrock_enabled: boolean;
  queue_configured: boolean;
  limits: { paid_calls: 'disabled' | 'enabled'; budget_boundary: string };
  usage: { refused_requests: number; cost_usd: number; cost_kind?: 'estimated' };
  /** v0.6: the account's own AI switch (the platform flag is `ai_enabled`). */
  account_enabled?: boolean;
  /** v0.6: true when the only usable provider is the simulated one. */
  simulated_only?: boolean;
  /** v0.6: every provider adapter the engine knows (verified or not; see GET /v1/ai/providers). */
  adapters?: string[];
  /** v0.6: operating mode. AI never executes anything in any mode. */
  mode?: 'advisory' | 'assisted' | 'policy';
}
