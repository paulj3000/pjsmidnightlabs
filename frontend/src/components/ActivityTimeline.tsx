import { useState } from 'react';
import { Link } from 'react-router';
import { useAutoRefresh } from '../hooks/useAutoRefresh';
import { useCursorPager } from '../hooks/useCursorPager';
import { useQueryParams } from '../hooks/useQueryParams';
import { useApi } from '../services/ApiContext';
import { errorMessage } from '../services/apiClient';
import type { ActivityEvent, PlatformOverview } from '../types/platform';
import { formatDateTime, labelize, relativeTime } from '../utils/format';
import { DataSummary } from './JsonView';
import { Pager } from './Pager';
import { ExternalLink, FILTER_ROW, SeverityBadge } from './Platform';
import { RefreshBar } from './RefreshBar';
import { EmptyState, ErrorState, Loading } from './States';

const FILTER_KEYS = [
  'from',
  'to',
  'project_id',
  'repo_id',
  'agent_id',
  'category',
  'severity',
  'q',
  'heartbeats',
] as const;
type FilterKey = (typeof FILTER_KEYS)[number];
type Filters = Record<FilterKey, string>;

const EMPTY: Filters = Object.fromEntries(FILTER_KEYS.map((k) => [k, ''])) as Filters;
const CATEGORIES = ['agent', 'github', 'project', 'qa', 'system'];
const SEVERITIES = ['error', 'warning', 'success', 'info', 'debug'];

interface Props {
  /** Fixed scope (e.g. a project page): these filters are always applied and not shown. */
  scope?: { project_id?: string; repo_id?: string; agent_id?: string };
  /** Keep filters in the URL (the Activity page) instead of local state (embedded timelines). */
  urlState?: boolean;
  /** Choices for the project / repository / agent filters. */
  options?: PlatformOverview['options'];
  pageSize?: number;
  title?: string;
}

