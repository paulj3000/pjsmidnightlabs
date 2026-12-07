/**
 * AI Code Review Manager calls on the AI API (v0.7, PML05): reviews bound to exact commits, findings (status,
 * proposals, source context), reports, verification ledger, dashboard, workflow templates and the advisory release
 * readiness analysis. See docs/api/openapi.yaml (tag AI) and docs/ai/code-review.md. Nothing here posts to GitHub.
 */
import type {
  FindingStatusUpdate,
  Proposal,
  ProposalAction,
  ReadinessView,
  Review,
  ReviewDashboard,
  ReviewDetail,
  ReviewFinding,
  ReviewReportMarkdown,
  ReviewRequest,
  SourceContext,
  VerificationLedger,
  WorkflowCatalog,
} from '../types/aiReview';
import { ApiError, type ApiClient, type ApiResult } from './apiClient';

export type ReviewQuery = Record<string, string | number | undefined>;

export interface AiReviewApi {
  listReviews(query: ReviewQuery, signal?: AbortSignal): Promise<ApiResult<{ items: Review[] }>>;
  createReview(body: ReviewRequest): Promise<Review>;
  getReview(reviewId: string, signal?: AbortSignal): Promise<ReviewDetail>;
  getReportMarkdown(reviewId: string, signal?: AbortSignal): Promise<ReviewReportMarkdown>;
  getVerification(reviewId: string, signal?: AbortSignal): Promise<VerificationLedger>;
  getFindingSource(reviewId: string, findingId: string, signal?: AbortSignal): Promise<SourceContext>;
  updateFinding(reviewId: string, findingId: string, body: FindingStatusUpdate): Promise<ReviewFinding>;
  proposeFromFinding(reviewId: string, findingId: string, action: ProposalAction): Promise<Proposal>;
  getDashboard(projectId?: string, signal?: AbortSignal): Promise<ReviewDashboard>;
  getWorkflowTemplates(signal?: AbortSignal): Promise<WorkflowCatalog>;
  getReadiness(projectId: string, rcId: string, signal?: AbortSignal): Promise<ReadinessView>;
  startReadiness(projectId: string, rcId: string): Promise<ReadinessView>;
}

const notConfigured = () =>
  Promise.reject(new ApiError(0, 'ai_not_configured', 'The AI API is not configured for this site.'));

export function createAiReviewApi(client: ApiClient | null | undefined): AiReviewApi {
  if (!client) {
    return {
      listReviews: notConfigured,
      createReview: notConfigured,
      getReview: notConfigured,
      getReportMarkdown: notConfigured,
      getVerification: notConfigured,
      getFindingSource: notConfigured,
      updateFinding: notConfigured,
      proposeFromFinding: notConfigured,
      getDashboard: notConfigured,
      getWorkflowTemplates: notConfigured,
      getReadiness: notConfigured,
      startReadiness: notConfigured,
    };
  }
  const enc = encodeURIComponent;
  const review = (id: string) => `/v1/ai/reviews/${enc(id)}`;
  const finding = (id: string, fid: string, action: string) => `${review(id)}/findings/${enc(fid)}/${action}`;
  const readiness = (pid: string, rc: string) => `/v1/ai/projects/${enc(pid)}/releases/${enc(rc)}/readiness`;
  const get = async <T>(path: string, signal?: AbortSignal, query?: ReviewQuery) =>
    (await client.request<T>(path, { signal, query })).data;
  const post = async <T>(path: string, body: unknown) =>
    (await client.request<T>(path, { method: 'POST', body })).data;
  return {
    listReviews: (query, signal) => client.request<{ items: Review[] }>('/v1/ai/reviews', { query, signal }),
    createReview: (body) => post<Review>('/v1/ai/reviews', body),
    getReview: (id, signal) => get<ReviewDetail>(review(id), signal),
    getReportMarkdown: (id, signal) =>
      get<ReviewReportMarkdown>(`${review(id)}/report`, signal, { format: 'markdown' }),
    getVerification: (id, signal) => get<VerificationLedger>(`${review(id)}/verification`, signal),
    getFindingSource: (id, fid, signal) => get<SourceContext>(finding(id, fid, 'source'), signal),
    updateFinding: (id, fid, body) => post<ReviewFinding>(finding(id, fid, 'status'), body),
    proposeFromFinding: (id, fid, action) => post<Proposal>(finding(id, fid, 'propose'), { action }),
    getDashboard: (projectId, signal) =>
      get<ReviewDashboard>(
        '/v1/ai/review/dashboard',
        signal,
        projectId ? { project_id: projectId } : undefined,
      ),
    getWorkflowTemplates: (signal) => get<WorkflowCatalog>('/v1/ai/review/workflow-templates', signal),
    getReadiness: (pid, rc, signal) => get<ReadinessView>(readiness(pid, rc), signal),
    startReadiness: (pid, rc) => post<ReadinessView>(readiness(pid, rc), {}),
  };
}
