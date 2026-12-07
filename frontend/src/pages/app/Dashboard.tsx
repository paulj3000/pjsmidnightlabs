import { useMemo, useState } from 'react';
import { Link } from 'react-router';
import { FreshnessBadge, StatusBadge } from '../../components/Badges';
import { MessageCard } from '../../components/MessageCard';
import { RefreshBar } from '../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useQueryParams } from '../../hooks/useQueryParams';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { Agent } from '../../types/api';
import { formatCount, formatDateTime, relativeTime, startOfLocalDay } from '../../utils/format';

type SortKey = 'agent_name' | 'latest_project' | 'latest_status' | 'last_reported_at' | 'message_count';
const COLUMNS: { key: SortKey; label: string }[] = [
  { key: 'agent_name', label: 'Agent' },
  { key: 'latest_project', label: 'Project' },
  { key: 'latest_status', label: 'Reported status' },
  { key: 'last_reported_at', label: 'Last report' },
  { key: 'message_count', label: 'Messages' },
];

function compare(a: Agent, b: Agent, key: SortKey): number {
  const av = a[key] ?? '';
  const bv = b[key] ?? '';
  if (typeof av === 'number' && typeof bv === 'number') return av - bv;
  return String(av).localeCompare(String(bv), undefined, { numeric: true, sensitivity: 'base' });
}

