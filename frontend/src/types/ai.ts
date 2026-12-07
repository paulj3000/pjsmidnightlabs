/** v0.5.2 AI API (GET /v1/ai/status). No provider is configured in this release. */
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
  usage: { refused_requests: number; cost_usd: number };
}
