import { useState } from 'react';
import { Link } from 'react-router';
import { Pager } from '../../../components/Pager';
import { ExternalLink, FILTER_ROW } from '../../../components/Platform';
import { plainValue, SYNC_FIELD_LABELS } from '../../../components/integrations/integrationLabels';
import { IntegrationsPage } from '../../../components/integrations/IntegrationsKit';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { SyncConflict } from '../../../types/integrations';
import { formatDateTime, labelize, relativeTime } from '../../../utils/format';
import { ActionError, useLoader } from '../qa/pageKit';
import { qaLink, useQaProject } from '../qa/useQaProject';

type Resolution = NonNullable<SyncConflict['resolution']>;

const RESOLUTION_LABELS: Record<Resolution, string> = {
  keep_midnight_labs: 'Kept the Midnight Labs value',
  keep_external: 'Kept the external value',
  dismiss: 'Dismissed',
};

export default function Conflicts() {
  useDocumentTitle('Synchronization conflicts');
  return (
    <IntegrationsPage
      title="Synchronization conflicts"
      description="A shared field changed both here and in the external tool since the last sync. Nothing is overwritten until you choose."
    >
      <ConflictList />
    </IntegrationsPage>
  );
}

function ConflictList() {
  const api = useApi();
  const { projects } = useQaProject();
  const [f, setF] = useQueryParams(['project', 'status'] as const);
  const status = f.status || 'open';
  const filterKey = JSON.stringify([f.project, status]);
  const pager = useCursorPager(filterKey);
  const list = useLoader(
    (signal) =>
      api.integrations.listConflicts(
        {
          project_id: f.project || undefined,
          status: status === 'all' ? undefined : status,
          limit: 25,
          cursor: pager.cursor,
        },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const [resolved, setResolved] = useState<Record<string, SyncConflict>>({});
  const data = list.data;

  return (
    <section className="card" aria-label="Conflicts">
      <div className={FILTER_ROW} role="search">
        <select
          aria-label="Filter by project"
          value={f.project}
          onChange={(e) => setF({ project: e.target.value })}
        >
          <option value="">All projects</option>
          {(projects ?? []).map((p) => (
            <option key={p.project_id} value={p.project_id}>
              {p.name}
            </option>
          ))}
        </select>
        <select
          aria-label="Filter by status"
          value={status}
          onChange={(e) => setF({ status: e.target.value === 'open' ? '' : e.target.value })}
        >
          <option value="open">Open</option>
          <option value="resolved">Resolved</option>
          <option value="all">All</option>
        </select>
      </div>
      {list.loading && <Loading label="Loading conflicts…" />}
      {list.error && !data && <ErrorState message={errorMessage(list.error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title={status === 'open' ? 'No open conflicts' : 'No conflicts'} />
        ) : (
          <>
            <ul className="m-0 flex list-none flex-col gap-3 p-0" aria-label="Conflict list">
              {data.data.items.map((c) => (
                <ConflictCard
                  key={c.conflict_id}
                  c={resolved[c.conflict_id] ?? c}
                  onResolved={(next) => setResolved((prev) => ({ ...prev, [next.conflict_id]: next }))}
                />
              ))}
            </ul>
            <Pager
              page={pager.page}
              hasNext={!!data.pagination?.next_cursor}
              onPrev={pager.prev}
              onNext={() => pager.next(data.pagination?.next_cursor)}
            />
          </>
        ))}
    </section>
  );
}

function ConflictCard({ c, onResolved }: { c: SyncConflict; onResolved: (c: SyncConflict) => void }) {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const field = SYNC_FIELD_LABELS[c.field] ?? labelize(c.field);

  async function resolve(resolution: Resolution) {
    setBusy(true);
    setError(null);
    try {
      onResolved(await api.integrations.resolveConflict(c.conflict_id, { resolution }));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="rounded border border-line p-3" data-testid="conflict-card">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="wrap-anywhere">
          <strong>{field}</strong> on{' '}
          <Link to={qaLink(`/tasks/${c.task_id}`, c.project_id)}>{c.task_key || c.task_id}</Link>{' '}
          <span className="text-muted">
            · {labelize(c.provider)} item{' '}
            {c.external_url ? (
              <ExternalLink href={c.external_url}>{c.external_id}</ExternalLink>
            ) : (
              c.external_id
            )}
          </span>
        </div>
        <span className="text-[0.82rem] text-muted" title={formatDateTime(c.detected_at)}>
          Detected {relativeTime(c.detected_at)}
        </span>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <div>
          <div className="text-[0.8rem] font-semibold text-muted">Midnight Labs value</div>
          <pre className="m-0 whitespace-pre-wrap wrap-anywhere text-[0.88rem]" data-testid="ml-value">
            {plainValue(c.midnight_labs_value)}
          </pre>
        </div>
        <div>
          <div className="text-[0.8rem] font-semibold text-muted">{labelize(c.provider)} value</div>
          <pre className="m-0 whitespace-pre-wrap wrap-anywhere text-[0.88rem]" data-testid="external-value">
            {plainValue(c.external_value)}
          </pre>
        </div>
      </div>
      <ActionError error={error} />
      {c.status === 'resolved' ? (
        <Notice kind="success">
          {c.resolution ? RESOLUTION_LABELS[c.resolution] : 'Resolved'}
          {c.resolved_by && ` by ${c.resolved_by}`}
          {c.resolved_at && ` · ${formatDateTime(c.resolved_at)}`}
        </Notice>
      ) : (
        <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label={`Resolve ${field} conflict`}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={busy}
            onClick={() => void resolve('keep_midnight_labs')}
          >
            Keep Midnight Labs value
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={() => void resolve('keep_external')}
          >
            Keep {labelize(c.provider)} value
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={() => void resolve('dismiss')}
          >
            Dismiss
          </button>
        </div>
      )}
    </li>
  );
}
