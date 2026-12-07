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
}
