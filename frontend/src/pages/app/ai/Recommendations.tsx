/**
 * AI Recommendation Center (v0.6, spec section 25): every AI recommendation across features, filterable by status,
 * kind and project. Nothing here runs by itself: an item is reviewed on its detail page (preview, approve, apply).
 */
import { Link } from 'react-router';
import {
  AiNav,
  ImpactBadge,
  ModeBadge,
  OperationBadge,
  RecStatusBadge,
  RequireAi,
  SimulatedBadge,
  labelOf,
  modeHint,
} from '../../../components/ai/AiKit';
import { useOrchestratorOptions } from '../../../components/orchestrator/useOrchestratorOptions';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW, PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import type { AiApi } from '../../../services/aiApi';
import { errorMessage } from '../../../services/apiClient';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { useLoader } from '../qa/pageKit';

const STATUS_FILTERS = [
  { value: 'draft,proposed,awaiting_approval,approved', label: 'Open' },
  { value: 'proposed', label: 'Proposed' },
  { value: 'awaiting_approval', label: 'Awaiting approval' },
  { value: 'approved', label: 'Approved' },
  { value: 'executing', label: 'Executing' },
  { value: 'executed', label: 'Executed' },
  { value: 'failed', label: 'Failed' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'expired', label: 'Expired' },
  { value: 'superseded', label: 'Superseded' },
  { value: 'draft', label: 'Draft' },
];

const KINDS = [
  'task',
  'requirement',
  'priority_change',
  'agent_assignment',
  'execution_job',
  'qa_plan',
  'defect',
  'regression_tests',
  'external_sync',
  'project_status',
  'cancellation',
  'report',
];

export default function Recommendations() {
  useDocumentTitle('AI recommendations');
  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        title="Recommendation Center"
        description="Everything AI proposes waits here for a person. Nothing changes until an authorized user approves and applies a recommendation (or an owner policy auto-applies a low-impact one)."
      />
      <AiNav />
      <RequireAi>{(ai) => <RecommendationList ai={ai} />}</RequireAi>
    </div>
  );
}

function RecommendationList({ ai }: { ai: AiApi }) {
  const { projects } = useOrchestratorOptions();
  const [f, setF] = useQueryParams(['status', 'kind', 'project'] as const);
  const status = f.status || STATUS_FILTERS[0].value;
  const key = `${status}:${f.kind}:${f.project}`;
  const pager = useCursorPager(key);
  const state = useLoader(
    (signal) =>
      ai.listRecommendations(
        {
          status,
          kind: f.kind || undefined,
          project_id: f.project || undefined,
          limit: 25,
          cursor: pager.cursor,
        },
        signal,
      ),
    `airecs:${key}:${pager.cursor ?? ''}`,
  );
  const projectName = (id: string | null) =>
    id ? (projects.find((p) => p.project_id === id)?.name ?? id) : 'Account-wide';
  const mode = state.data?.data.mode;
  const items = state.data?.data.items ?? [];

  return (
    <section className="card" aria-label="AI recommendations">
      <div className={FILTER_ROW} role="search">
        <select
          aria-label="Filter by status"
          value={status}
          onChange={(e) => setF({ status: e.target.value })}
        >
          {STATUS_FILTERS.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <select aria-label="Filter by kind" value={f.kind} onChange={(e) => setF({ kind: e.target.value })}>
          <option value="">All kinds</option>
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {labelOf(k)}
            </option>
          ))}
        </select>
        <select
          aria-label="Filter by project"
          value={f.project}
          onChange={(e) => setF({ project: e.target.value })}
        >
          <option value="">All projects</option>
          {projects.map((p) => (
            <option key={p.project_id} value={p.project_id}>
              {p.name}
            </option>
          ))}
        </select>
        {mode && (
          <span className="flex items-center gap-2 text-[0.85rem] text-muted">
            <ModeBadge mode={mode} /> {modeHint(mode)}
          </span>
        )}
      </div>
      {state.loading && <Loading label="Loading recommendations…" />}
      {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
      {state.data &&
        (items.length === 0 ? (
          <EmptyState title="No recommendations">
            Ask the <Link to="/ai">Command Center</Link> for an analysis; proposed actions appear here.
          </EmptyState>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-3 p-0">
            {items.map((r) => (
              <li
                key={r.recommendation_id}
                data-testid="ai-recommendation"
                className="rounded-control border border-line p-3"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <Link
                      to={`/ai/recommendations/${encodeURIComponent(r.recommendation_id)}`}
                      className="wrap-anywhere"
                    >
                      <strong>{r.title}</strong>
                    </Link>
                    <div className="text-[0.8rem] text-muted">
                      {labelOf(r.kind)} · {projectName(r.project_id)}
                      {r.feature ? ` · ${r.feature}` : ''} ·{' '}
                      <span title={formatDateTime(r.created_at)}>{relativeTime(r.created_at)}</span>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <RecStatusBadge status={r.status} />
                    <OperationBadge operation={r.operation} />
                    <ImpactBadge impact={r.impact} />
                    <SimulatedBadge simulated={r.simulated} />
                  </div>
                </div>
                <p className="mt-2 mb-0 whitespace-pre-wrap wrap-anywhere">{r.summary}</p>
              </li>
            ))}
          </ul>
        ))}
      {state.data && (
        <Pager
          page={pager.page}
          hasNext={!!state.data.pagination?.next_cursor}
          onPrev={pager.prev}
          onNext={() => pager.next(state.data?.pagination?.next_cursor)}
        />
      )}
    </section>
  );
}