export default function Dashboard() {
  useDocumentTitle('Dashboard');
  const api = useApi();
  const [filters, setFilters] = useQueryParams(['q', 'freshness', 'sort', 'dir'] as const);
  const [today] = useState(() => startOfLocalDay());
  const state = useAutoRefresh((signal) => api.getDashboard({ today_start: today }, signal), 'dashboard');
  const { data, error, loading } = state;

  const sortKey = (
    COLUMNS.some((c) => c.key === filters.sort) ? filters.sort : 'last_reported_at'
  ) as SortKey;
  const dir =
    filters.dir === 'asc'
      ? 'asc'
      : filters.dir === 'desc'
        ? 'desc'
        : sortKey === 'agent_name'
          ? 'asc'
          : 'desc';

  const agents = useMemo(() => {
    if (!data) return [];
    const q = filters.q.trim().toLowerCase();
    return data.agents
      .filter(
        (a) =>
          !q ||
          [a.agent_name, a.latest_project, a.latest_status, a.latest_message].some((v) =>
            v?.toLowerCase().includes(q),
          ),
      )
      .filter((a) => !filters.freshness || a.freshness === filters.freshness)
      .sort((a, b) => (dir === 'asc' ? 1 : -1) * compare(a, b, sortKey));
  }, [data, filters.q, filters.freshness, sortKey, dir]);

  function toggleSort(key: SortKey) {
    if (key === sortKey) setFilters({ sort: key, dir: dir === 'asc' ? 'desc' : 'asc' });
    else setFilters({ sort: key, dir: key === 'agent_name' ? 'asc' : 'desc' });
  }

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Dashboard</h1>
          <p className="muted">Overview of every agent reporting to your account.</p>
        </div>
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>

      {loading && <Loading label="Loading dashboard…" />}
      {error && !data && (
        <ErrorState
          message={errorMessage(error)}
          action={
            <button className="btn btn-secondary" onClick={state.refresh}>
              Try again
            </button>
          }
        />
      )}

      {data && (
        <>
          <section className="stat-grid" aria-label="Summary">
            <Stat label="Total agents" value={formatCount(data.totals.agents)} />
            <Stat
              label="Reported recently"
              value={formatCount(data.totals.recently_reporting)}
              hint={`last ${data.freshness_minutes} min`}
            />
            <Stat
              label="No recent report"
              value={formatCount(data.totals.not_recently_reporting)}
              hint={`> ${data.freshness_minutes} min`}
            />
            <Stat
              label="Messages today"
              value={formatCount(data.totals.messages_today, data.totals.messages_today_capped)}
            />
            <Stat
              label="Messages (24 h)"
              value={formatCount(data.totals.messages_last_24h, data.totals.messages_last_24h_capped)}
            />
            <Stat label="Active API keys" value={formatCount(data.totals.active_api_keys)} link="/api-keys" />
          </section>

          <section className="card" aria-labelledby="agents-heading">
            <div className="section-head">
              <h2 id="agents-heading">Agents</h2>
              <div className="filters">
                <input
                  type="search"
                  placeholder="Filter agents…"
                  aria-label="Filter agents"
                  value={filters.q}
                  onChange={(e) => setFilters({ q: e.target.value })}
                />
                <select
                  aria-label="Reporting freshness"
                  value={filters.freshness}
                  onChange={(e) => setFilters({ freshness: e.target.value })}
                >
                  <option value="">All agents</option>
                  <option value="recent">Reported recently</option>
                  <option value="stale">No recent report</option>
                </select>
              </div>
            </div>
            <p className="muted small">
              <strong>Reported status</strong> is exactly what the agent sent in <code>data.status</code>.
              Freshness only reflects when the last report arrived — it does not mean the agent is running or
              offline.
            </p>
            {data.agents.length === 0 ? (
              <EmptyState title="No agents yet">
                Agents appear automatically after their first report.{' '}
                <Link to="/integration">See integration instructions</Link>.
              </EmptyState>
            ) : agents.length === 0 ? (
              <EmptyState title="No agents match these filters" />
            ) : (
              <div className="table-wrap">
                <table className="table table-hover">
                  <thead>
                    <tr>
                      {COLUMNS.map((c) => (
                        <th
                          key={c.key}
                          aria-sort={
                            c.key === sortKey ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'
                          }
                        >
                          <button type="button" className="th-sort" onClick={() => toggleSort(c.key)}>
                            {c.label}
                            {c.key === sortKey ? (dir === 'asc' ? ' ▲' : ' ▼') : ''}
                          </button>
                        </th>
                      ))}
                      <th>Latest message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {agents.map((a) => (
                      <tr key={a.agent_id}>
                        <td>
                          <Link to={`/agents/${encodeURIComponent(a.agent_id)}`} className="agent-link">
                            {a.agent_name}
                          </Link>
                          <div>
                            <FreshnessBadge freshness={a.freshness} minutes={data.freshness_minutes} />
                          </div>
                        </td>
                        <td>{a.latest_project ?? <span className="muted">—</span>}</td>
                        <td>
                          <StatusBadge status={a.latest_status} />
                        </td>
                        <td title={formatDateTime(a.last_reported_at, 'iso')}>
                          {relativeTime(a.last_reported_at)}
                          <div className="muted small">{formatDateTime(a.last_reported_at)}</div>
                        </td>
                        <td className="num">{a.message_count.toLocaleString()}</td>
                        <td className="truncate" title={a.latest_message ?? ''}>
                          {a.latest_message}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {data.agents_truncated && (
              <p className="muted small">
                Showing the 500 most recently reporting agents. Use the Agents page for all.
              </p>
            )}
          </section>

          <section className="card" aria-labelledby="recent-heading">
            <div className="section-head">
              <h2 id="recent-heading">Recent messages</h2>
              <Link to="/messages">View all messages →</Link>
            </div>
            {data.recent_messages.length === 0 ? (
              <EmptyState title="No messages yet" />
            ) : (
              <div className="message-list">
                {data.recent_messages.map((m) => (
                  <MessageCard key={m.message_id} message={m} />
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

function Stat({ label, value, hint, link }: { label: string; value: string; hint?: string; link?: string }) {
  const body = (
    <>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {hint && <span className="stat-hint muted">{hint}</span>}
    </>
  );
  return link ? (
    <Link to={link} className="stat">
      {body}
    </Link>
  ) : (
    <div className="stat">{body}</div>
  );
}