/** Unified, filterable timeline of agent, GitHub and project events (newest first, paginated). */
export function ActivityTimeline({ scope = {}, urlState = false, options, pageSize = 25, title }: Props) {
  const api = useApi();
  const [urlFilters, setUrlFilters] = useQueryParams(FILTER_KEYS);
  const [localFilters, setLocalFilters] = useState<Filters>(EMPTY);
  const f = urlState ? urlFilters : localFilters;
  const setF = (patch: Partial<Filters>) =>
    urlState ? setUrlFilters(patch) : setLocalFilters((prev) => ({ ...prev, ...patch }));

  const query = {
    from: f.from ? new Date(`${f.from}T00:00:00`).toISOString() : undefined,
    to: f.to ? new Date(`${f.to}T23:59:59.999`).toISOString() : undefined,
    project_id: scope.project_id ?? f.project_id,
    repo_id: scope.repo_id ?? f.repo_id,
    agent_id: scope.agent_id ?? f.agent_id,
    category: f.category,
    severity: f.severity,
    q: f.q.trim(),
    include_heartbeats: f.heartbeats === '1' ? 'true' : undefined,
  };
  const filterKey = JSON.stringify(query);
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) => api.listActivity({ ...query, limit: pageSize, cursor: pager.cursor }, signal),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  const filtered = Object.entries(f).some(([, v]) => v);

  return (
    <section className="card" aria-labelledby="activity-heading">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 id="activity-heading">{title ?? 'Activity'}</h2>
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      <div className={FILTER_ROW} role="search" aria-label="Activity filters">
        <input
          type="search"
          placeholder="Search activity…"
          aria-label="Search activity"
          value={f.q}
          onChange={(e) => setF({ q: e.target.value })}
        />
        <label className="flex items-center gap-1.5 text-[0.85rem] text-muted">
          From
          <input
            type="date"
            aria-label="From date"
            value={f.from}
            onChange={(e) => setF({ from: e.target.value })}
          />
        </label>
        <label className="flex items-center gap-1.5 text-[0.85rem] text-muted">
          To
          <input
            type="date"
            aria-label="To date"
            value={f.to}
            onChange={(e) => setF({ to: e.target.value })}
          />
        </label>
        {options && !scope.project_id && (
          <select
            aria-label="Project"
            value={f.project_id}
            onChange={(e) => setF({ project_id: e.target.value })}
          >
            <option value="">All projects</option>
            {options.projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name}
              </option>
            ))}
          </select>
        )}
        {options && !scope.repo_id && (
          <select
            aria-label="Repository"
            value={f.repo_id}
            onChange={(e) => setF({ repo_id: e.target.value })}
          >
            <option value="">All repositories</option>
            {options.repositories.map((r) => (
              <option key={r.repo_id} value={r.repo_id}>
                {r.full_name}
              </option>
            ))}
          </select>
        )}
        {options && !scope.agent_id && (
          <select aria-label="Agent" value={f.agent_id} onChange={(e) => setF({ agent_id: e.target.value })}>
            <option value="">All agents</option>
            {options.agents.map((a) => (
              <option key={a.agent_id} value={a.agent_id}>
                {a.agent_name}
              </option>
            ))}
          </select>
        )}
        <select
          aria-label="Event type"
          value={f.category}
          onChange={(e) => setF({ category: e.target.value })}
        >
          <option value="">All types</option>
          {CATEGORIES.map((c) => (
            <option key={c} value={c}>
              {labelize(c)}
            </option>
          ))}
        </select>
        <select aria-label="Severity" value={f.severity} onChange={(e) => setF({ severity: e.target.value })}>
          <option value="">Any severity</option>
          {SEVERITIES.map((s) => (
            <option key={s} value={s}>
              {labelize(s)}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-1.5 text-[0.85rem] text-muted">
          <input
            type="checkbox"
            checked={f.heartbeats === '1'}
            onChange={(e) => setF({ heartbeats: e.target.checked ? '1' : '' })}
          />
          Show heartbeats
        </label>
        {filtered && (
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => (urlState ? setUrlFilters(EMPTY) : setLocalFilters(EMPTY))}
          >
            Clear filters
          </button>
        )}
      </div>

      {loading && <Loading label="Loading activity…" />}
      {error && !data && <ErrorState message={errorMessage(error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title={filtered ? 'No activity matches these filters' : 'No activity yet'}>
            {!filtered && 'Agent reports, GitHub events and project changes appear here.'}
          </EmptyState>
        ) : (
          <>
            <ol className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Activity timeline">
              {data.data.items.map((e) => (
                <ActivityItem key={e.event_id} event={e} />
              ))}
            </ol>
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

export function ActivityItem({ event: e }: { event: ActivityEvent }) {
  const hasDetails = !!e.details && Object.keys(e.details).some((k) => k !== 'schema_version');
  return (
    <li
      data-testid="activity-item"
      data-type={e.type}
      className="rounded-control border border-line bg-elev px-3 py-2"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <SeverityBadge severity={e.severity} />
            <strong className="wrap-anywhere">{e.title}</strong>
          </div>
          {e.summary && <p className="my-1 whitespace-pre-wrap wrap-anywhere text-muted">{e.summary}</p>}
          <div className="flex flex-wrap gap-x-3 text-[0.8rem] text-muted">
            <span>{labelize(e.type.replace(/\./g, ' '))}</span>
            {e.agent_id && e.agent_name && (
              <Link to={`/agents/${encodeURIComponent(e.agent_id)}`}>{e.agent_name}</Link>
            )}
            {e.repo_id && e.repo_name && (
              <Link to={`/github/repositories/${encodeURIComponent(e.repo_id)}`}>{e.repo_name}</Link>
            )}
            {e.actor && <span>by {e.actor}</span>}
            {e.url && <ExternalLink href={e.url}>View on GitHub</ExternalLink>}
          </div>
        </div>
        <time
          dateTime={e.occurred_at}
          title={formatDateTime(e.occurred_at)}
          className="text-[0.8rem] text-muted"
        >
          {relativeTime(e.occurred_at)}
        </time>
      </div>
      {hasDetails && (
        <details className="mt-1">
          <summary className="cursor-pointer text-[0.8rem] text-muted">Details</summary>
          <DataSummary data={e.details!} />
        </details>
      )}
    </li>
  );
}
