import type { ReactNode } from 'react';
import { useAutoRefresh } from '../hooks/useAutoRefresh';
import { useCursorPager } from '../hooks/useCursorPager';
import { useQueryParams } from '../hooks/useQueryParams';
import type { Query } from '../services/api';
import type { ApiResult } from '../services/apiClient';
import { errorMessage } from '../services/apiClient';
import type { Message } from '../types/api';
import { localInputToIso } from '../utils/format';
import { MessageCard } from './MessageCard';
import { Pager } from './Pager';
import { RefreshBar } from './RefreshBar';
import { EmptyState, ErrorState, Loading } from './States';

const KEYS = ['q', 'from', 'to', 'order', 'agent_id', 'project', 'status', 'limit'] as const;

interface Props {
  fetcher: (query: Query, signal: AbortSignal) => Promise<ApiResult<{ items: Message[] }>>;
  scopeKey: string;
  showAgent?: boolean;
  extraFilters?: (
    values: Record<(typeof KEYS)[number], string>,
    set: (patch: Partial<Record<(typeof KEYS)[number], string>>) => void,
  ) => ReactNode;
  emptyHint?: ReactNode;
  dateStyle?: 'locale' | 'iso';
}

/** Server-side paginated, filterable, auto-refreshing message timeline. */
export function MessageExplorer({
  fetcher,
  scopeKey,
  showAgent = true,
  extraFilters,
  emptyHint,
  dateStyle,
}: Props) {
  const [f, setF] = useQueryParams(KEYS);
  const filterKey = `${scopeKey}|${JSON.stringify(f)}`;
  const pager = useCursorPager(filterKey);
  const limit = ['10', '25', '50', '100'].includes(f.limit) ? f.limit : '25';
  const state = useAutoRefresh(
    (signal) =>
      fetcher(
        {
          q: f.q.trim() || undefined,
          from: localInputToIso(f.from),
          to: localInputToIso(f.to),
          order: f.order || 'desc',
          agent_id: f.agent_id || undefined,
          project: f.project || undefined,
          status: f.status || undefined,
          limit,
          cursor: pager.cursor,
        },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  const filtered = !!(f.q || f.from || f.to || f.agent_id || f.project || f.status);

  return (
    <section className="card">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3 [&>.filters]:max-sm:w-full">
        <h2>Message history</h2>
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      <div
        className="filters flex flex-col items-stretch gap-2.5 sm:flex-row sm:items-center *:max-sm:w-full [&_input[type=search]]:min-w-0 sm:[&_input[type=search]]:min-w-[220px] sm:[&_input[type=search]]:flex-[1_1_220px] mb-4 sm:flex-wrap"
        role="search"
      >
        <input
          type="search"
          placeholder="Search message text…"
          aria-label="Search message text"
          value={f.q}
          onChange={(e) => setF({ q: e.target.value })}
          maxLength={200}
        />
        {extraFilters?.(f, setF)}
        <label className="inline-flex items-center gap-1.5 text-[0.85rem] text-muted">
          From
          <input type="datetime-local" value={f.from} onChange={(e) => setF({ from: e.target.value })} />
        </label>
        <label className="inline-flex items-center gap-1.5 text-[0.85rem] text-muted">
          To
          <input type="datetime-local" value={f.to} onChange={(e) => setF({ to: e.target.value })} />
        </label>
        <select
          aria-label="Sort order"
          value={f.order || 'desc'}
          onChange={(e) => setF({ order: e.target.value === 'desc' ? '' : e.target.value })}
        >
          <option value="desc">Newest first</option>
          <option value="asc">Oldest first</option>
        </select>
        <select
          aria-label="Page size"
          value={limit}
          onChange={(e) => setF({ limit: e.target.value === '25' ? '' : e.target.value })}
        >
          {['10', '25', '50', '100'].map((n) => (
            <option key={n} value={n}>
              {n} per page
            </option>
          ))}
        </select>
        {filtered && (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setF({ q: '', from: '', to: '', agent_id: '', project: '', status: '' })}
          >
            Clear filters
          </button>
        )}
      </div>
      {f.q && (
        <p className="text-muted text-[0.82rem]" data-testid="search-scope">
          Text search runs on the server across your <strong>entire message history</strong>{' '}
          (case-insensitive), not just the messages loaded in this page.
          {data &&
            data.pagination?.next_cursor &&
            data.data.items.length < Number(limit) &&
            ' Searching continues on the next page.'}
        </p>
      )}

      {loading && <Loading label="Loading messages…" />}
      {error && !data && <ErrorState message={errorMessage(error)} />}
      {data &&
        (data.data.items.length === 0 && !data.pagination?.next_cursor ? (
          <EmptyState title={filtered ? 'No messages match these filters' : 'No messages yet'}>
            {!filtered && emptyHint}
          </EmptyState>
        ) : (
          <>
            <div className="flex flex-col gap-3">
              {data.data.items.map((m) => (
                <MessageCard key={m.message_id} message={m} showAgent={showAgent} dateStyle={dateStyle} />
              ))}
              {data.data.items.length === 0 && (
                <p className="text-muted">
                  No matches in this range yet — continue to the next page to keep searching.
                </p>
              )}
            </div>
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
