/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL?: string;
  readonly VITE_REPORT_API_URL?: string;
  readonly VITE_REALTIME_URL?: string;
  /** v0.5.2: optional AI API base URL (custom.services.ai_api_url wins). */
  readonly VITE_AI_API_URL?: string;
  readonly VITE_AWS_REGION?: string;
  readonly VITE_COGNITO_USER_POOL_ID?: string;
  readonly VITE_COGNITO_USER_POOL_CLIENT_ID?: string;
  readonly VITE_AUTH_MODE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
