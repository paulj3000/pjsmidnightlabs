import { Link } from 'react-router';
import { StatusBadge } from '../../components/Badges';
import { Pager } from '../../components/Pager';
import { AgentStatusBadge, ConnectivityBadge } from '../../components/Platform';
import { RefreshBar } from '../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useCursorPager } from '../../hooks/useCursorPager';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useQueryParams } from '../../hooks/useQueryParams';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { AgentStatus, PlatformAgent } from '../../types/platform';
import { formatDateTime, labelize, relativeTime } from '../../utils/format';

const PAGE_SIZE = 50;

export default function Agents() {
  useDocumentTitle('Agents');
  const api = useApi();
  const [f, setF] = useQueryParams([
    'q',
    'project',
    'status',
    'effective',
    'connectivity',
    'sort',
    'order',
  ] as const);
  const filterKey = JSON.stringify(f);
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) =>
      api.listAgents(
        {
          q: f.q,
          project: f.project,
          status: f.status,
          effective_status: f.effective,
          connectivity: f.connectivity,
          sort: f.sort || 'last_reported',
          order: f.order,
          limit: PAGE_SIZE,
          cursor: pager.cursor,
        },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;

  return (
    <div className="mx-auto max-w-[1280px]">
      <div className="mb-5 flex flex-col items-start justify-between gap-4 sm:flex-row sm:flex-wrap">
        <div>
          <h1>Agents</h1>
          <p className="text-muted">
            Discovered automatically from submitted reports — no registration required.
          </p>
        </div>
        <div className="flex flex-col items-start gap-2 sm:items-end">
          <RefreshBar {...state} onRefresh={state.refresh} />
          <nav aria-label="Agent configuration" className="flex flex-wrap gap-2">
            <Link to="/agents/profiles" className="btn btn-secondary btn-sm">
              Agent profiles
            </Link>
            <Link to="/agents/execution-profiles" className="btn btn-secondary btn-sm">
              Execution profiles
            </Link>
          </nav>
        </div>
      </div>

      <section className="card">
        <div
          className="filters flex flex-col items-stretch gap-2.5 sm:flex-row sm:items-center *:max-sm:w-full [&_input[type=search]]:min-w-0 sm:[&_input[type=search]]:min-w-[220px] sm:[&_input[type=search]]:flex-[1_1_220px] mb-4 sm:flex-wrap"
          role="search"
        >
          <input
            type="search"
            placeholder="Search by agent name…"
            aria-label="Search by agent name"
            value={f.q}
            onChange={(e) => setF({ q: e.target.value })}
          />
          <select
            aria-label="Filter by project"
            value={f.project}
            onChange={(e) => setF({ project: e.target.value })}
          >
            <option value="">All projects</option>
            {data?.data.facets.projects.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
          <select
            aria-label="Filter by agent status"
            value={f.effective}
            onChange={(e) => setF({ effective: e.target.value })}
          >
            <option value="">Any agent status</option>
            {(data?.data.facets.effective_statuses ?? []).map((s) => (
              <option key={s} value={s}>
                {labelize(s)}
              </option>
            ))}
          </select>
          <select
            aria-label="Filter by connectivity"
            value={f.connectivity}
            onChange={(e) => setF({ connectivity: e.target.value })}
          >
            <option value="">Any connectivity</option>
            <option value="online">Online</option>
            <option value="late">Late</option>
            <option value="offline">Offline</option>
            <option value="unknown">Unknown</option>
          </select>
          <select
            aria-label="Filter by reported status"
            value={f.status}
            onChange={(e) => setF({ status: e.target.value })}
          >
            <option value="">Any reported status</option>
            {data?.data.facets.statuses.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          <select
            aria-label="Sort agents"
            value={f.sort || 'last_reported'}
            onChange={(e) => setF({ sort: e.target.value, order: '' })}
          >
            <option value="last_reported">Last report time</option>
            <option value="last_seen">Last seen (incl. heartbeats)</option>
            <option value="status">Agent status</option>
            <option value="message_count">Message count</option>
            <option value="name">Name</option>
            <option value="first_reported">First report time</option>
          </select>
          <select aria-label="Sort order" value={f.order} onChange={(e) => setF({ order: e.target.value })}>
            <option value="">Default order</option>
            <option value="desc">Descending</option>
            <option value="asc">Ascending</option>
          </select>
        </div>

        {loading && <Loading label="Loading agents…" />}
        {error && !data && <ErrorState message={errorMessage(error)} />}
        {data &&
          (data.data.items.length === 0 ? (
            <EmptyState
              title={
                f.q || f.project || f.status || f.effective || f.connectivity
                  ? 'No agents match these filters'
                  : 'No agents yet'
              }
            >
              {!(f.q || f.project || f.status || f.effective || f.connectivity) && (
                <>
                  Send your first report to see an agent here.{' '}
                  <Link to="/integration">Integration instructions</Link>
                </>
              )}
            </EmptyState>
          ) : (
            <>
              <ul className="m-0 mb-4 grid list-none grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-[0.9rem] p-0">
                {(data.data.items as PlatformAgent[]).map((a) => (
                  <li key={a.agent_id}>
                    <Link
                      to={`/agents/${encodeURIComponent(a.agent_id)}`}
                      data-testid="agent-card"
                      className="block h-full rounded-card border border-line bg-elev p-4 text-ink no-underline! hover:border-accent"
                    >
                      <div className="flex items-start justify-between gap-2 [&_strong]:wrap-anywhere">
                        <strong>{a.agent_name}</strong>
                        <span className="flex flex-wrap justify-end gap-1">
                          {a.effective_status ? (
                            <AgentStatusBadge status={a.effective_status as AgentStatus} />
                          ) : (
                            <StatusBadge status={a.latest_status} />
                          )}
                          {a.connectivity && <ConnectivityBadge connectivity={a.connectivity} />}
                        </span>
                      </div>
                      {a.assignment && (
                        <div className="line-clamp-1 text-[0.82rem] wrap-anywhere">{a.assignment}</div>
                      )}
                      {a.git?.repository && (
                        <div className="text-muted text-[0.8rem] wrap-anywhere">
                          {a.git.repository}
                          {a.git.branch ? ` · ${a.git.branch}` : ''}
                        </div>
                      )}
                      {a.latest_project && (
                        <div className="text-muted text-[0.82rem]">{a.latest_project}</div>
                      )}
                      <p className="my-2 line-clamp-2 wrap-anywhere">{a.latest_message}</p>
                      <div className="flex flex-wrap justify-between gap-2 text-muted text-[0.82rem]">
                        <span title={formatDateTime(a.last_reported_at)}>
                          Last report {relativeTime(a.last_reported_at)}
                        </span>
                        <span>{a.message_count.toLocaleString()} messages</span>
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
              <Pager
                page={pager.page}
                hasNext={!!data.pagination?.next_cursor}
                onPrev={pager.prev}
                onNext={() => pager.next(data.pagination?.next_cursor)}
                summary={
                  data.pagination?.total !== undefined
                    ? `${data.pagination.total.toLocaleString()} agents`
                    : undefined
                }
              />
            </>
          ))}
      </section>
    </div>
  );
}
