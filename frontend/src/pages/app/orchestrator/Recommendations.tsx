import { useState } from 'react';
import { Link } from 'react-router';
import { ConfirmDialog } from '../../../components/orchestrator/ConfirmDialog';
import { OrchestratorNav } from '../../../components/orchestrator/OrchestratorNav';
import { withProject } from '../../../components/orchestrator/constants';
import { useOrchestratorOptions } from '../../../components/orchestrator/useOrchestratorOptions';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW, PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import type { Recommendation } from '../../../types/orchestrator';
import { errorMessage } from '../../../services/apiClient';
import { formatDateTime, labelize, relativeTime } from '../../../utils/format';
import { ActionError, useLoader } from '../qa/pageKit';

/** Only same-origin app paths become links ("/x", never "//host" or other schemes). */
const appPath = (link: string | null | undefined) => (link && /^\/(?!\/)/.test(link) ? link : null);

function targetLink(r: Recommendation): string | null {
  const t = r.target;
  if (!t) return null;
  const project = t.project_id ?? r.project_id;
  if (t.type === 'task') return withProject(`/tasks/${encodeURIComponent(t.id)}`, project);
  if (t.type === 'job') return `/orchestrator/jobs/${encodeURIComponent(t.id)}`;
  if (t.type === 'defect') return withProject(`/qa/defects/${encodeURIComponent(t.id)}`, project);
  return null;
}

export default function Recommendations() {
  useDocumentTitle('Recommendations');
  const api = useApi();
  const { projects } = useOrchestratorOptions();
  const [f, setF] = useQueryParams(['project'] as const);
  const pager = useCursorPager(f.project);
  const state = useLoader(
    (signal) =>
      api.orchestrator.listRecommendations(
        { status: 'pending', project_id: f.project || undefined, limit: 25, cursor: pager.cursor },
        signal,
      ),
    `recs:${f.project}:${pager.cursor ?? ''}`,
  );
  const [resolved, setResolved] = useState<Record<string, 'applied' | 'dismissed'>>({});
  const [applying, setApplying] = useState<Recommendation | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [dialogError, setDialogError] = useState<unknown>(null);
  const projectName = (id: string | null | undefined) =>
    id ? (projects.find((p) => p.project_id === id)?.name ?? id) : 'All projects';

  async function apply(r: Recommendation) {
    setBusy(r.recommendation_id);
    setDialogError(null);
    try {
      await api.orchestrator.applyRecommendation(r.recommendation_id);
      setResolved((prev) => ({ ...prev, [r.recommendation_id]: 'applied' }));
      setApplying(null);
    } catch (err) {
      setDialogError(err);
    } finally {
      setBusy(null);
    }
  }

  async function dismiss(r: Recommendation) {
    setBusy(r.recommendation_id);
    setError(null);
    try {
      await api.orchestrator.dismissRecommendation(r.recommendation_id);
      setResolved((prev) => ({ ...prev, [r.recommendation_id]: 'dismissed' }));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  }

  const items = (state.data?.data.items ?? []).filter((r) => !resolved[r.recommendation_id]);
  const resolvedCount = Object.keys(resolved).length;

  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        title="Recommendations"
        description="Suggestions from your workflow rules. Nothing happens until you apply one; applying never verifies a task or closes a defect."
      />
      <OrchestratorNav />
      <section className="card" aria-label="Pending recommendations">
        <div className={FILTER_ROW} role="search">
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
        </div>
        <ActionError error={error} />
        {resolvedCount > 0 && (
          <Notice kind="success">
            {Object.values(resolved).filter((v) => v === 'applied').length} applied,{' '}
            {Object.values(resolved).filter((v) => v === 'dismissed').length} dismissed.
          </Notice>
        )}
        {state.loading && <Loading label="Loading recommendations…" />}
        {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
        {state.data &&
          (items.length === 0 ? (
            <EmptyState title="No pending recommendations" />
          ) : (
            <ul className="m-0 flex list-none flex-col gap-3 p-0">
              {items.map((r) => {
                const link = appPath(r.link) ?? targetLink(r);
                return (
                  <li
                    key={r.recommendation_id}
                    data-testid="recommendation"
                    className="rounded-control border border-line p-3"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <strong className="wrap-anywhere">{r.title}</strong>
                        <div className="text-[0.8rem] text-muted">
                          {labelize(r.kind)} · {projectName(r.project_id)}
                          {r.rule_name ? ` · rule “${r.rule_name}”` : ''} ·{' '}
                          <span title={formatDateTime(r.created_at)}>{relativeTime(r.created_at)}</span>
                        </div>
                      </div>
                      <div className="flex flex-none gap-2">
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          disabled={busy !== null}
                          onClick={() => {
                            setDialogError(null);
                            setApplying(r);
                          }}
                          aria-label={`Apply: ${r.title}`}
                        >
                          Apply
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={busy !== null}
                          onClick={() => void dismiss(r)}
                          aria-label={`Dismiss: ${r.title}`}
                        >
                          Dismiss
                        </button>
                      </div>
                    </div>
                    {r.description && (
                      <p className="mt-2 mb-0 whitespace-pre-wrap wrap-anywhere">{r.description}</p>
                    )}
                    {link && (
                      <p className="mt-1 mb-0 text-[0.85rem]">
                        <Link to={link}>
                          Open {r.target ? labelize(r.target.type).toLowerCase() : 'details'}
                        </Link>
                      </p>
                    )}
                  </li>
                );
              })}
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
      {applying && (
        <ConfirmDialog
          title="Apply recommendation"
          confirmLabel="Apply"
          busy={busy === applying.recommendation_id}
          error={dialogError}
          onCancel={() => setApplying(null)}
          onConfirm={() => void apply(applying)}
        >
          <p className="wrap-anywhere">
            <strong>{applying.title}</strong>
          </p>
          {applying.description && (
            <p className="whitespace-pre-wrap wrap-anywhere">{applying.description}</p>
          )}
          <p className="text-[0.9rem] text-muted">
            Applying records the change as made by you. It never verifies a task, closes a defect or changes
            an external system without its own confirmation.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}
