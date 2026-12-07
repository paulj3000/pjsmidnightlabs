import { Link } from 'react-router';
import { StatusBadge } from '../../components/Badges';
import { Pager } from '../../components/Pager';
import { RefreshBar } from '../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useCursorPager } from '../../hooks/useCursorPager';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useQueryParams } from '../../hooks/useQueryParams';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import { formatDateTime, relativeTime } from '../../utils/format';

const PAGE_SIZE = 50;

export default function Agents() {
  useDocumentTitle('Agents');
  const api = useApi();
  const [f, setF] = useQueryParams(['q', 'project', 'status', 'sort', 'order'] as const);
  const filterKey = JSON.stringify(f);
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) =>
      api.listAgents(
        {
          q: f.q,
          project: f.project,
          status: f.status,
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
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Agents</h1>
          <p className="muted">Discovered automatically from submitted reports — no registration required.</p>
        </div>
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>

      <section className="card">
        <div className="filters filters-wrap" role="search">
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
            aria-label="Filter by reported status"
            value={f.status}
            onChange={(e) => setF({ status: e.target.value })}
          >
            <option value="">Any status</option>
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
              title={f.q || f.project || f.status ? 'No agents match these filters' : 'No agents yet'}
            >
              {!(f.q || f.project || f.status) && (
                <>
                  Send your first report to see an agent here.{' '}
                  <Link to="/integration">Integration instructions</Link>
                </>
              )}
            </EmptyState>
          ) : (
            <>
              <ul className="agent-grid">
                {data.data.items.map((a) => (
                  <li key={a.agent_id}>
                    <Link to={`/agents/${encodeURIComponent(a.agent_id)}`} className="agent-card">
                      <div className="agent-card-head">
                        <strong>{a.agent_name}</strong>
                        <StatusBadge status={a.latest_status} />
                      </div>
                      {a.latest_project && <div className="muted small">{a.latest_project}</div>}
                      <p className="truncate-2">{a.latest_message}</p>
                      <div className="agent-card-foot muted small">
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
