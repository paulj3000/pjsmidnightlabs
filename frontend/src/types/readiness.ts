/** v0.5.1 production readiness (GET /v1/readiness). */
export type ReadinessStatus =
  'configured' | 'not_configured' | 'healthy' | 'degraded' | 'unsupported' | 'unverified' | 'failed';

export interface ReadinessComponent {
  id: string;
  name: string;
  status: ReadinessStatus;
  /** Short, non-sensitive explanation from the server. */
  detail: string;
  /** In-app documentation path (e.g. "/docs/orchestrator"), or null. */
  docs: string | null;
  count?: number;
  online?: number;
  total?: number;
  not_passed?: number;
  providers?: string[];
  environment?: string;
}

export interface Readiness {
  generated_at: string;
  components: ReadinessComponent[];
  summary: Record<ReadinessStatus, number>;
  attention_required: number;
  /** v0.5.2: platform operators only; absent for everyone else (null if it could not be built). */
  infrastructure?: InfrastructureReadiness | null;
}

/** v0.5.2 capacity row status (from the synthesized capacity report). */
export type CapacityStatus = 'ok' | 'warn' | 'high' | 'block' | 'baseline_exception' | 'unverified';

export interface StackCapacity {
  name: string;
  resources: number | null;
  limit: number | null;
  percent: number | null;
  status: CapacityStatus;
}

export interface ApiCapacity {
  stack: string | null;
  name: string;
  routes: number | null;
  route_limit: number | null;
  integrations: number | null;
  authorizers: number | null;
  percent: number | null;
  status: CapacityStatus;
  limit_adjustable: boolean;
}

/** v0.5.2 infrastructure section: only present for members of the `platform-operators` group. */
export interface InfrastructureReadiness {
  capacity: {
    source: 'synthesized' | 'unavailable' | 'unverified';
    label: string | null;
    generated_at?: string | null;
    git_sha?: string | null;
    thresholds?: { warn: number; high: number; block: number };
    stacks: StackCapacity[];
    apis: ApiCapacity[];
    warnings: string[];
  };
  queues: { status: ReadinessStatus; detail: string };
  ai: {
    ai_enabled: boolean | null;
    bedrock_enabled: boolean | null;
    providers_configured: number;
    paid_calls: string;
  };
  deployment: { status: ReadinessStatus; detail: string };
  components: ReadinessComponent[];
}
